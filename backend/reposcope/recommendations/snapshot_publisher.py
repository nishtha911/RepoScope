"""Build CandidateDataset from a persisted snapshot and publish recommendations."""
import ast
import json
from pathlib import PurePosixPath
import textwrap

from sqlalchemy import select

from reposcope.contracts.edge import Edge as EdgeContract
from reposcope.contracts.symbol import Symbol as SymbolContract
from reposcope.models.chunk import Chunk
from reposcope.models.edge import Edge as EdgeRow
from reposcope.models.file import File
from reposcope.models.repository_snapshot import RepositorySnapshot
from reposcope.models.symbol import Symbol as SymbolRow
from reposcope.parsing.python_complexity import COMPLEXITY_POLICY, _ComplexityVisitor
from reposcope.recommendations.detectors import CandidateDataset, CandidateSymbol
from reposcope.recommendations.pipeline import RecommendationsNotReady, publish_recommendations

_SOURCE_SEPARATOR = "\n\n--- SOURCE ---\n"


def _is_test_path(relative_path: str) -> bool:
    parts = relative_path.lower().split("/")
    if any(part in {"tests", "test", "testing"} for part in parts[:-1]):
        return True
    filename = parts[-1]
    return filename.startswith("test_") or filename.endswith("_test.py")


def _extract_chunk_metrics(raw_text: str | None, kind: str) -> tuple[str | None, bool, int | None, str | None]:
    """Extract docstring and callable complexity from persisted chunk JSON+source."""
    if not raw_text:
        return None, False, None, None
    docstring = None
    doc_known = False
    body = raw_text
    if _SOURCE_SEPARATOR in raw_text:
        header_raw, _, body = raw_text.partition(_SOURCE_SEPARATOR)
        try:
            header = json.loads(header_raw)
            if isinstance(header, dict):
                raw_doc = header.get("docstring")
                if raw_doc is None or isinstance(raw_doc, str):
                    docstring = raw_doc
                    doc_known = True
        except ValueError:
            pass
    if kind not in {"function", "method"}:
        return docstring, doc_known, None, None
    try:
        cleaned = textwrap.dedent(body.replace("\r\n", "\n"))
        module = ast.parse(cleaned)
        if len(module.body) != 1 or not isinstance(
            module.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            return docstring, doc_known, None, None
        visitor = _ComplexityVisitor()
        for stmt in module.body[0].body:
            visitor.visit(stmt)
        return docstring, doc_known, visitor.total, COMPLEXITY_POLICY
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return docstring, doc_known, None, None


def _derive_static_test_links(
    symbols_by_id: dict[int, tuple[SymbolRow, str, bool]],
    edge_rows: list[EdgeRow],
) -> list[tuple[int, int, float]]:
    """Infer 1-2 hop CALLS and unique name-stem TESTED_BY pairs when none exist."""
    outgoing_calls: dict[int, list[tuple[int, float]]] = {}
    existing_tested: set[tuple[int, int]] = set()
    for e in edge_rows:
        if e.kind == "TESTED_BY":
            existing_tested.add((e.source_symbol_id, e.target_symbol_id))
        elif e.kind == "CALLS" and e.source_symbol_id != e.target_symbol_id:
            conf = float(e.confidence) if e.confidence is not None else 1.0
            outgoing_calls.setdefault(e.source_symbol_id, []).append((e.target_symbol_id, conf))

    if existing_tested:
        return []

    tests = {
        sid: (sym, path)
        for sid, (sym, path, is_test) in symbols_by_id.items()
        if is_test and sym.kind in {"function", "method"} and sym.name.startswith("test_")
    }
    implementations = {
        sid: (sym, path)
        for sid, (sym, path, is_test) in symbols_by_id.items()
        if not is_test and sym.kind in {"function", "method"}
    }

    derived: dict[tuple[int, int], float] = {}
    for test_id, (test_sym, test_path) in tests.items():
        found_call = False
        for target_id, conf1 in outgoing_calls.get(test_id, ()):
            if target_id in implementations:
                key = (target_id, test_id)
                derived[key] = max(derived.get(key, 0.0), conf1)
                found_call = True
            else:
                for hop2_id, conf2 in outgoing_calls.get(target_id, ()):
                    if hop2_id in implementations:
                        key = (hop2_id, test_id)
                        derived[key] = max(derived.get(key, 0.0), min(conf1, conf2) * 0.8)
                        found_call = True
        if found_call:
            continue
        expected_name = test_sym.name.removeprefix("test_")
        expected_mod = PurePosixPath(test_path).stem.removeprefix("test_")
        matches = [
            impl_id
            for impl_id, (impl_sym, impl_path) in implementations.items()
            if impl_sym.name == expected_name
            and PurePosixPath(impl_path).stem == expected_mod
        ]
        if len(matches) == 1:
            key = (matches[0], test_id)
            derived[key] = max(derived.get(key, 0.0), 0.5)

    return [(src, dst, conf) for (src, dst), conf in sorted(derived.items())]


def publish_snapshot_recommendations(session, repo_id: int, snapshot_id: int) -> int:
    """Compute and publish RecommendationRun for an existing ready snapshot."""
    snapshot = session.get(RepositorySnapshot, snapshot_id)
    if snapshot is None or snapshot.repository_id != repo_id or snapshot.status != "ready":
        raise RecommendationsNotReady("A ready repository-owned snapshot is required")

    rows = session.execute(
        select(SymbolRow, File.path)
        .join(File, File.id == SymbolRow.file_id)
        .where(File.repository_id == repo_id, File.snapshot_id == snapshot_id)
        .order_by(SymbolRow.id)
    ).all()
    if not rows:
        raise RecommendationsNotReady("Snapshot has no indexed symbols")

    chunk_rows = session.execute(
        select(Chunk.symbol_id, Chunk.text).where(Chunk.repo_id == repo_id)
    ).all()
    chunk_by_symbol = {int(sid): text for sid, text in chunk_rows}

    symbols_by_id: dict[int, tuple[SymbolRow, str, bool]] = {}
    candidate_symbols: list[CandidateSymbol] = []
    for sym, path in rows:
        is_test = _is_test_path(path) or sym.name.startswith("test_")
        symbols_by_id[sym.id] = (sym, path, is_test)
        docstring, doc_known, complexity, policy = _extract_chunk_metrics(
            chunk_by_symbol.get(sym.id), sym.kind
        )
        candidate_symbols.append(
            CandidateSymbol(
                symbol=SymbolContract(
                    id=sym.id,
                    file_id=sym.file_id,
                    name=sym.name,
                    qualname=sym.qualname,
                    kind=sym.kind,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                ),
                filepath=path,
                is_test=is_test,
                cyclomatic_complexity=complexity,
                complexity_policy=policy,
                docstring=docstring,
                documentation_known=doc_known,
            )
        )

    source_ids = set(symbols_by_id)
    edge_rows = session.scalars(
        select(EdgeRow)
        .where(
            EdgeRow.source_symbol_id.in_(source_ids),
            EdgeRow.target_symbol_id.in_(source_ids),
        )
        .order_by(EdgeRow.id)
    ).all()

    # Backfill legacy NULL confidences on internal edges so detectors & traversal work.
    if edge_rows and all(e.confidence is None for e in edge_rows):
        for edge in edge_rows:
            edge.confidence = 1.0
        session.flush()

    derived_tests = _derive_static_test_links(symbols_by_id, edge_rows)
    if derived_tests:
        new_edges = [
            EdgeRow(
                source_symbol_id=src,
                target_symbol_id=dst,
                kind="TESTED_BY",
                confidence=conf,
            )
            for src, dst, conf in derived_tests
        ]
        session.add_all(new_edges)
        session.flush()
        edge_rows.extend(new_edges)

    edge_contracts = tuple(
        EdgeContract(
            source_symbol_id=e.source_symbol_id,
            target_symbol_id=e.target_symbol_id,
            kind=e.kind,
            confidence=e.confidence,
        )
        for e in edge_rows
        if e.kind != "CONTAINS"
    )

    dataset = CandidateDataset(
        repo_id=repo_id,
        snapshot_id=snapshot_id,
        symbols=tuple(candidate_symbols),
        edges=edge_contracts,
        test_links_complete=True,
    )
    return publish_recommendations(session, dataset)
