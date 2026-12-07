"""Offline tests for snapshot recommendation publishing and PR blast radius service."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from reposcope.api import recommendations as rec_api
from reposcope.api import repos
from reposcope.contracts.pr_report import PRImpactReport
from reposcope.impact import pr_service
from reposcope.main import app
from reposcope.models import (
    Base,
    Chunk,
    Edge,
    File,
    Repository,
    RepositorySnapshot,
    Symbol,
)
from reposcope.recommendations.pipeline import RecommendationsNotReady, read_recommendations
from reposcope.recommendations.snapshot_publisher import publish_snapshot_recommendations


def _make_sqlite_factory():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)


def _seed_repo_graph(session):
    repo = Repository(id=1, full_name="owner/repo", remote_url="https://github.com/owner/repo.git")
    snap = RepositorySnapshot(id=10, repository_id=1, commit_sha="a" * 40, status="ready")
    session.add_all([repo, snap])
    session.flush()

    f_core = File(id=100, repository_id=1, snapshot_id=10, path="pkg/core.py", language="python")
    f_api = File(id=101, repository_id=1, snapshot_id=10, path="pkg/api.py", language="python")
    f_test = File(id=102, repository_id=1, snapshot_id=10, path="tests/test_core.py", language="python")
    session.add_all([f_core, f_api, f_test])
    session.flush()

    # Complex core helper with 5 callers and NO test; plus sibling method in same file.
    complex_body = (
        "def compute(x):\n"
        + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(12))
        + "    return 0\n"
    )
    header_core = json.dumps({
        "file_path": "pkg/core.py", "qualname": "compute", "kind": "function",
        "signature": "def compute(x):", "docstring": None,
    })
    s_compute = Symbol(id=1, file_id=100, name="compute", qualname="compute", kind="function", start_line=1, end_line=26)
    s_other = Symbol(id=2, file_id=100, name="untouched", qualname="untouched", kind="function", start_line=30, end_line=32)

    # 5 callers in api.py + 1 endpoint calling handler + 1 test calling handler (not compute)
    callers = [
        Symbol(id=10 + i, file_id=101, name=f"caller_{i}", qualname=f"caller_{i}", kind="function", start_line=1 + i * 3, end_line=2 + i * 3)
        for i in range(5)
    ]
    s_endpoint = Symbol(id=20, file_id=101, name="GET /items", qualname="GET /items", kind="endpoint", start_line=1, end_line=1)
    s_test = Symbol(id=30, file_id=102, name="test_caller_0", qualname="test_caller_0", kind="function", start_line=1, end_line=3)
    session.add_all([s_compute, s_other, *callers, s_endpoint, s_test])
    session.flush()

    header_caller = json.dumps({
        "file_path": "pkg/api.py", "qualname": "caller_0", "kind": "function",
        "signature": "def caller_0():", "docstring": None,
    })
    session.add_all([
        Chunk(id=1, symbol_id=1, repo_id=1, text=header_core + "\n\n--- SOURCE ---\n" + complex_body),
        Chunk(id=2, symbol_id=2, repo_id=1, text="def untouched():\n    return 1\n"),
        Chunk(id=3, symbol_id=10, repo_id=1, text=header_caller + "\n\n--- SOURCE ---\ndef caller_0():\n    return compute(1)\n"),
        Chunk(id=4, symbol_id=30, repo_id=1, text="def test_caller_0():\n    assert caller_0() == 1\n"),
    ])

    # Legacy NULL confidences on edges
    edges = [Edge(source_symbol_id=c.id, target_symbol_id=1, kind="CALLS", confidence=None) for c in callers]
    edges.append(Edge(source_symbol_id=20, target_symbol_id=10, kind="CALLS", confidence=None))
    edges.append(Edge(source_symbol_id=10, target_symbol_id=20, kind="EXPOSES", confidence=None))
    edges.append(Edge(source_symbol_id=30, target_symbol_id=10, kind="CALLS", confidence=None))
    edges.append(Edge(source_symbol_id=1, target_symbol_id=2, kind="CONTAINS", confidence=None))
    session.add_all(edges)
    session.flush()


def test_publish_snapshot_recommendations_detects_findings_and_backfills_confidence():
    factory = _make_sqlite_factory()
    with factory.begin() as session:
        _seed_repo_graph(session)
        run_id = publish_snapshot_recommendations(session, 1, 10)
        assert run_id >= 1

    with factory() as session:
        published = read_recommendations(session, 1, k=10)
        categories = {item["finding"]["category"] for item in published.items}
        assert "COMPLEXITY_HOTSPOT" in categories
        assert "UNTESTED_HOTSPOT" in categories
        assert "API_DOC_GAP" in categories


def test_database_recommendation_service_publishes_lazily_for_ready_snapshot(monkeypatch):
    factory = _make_sqlite_factory()
    with factory.begin() as session:
        _seed_repo_graph(session)

    import reposcope.db.session as db_session
    monkeypatch.setattr(db_session, "SessionLocal", factory)

    service = rec_api.DatabaseRecommendationService()
    published = service.read(1, None, 10)
    assert published.snapshot_id == 10
    assert len(published.items) >= 3

    # Unready/nonexistent repository still fails closed
    with pytest.raises(Exception):
        service.read(999, None, 10)


def test_pr_impact_computes_hunk_mapping_blast_radius_and_test_links():
    factory = _make_sqlite_factory()
    with factory.begin() as session:
        _seed_repo_graph(session)

    patch = (
        "diff --git a/pkg/core.py b/pkg/core.py\n"
        "--- a/pkg/core.py\n"
        "+++ b/pkg/core.py\n"
        "@@ -2,1 +2,1 @@ def compute(x):\n"
        "-    if x == 0:\n"
        "+    if x == 99:\n"
        "         return 0\n"
    )
    with factory() as session:
        prepared = pr_service.compute_pr_impact(
            session,
            1,
            pr_url=None,
            patch=patch,
            analysis_key="patch:test",
        )
    kw = prepared.report_kwargs
    assert kw["files_changed_count"] == 1
    # compute (1) + 5 callers (10..14) + endpoint (20) + test_caller_0 (30) = 8 impacted (NOT untouched 2!)
    assert kw["impacted_symbols_count"] == 8
    assert len(kw["impacted_symbols"]) == 8
    assert kw["impacted_symbols"][0]["symbol_id"] == 1
    assert kw["impacted_symbols"][0]["depth"] == 0
    assert kw["impacted_symbols"][0]["weight"] == 1.0
    assert len(kw["impact_edges"]) >= 6
    assert kw["affected_endpoints_count"] == 1
    assert kw["impacted_endpoints"][0]["route"] == "GET /items"
    assert kw["impacted_tests_count"] == 1
    assert kw["impacted_tests"][0]["test_name"] == "test_caller_0"
    assert len(kw["missing_tests"]) == 1
    assert kw["missing_tests"][0]["symbol_name"] == "compute"
    assert kw["risk_score"] > 0


def test_pr_url_validates_repo_ownership_and_fetches_diff(monkeypatch):
    factory = _make_sqlite_factory()
    with factory.begin() as session:
        _seed_repo_graph(session)

    with pytest.raises(pr_service.PRInputError, match="does not belong"):
        pr_service.fetch_github_pr_diff(
            "https://github.com/owner/repo.git",
            "https://github.com/other/repo/pull/5",
        )

    patch = (
        "diff --git a/pkg/core.py b/pkg/core.py\n"
        "--- a/pkg/core.py\n"
        "+++ b/pkg/core.py\n"
        "@@ -2,1 +2,1 @@ def compute(x):\n"
        "-    if x == 0:\n"
        "+    if x == 1:\n"
    )

    def handler(request):
        assert str(request.url) == "https://api.github.com/repos/owner/repo/pulls/12"
        return httpx.Response(200, text=patch)

    monkeypatch.setattr(
        pr_service,
        "_new_github_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    diff_text, name, num = pr_service.fetch_github_pr_diff(
        "https://github.com/owner/repo",
        "https://github.com/owner/repo/pull/12",
    )
    assert name == "PR #12" and num == 12 and "pkg/core.py" in diff_text


def test_http_pr_impact_endpoint_with_pr_url(monkeypatch):
    factory = _make_sqlite_factory()
    with factory.begin() as session:
        _seed_repo_graph(session)

    monkeypatch.setattr(repos, "SessionLocal", factory)
    patch = (
        "diff --git a/pkg/core.py b/pkg/core.py\n"
        "--- a/pkg/core.py\n"
        "+++ b/pkg/core.py\n"
        "@@ -2,1 +2,1 @@ def compute(x):\n"
        "-    if x == 0:\n"
        "+    if x == 1:\n"
    )
    monkeypatch.setattr(
        pr_service,
        "_new_github_client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=patch))),
    )
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with TestClient(app) as client:
        res = client.post(
            "/api/repos/1/pr-impact",
            json={"pr_url": "https://github.com/owner/repo/pull/7"},
        )
        assert res.status_code == 200, res.text
        report = PRImpactReport.model_validate(res.json())
        assert report.patch_name == "PR #7"
        assert report.impacted_symbols_count == 8
        assert report.affected_endpoints_count == 1
        assert report.impacted_tests_count == 1
