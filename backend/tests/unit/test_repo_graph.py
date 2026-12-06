"""Unit tests for repository-wide file and function dependency graph endpoint."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from reposcope.api import repos
from reposcope.contracts.api import RepositoryGraphResponse
from reposcope.main import app
from reposcope.models.repository import Repository as RepositoryORM

client = TestClient(app)


@pytest.fixture
def isolated_session(monkeypatch):
    session = MagicMock(name="isolated_session")
    session.__enter__.return_value = session
    factory = MagicMock(name="session_factory", return_value=session)
    monkeypatch.setattr(repos, "SessionLocal", factory)
    return session


def _seed_graph_session(session):
    repo = RepositoryORM(id=1, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    files = [
        SimpleNamespace(id=10, path="backend/api.py"),
        SimpleNamespace(id=11, path="backend/service.py"),
        SimpleNamespace(id=12, path="backend/db.py"),
    ]
    symbols = [
        SimpleNamespace(id=101, file_id=10, name="endpoint_handler", qualname="endpoint_handler", kind="endpoint", start_line=10, end_line=20),
        SimpleNamespace(id=102, file_id=11, name="compute_plan", qualname="compute_plan", kind="function", start_line=5, end_line=30),
        SimpleNamespace(id=103, file_id=11, name="validate_plan", qualname="validate_plan", kind="function", start_line=32, end_line=44),
        SimpleNamespace(id=104, file_id=12, name="save_plan", qualname="save_plan", kind="function", start_line=12, end_line=28),
    ]
    edge_rows = [
        (1, 101, 102, "CALLS", 0.95),
        (2, 102, 103, "CALLS", 0.9),
        (3, 102, 104, "CALLS", 0.92),
    ]
    session.get.return_value = repo
    session.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=files)),
        MagicMock(all=MagicMock(return_value=symbols)),
    ]
    session.execute.return_value = MagicMock(all=MagicMock(return_value=edge_rows))


def test_file_level_graph_aggregates_cross_file_dependencies(isolated_session):
    _seed_graph_session(isolated_session)
    response = client.get("/api/repos/1/graph?level=file")
    assert response.status_code == 200, response.text
    body = response.json()
    RepositoryGraphResponse.model_validate(body)
    assert body["level"] == "file"
    assert body["total_files"] == 3
    assert body["total_symbols"] == 4
    assert body["total_edges"] == 2  # api.py -> service.py and service.py -> db.py (intra-file omitted)
    edges = {(e["source"], e["target"]): e for e in body["edges"]}
    assert ("file:10", "file:11") in edges
    assert ("file:11", "file:12") in edges
    assert edges[("file:10", "file:11")]["kinds"] == ["CALLS"]
    assert edges[("file:10", "file:11")]["samples"][0]["source_name"] == "endpoint_handler"


def test_function_level_graph_includes_intra_and_cross_file_calls(isolated_session):
    _seed_graph_session(isolated_session)
    response = client.get("/api/repos/1/graph?level=function")
    assert response.status_code == 200, response.text
    body = response.json()
    RepositoryGraphResponse.model_validate(body)
    assert body["level"] == "function"
    assert len(body["nodes"]) == 4
    edges = {(e["source"], e["target"]) for e in body["edges"]}
    assert edges == {
        ("sym:101", "sym:102"),
        ("sym:102", "sym:103"),
        ("sym:102", "sym:104"),
    }


def test_function_level_graph_scoped_to_file_id(isolated_session):
    _seed_graph_session(isolated_session)
    response = client.get("/api/repos/1/graph?level=function&file_id=12")
    assert response.status_code == 200, response.text
    body = response.json()
    node_ids = {n["id"] for n in body["nodes"]}
    # save_plan (file 12) + direct caller compute_plan (file 11)
    assert node_ids == {"sym:104", "sym:102"}
    assert [(e["source"], e["target"]) for e in body["edges"]] == [("sym:102", "sym:104")]


def test_graph_endpoint_validates_types_and_missing_repo(isolated_session):
    assert client.get("/api/repos/1/graph?types=BOGUS").status_code == 422
    isolated_session.get.return_value = None
    assert client.get("/api/repos/999/graph").status_code == 404
