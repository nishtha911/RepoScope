"""Graph-powered PR impact and blast-radius analysis for patches and GitHub PR URLs."""
from dataclasses import dataclass
import os
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from reposcope.contracts.pr_report import PRImpactReport
from reposcope.impact.blast_radius import blast_radius, load_snapshot_graph
from reposcope.impact.diff_parser import DiffParseError, parse_unified_diff
from reposcope.impact.report import (
    ExecutiveReviewSummarizer,
    PRReportFacts,
    deterministic_executive_summary,
)
from reposcope.impact.risk_score import RiskFeatures, score_risk
from reposcope.integrations.llm import LLMClient, LLMConfigurationError
from reposcope.models import File, PRImpactFeedback, Repository, RepositorySnapshot, Symbol


class PRNotFoundError(ValueError):
    pass


class PRNotReadyError(ValueError):
    pass


class PRInputError(ValueError):
    pass


class PRUpstreamError(RuntimeError):
    pass


_MAX_PATCH_BYTES = 2_000_000


def _is_test_symbol(file_path: str, name: str) -> bool:
    parts = file_path.lower().split("/")
    if any(part in {"tests", "test", "testing"} for part in parts[:-1]):
        return True
    fname = PurePosixPath(file_path).name.lower()
    return fname.startswith("test_") or fname.endswith("_test.py") or name.startswith("test_")


def _github_owner_repo(remote_url: str) -> tuple[str, str] | None:
    parts = [p for p in urlsplit(remote_url).path.strip("/").split("/") if p]
    if len(parts) != 2:
        return None
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    return owner.lower(), repo.lower()


def _parse_pr_url(pr_url: str) -> tuple[str, str, int]:
    parts = [p for p in urlsplit(pr_url).path.strip("/").split("/") if p]
    if len(parts) != 4 or parts[2] != "pull" or not parts[3].isdigit():
        raise PRInputError("Invalid GitHub pull request URL")
    return parts[0], parts[1], int(parts[3])


def _new_github_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(15.0, connect=5.0),
        follow_redirects=False,
    )


def fetch_github_pr_diff(remote_url: str, pr_url: str) -> tuple[str, str, int]:
    """Fetch unified diff from GitHub after verifying repository ownership."""
    repo_identity = _github_owner_repo(remote_url)
    owner, repo, pr_number = _parse_pr_url(pr_url)
    if repo_identity is None or (owner.lower(), repo.lower()) != repo_identity:
        raise PRInputError("Pull request URL does not belong to this repository")

    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}"
    headers = {
        "Accept": "application/vnd.github.v3.diff",
        "User-Agent": "RepoScope",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token and "\n" not in token and "\r" not in token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        with _new_github_client() as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 404:
                    raise PRNotFoundError("Pull request was not found on GitHub")
                if response.status_code in {401, 403, 429}:
                    raise PRUpstreamError(
                        "GitHub API rate limit or access denied; paste a unified diff patch instead"
                    )
                if response.status_code != 200:
                    raise PRUpstreamError(
                        f"GitHub API returned HTTP {response.status_code}"
                    )
                chunks, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > _MAX_PATCH_BYTES:
                        raise PRInputError("Pull request diff exceeds size limit")
                    chunks.append(chunk)
                diff_text = b"".join(chunks).decode("utf-8", errors="replace")
                return diff_text, f"PR #{pr_number}", pr_number
    except (PRNotFoundError, PRInputError, PRUpstreamError):
        raise
    except httpx.TransportError:
        raise PRUpstreamError("Could not reach GitHub to fetch pull request diff") from None


def _endpoint_method(name: str) -> str:
    method = name.split(" ", 1)[0].upper()
    return method if method in {"GET", "POST", "PUT", "DELETE", "PATCH"} else "UNKNOWN"


def _file_hunk_ranges(diff_patch) -> tuple[dict[str, list[tuple[int, int]]], int, int]:
    """Map changed file paths to base line intervals plus line & contract counts."""
    ranges_by_path: dict[str, list[tuple[int, int]]] = {}
    changed_lines = 0
    contract_changes = 0
    for fdiff in diff_patch.files:
        path = fdiff.base_path or fdiff.head_path
        if path is None:
            continue
        file_ranges = ranges_by_path.setdefault(path, [])
        for hunk in fdiff.hunks:
            deleted_lines = [
                row.base_line
                for row in hunk.lines
                if row.kind == "-" and row.base_line is not None
            ]
            added_rows = [row for row in hunk.lines if row.kind == "+"]
            changed_lines += len(deleted_lines) + len(added_rows)
            for row in hunk.lines:
                if row.kind in {"+", "-"} and row.text.lstrip().startswith(
                    ("def ", "async def ", "class ")
                ):
                    contract_changes += 1
            if deleted_lines:
                file_ranges.append((min(deleted_lines), max(deleted_lines)))
            elif added_rows:
                start = max(1, hunk.base_start)
                end = max(start, hunk.base_start + max(1, hunk.base_count) - 1)
                file_ranges.append((start, end))
    return ranges_by_path, changed_lines, contract_changes


def _select_modified_symbols(
    symbol_rows: list[tuple[Symbol, str]],
    ranges_by_path: dict[str, list[tuple[int, int]]],
) -> list[tuple[Symbol, str]]:
    """Select modified symbols per file, preferring leaf callables over enclosing classes."""
    by_file: dict[str, list[tuple[Symbol, str]]] = {}
    for sym, path in symbol_rows:
        by_file.setdefault(path, []).append((sym, path))

    selected: list[tuple[Symbol, str]] = []
    for path, items in by_file.items():
        intervals = ranges_by_path.get(path, [])
        overlapping = [
            (sym, p)
            for sym, p in items
            if any(not (sym.end_line < start or sym.start_line > end) for start, end in intervals)
        ]
        if not overlapping:
            continue
        non_class = [(sym, p) for sym, p in overlapping if sym.kind != "class"]
        if non_class:
            # Keep classes only if a hunk touched the class outside all matched methods.
            chosen = list(non_class)
            for sym, p in overlapping:
                if sym.kind == "class":
                    covered_by_child = all(
                        any(c.start_line <= start and c.end_line >= end for c, _ in non_class)
                        for start, end in intervals
                        if not (sym.end_line < start or sym.start_line > end)
                    )
                    if not covered_by_child:
                        chosen.append((sym, p))
            selected.extend(chosen)
        else:
            selected.extend(overlapping)
    return selected


@dataclass(frozen=True)
class PreparedPRAnalysis:
    report_kwargs: dict
    facts: PRReportFacts


def compute_pr_impact(
    session,
    repo_id: int,
    *,
    pr_url: str | None,
    patch: str | None,
    analysis_key: str,
    diff_fetcher=fetch_github_pr_diff,
) -> PreparedPRAnalysis:
    """Run diff parsing, hunk-to-symbol mapping, blast radius, and risk scoring."""
    repository = session.get(Repository, repo_id)
    if repository is None:
        raise PRNotFoundError("Repository was not found")

    patch_name = "Pasted Git Patch"
    pr_number = None
    if patch and not pr_url:
        patch_text = patch
    elif pr_url:
        patch_text, patch_name, pr_number = diff_fetcher(repository.remote_url, str(pr_url))
    else:
        raise PRInputError("Provide either a pull request URL or a unified Git patch")

    try:
        parsed_diff = parse_unified_diff(patch_text, max_bytes=_MAX_PATCH_BYTES)
    except DiffParseError as exc:
        raise PRInputError(str(exc)) from None

    ranges_by_path, changed_lines, contract_changes = _file_hunk_ranges(parsed_diff)
    changed_paths = sorted(ranges_by_path)

    snapshot = session.scalar(
        select(RepositorySnapshot)
        .where(
            RepositorySnapshot.repository_id == repo_id,
            RepositorySnapshot.status == "ready",
        )
        .order_by(RepositorySnapshot.id.desc())
        .limit(1)
    )
    if snapshot is None:
        raise PRNotReadyError("Repository index is not ready")

    candidate_rows = (
        session.execute(
            select(Symbol, File.path)
            .join(File, Symbol.file_id == File.id)
            .where(
                File.repository_id == repo_id,
                File.snapshot_id == snapshot.id,
                File.path.in_(changed_paths),
            )
            .order_by(Symbol.id)
        ).all()
        if changed_paths
        else []
    )

    modified = _select_modified_symbols(candidate_rows, ranges_by_path)
    modified_ids = [sym.id for sym, _ in modified]

    graph = load_snapshot_graph(session, repo_id, snapshot.id)
    # Normalize NULL confidences on legacy snapshots so reverse blast traversal works.
    has_tested_by = False
    for _, _, _, edge_data in graph.edges(keys=True, data=True):
        if edge_data.get("kind") == "TESTED_BY":
            has_tested_by = True
        if edge_data.get("confidence") is None:
            edge_data["confidence"] = 1.0

    blast = (
        blast_radius(graph, repo_id, snapshot.id, modified_ids, max_depth=4, decay=0.8)
        if modified_ids
        else None
    )

    impacted_ids = {hit.symbol_id for hit in blast.hits} if blast else set()
    blast_mass = sum(hit.weight for hit in blast.hits) if blast else 0.0

    impacted_symbols = [
        {
            "symbol_id": hit.symbol_id,
            "name": graph.nodes[hit.symbol_id].get("qualname") or hit.name,
            "file_path": hit.file_path,
            "kind": hit.kind,
            "depth": hit.min_depth,
            "weight": round(hit.weight, 4),
            "seed_symbol_id": hit.seed_symbol_id,
            "relationship_path": list(hit.relationship_path),
        }
        for hit in sorted(
            blast.hits,
            key=lambda h: (h.min_depth, -h.weight, h.file_path, h.name),
        )
    ] if blast else []

    seen_impact_edges: set[tuple[int, int, str]] = set()
    impact_edges: list[dict] = []
    if blast:
        for hit in blast.hits:
            for idx in range(len(hit.symbol_path) - 1):
                target_sym = hit.symbol_path[idx]
                source_sym = hit.symbol_path[idx + 1]
                kind = (
                    hit.relationship_path[idx]
                    if idx < len(hit.relationship_path)
                    else "CALLS"
                )
                ekey = (source_sym, target_sym, kind)
                if ekey not in seen_impact_edges:
                    seen_impact_edges.add(ekey)
                    impact_edges.append({
                        "source_id": source_sym,
                        "target_id": target_sym,
                        "kind": kind,
                    })

    # Collect impacted tests from TESTED_BY edges (or 1-hop incoming test callers on legacy graphs).
    tested_by_symbol: dict[int, list[tuple[int, float]]] = {}
    for sid in impacted_ids:
        for _, target, _, edge_data in graph.out_edges(sid, keys=True, data=True):
            if edge_data.get("kind") == "TESTED_BY":
                conf = float(edge_data.get("confidence") or 0.0)
                tested_by_symbol.setdefault(sid, []).append((target, conf))
    if not has_tested_by and impacted_ids:
        for sid in impacted_ids:
            for source, _, _, edge_data in graph.in_edges(sid, keys=True, data=True):
                if edge_data.get("kind") == "CALLS":
                    src_node = graph.nodes[source]
                    if _is_test_symbol(src_node["file_path"], src_node["name"]):
                        conf = float(edge_data.get("confidence") or 1.0)
                        tested_by_symbol.setdefault(sid, []).append((source, conf))

    seen_tests: dict[int, float] = {}
    for links in tested_by_symbol.values():
        for tid, conf in links:
            seen_tests[tid] = max(seen_tests.get(tid, 0.0), conf)

    impacted_tests = [
        {
            "id": str(tid),
            "test_name": graph.nodes[tid].get("qualname") or graph.nodes[tid]["name"],
            "file_path": graph.nodes[tid]["file_path"],
            "confidence": round(conf, 3),
        }
        for tid, conf in sorted(seen_tests.items())
    ]

    modified_prod = [
        (sym, path)
        for sym, path in modified
        if sym.kind in {"function", "method", "class"} and not _is_test_symbol(path, sym.name)
    ]
    missing_tests = [
        {
            "symbol_id": sym.id,
            "symbol_name": sym.qualname or sym.name,
            "file_path": path,
            "reason": "No TESTED_BY edge or static test caller found in the indexed graph.",
        }
        for sym, path in modified_prod
        if sym.id not in tested_by_symbol
    ]

    endpoint_conf: dict[int, float] = {}
    if blast:
        for eid in blast.affected_endpoint_ids:
            endpoint_conf[eid] = 1.0
        for exp in blast.endpoint_exposures:
            endpoint_conf[exp.endpoint_symbol_id] = max(
                endpoint_conf.get(exp.endpoint_symbol_id, 0.0),
                exp.confidence if exp.confidence is not None else 1.0,
            )
    for sid in impacted_ids:
        for _, target, _, edge_data in graph.out_edges(sid, keys=True, data=True):
            if edge_data.get("kind") == "EXPOSES" and graph.nodes[target]["kind"] == "endpoint":
                conf = float(edge_data.get("confidence") or 1.0)
                endpoint_conf[target] = max(endpoint_conf.get(target, 0.0), conf)

    impacted_endpoints = [
        {
            "method": _endpoint_method(graph.nodes[eid]["name"]),
            "route": graph.nodes[eid]["name"],
            "handler_name": graph.nodes[eid].get("qualname") or graph.nodes[eid]["name"],
            "file_path": graph.nodes[eid]["file_path"],
            "confidence": round(conf, 3),
        }
        for eid, conf in sorted(endpoint_conf.items())
    ]

    test_gap_val = len(missing_tests) / len(modified_prod) if modified_prod else 0.0
    contract_val = (
        min(1.0, contract_changes / max(1, len(modified_ids))) if modified_ids else 0.0
    )
    features = RiskFeatures(
        blast_radius=min(1.0, blast_mass / 50.0),
        sensitivity=0.6 if impacted_endpoints else (0.2 if modified_ids else 0.0),
        test_gap=test_gap_val,
        contract_changes=contract_val,
        complexity_delta=0.0,
        size=min(1.0, changed_lines / 500.0),
    )
    risk = score_risk(features)

    feedback = session.scalar(
        select(PRImpactFeedback.action)
        .where(PRImpactFeedback.repository_id == repo_id)
        .where(PRImpactFeedback.analysis_key == analysis_key)
        .order_by(PRImpactFeedback.id.desc())
    ) or "pending"

    facts = PRReportFacts(
        repository_id=repo_id,
        pr_url=str(pr_url) if pr_url else None,
        pr_number=pr_number,
        patch_name=patch_name,
        base_revision=snapshot.commit_sha,
        head_revision=None,
        risk_level=risk.risk_level or "LOW",
        risk_score=risk.score if risk.score is not None else 0.0,
        risk_status=risk.status,
        score_bounds=(risk.lower_bound, risk.upper_bound),
        files_changed_count=len(changed_paths),
        changed_lines_count=changed_lines,
        modified_symbols_count=len(modified_ids),
        impacted_symbols_count=len(impacted_ids),
        affected_endpoints_count=len(impacted_endpoints),
        impacted_tests_count=len(impacted_tests),
        untested_modified_symbols_count=len(missing_tests),
        contract_change_count=contract_changes,
        maximum_complexity_increase=None,
        feature_values={c.name: c.value for c in risk.components},
        feature_contributions={
            c.name: c.contribution for c in risk.components if c.contribution is not None
        },
        gaps=(),
    )

    return PreparedPRAnalysis(
        report_kwargs={
            "pr_url": pr_url,
            "patch_name": patch_name,
            "risk_level": risk.risk_level or "LOW",
            "risk_score": round(risk.score if risk.score is not None else 0.0, 2),
            "files_changed_count": len(changed_paths),
            "impacted_symbols_count": len(impacted_ids),
            "affected_endpoints_count": len(impacted_endpoints),
            "impacted_tests_count": len(impacted_tests),
            "impacted_tests": impacted_tests,
            "missing_tests": missing_tests,
            "impacted_endpoints": impacted_endpoints,
            "impacted_symbols": impacted_symbols,
            "impact_edges": impact_edges,
            "feedback": feedback,
        },
        facts=facts,
    )


async def summarize_pr_facts(facts: PRReportFacts) -> str:
    """Generate a grounded executive summary, falling back deterministically."""
    try:
        client = LLMClient.from_env(max_attempts=1, total_timeout=8, request_timeout=6)
    except (LLMConfigurationError, ValueError):
        return deterministic_executive_summary(facts).text

    async with client:
        summary = await ExecutiveReviewSummarizer(client=client).summarize(facts)
        return summary.text
