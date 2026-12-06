"""Unit tests for duplicate repo resolution, repository listing, and re-indexing."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from reposcope.api import repos
from reposcope.contracts.api import RegisterRepoResponse, RepositoryListItem
from reposcope.ingestion import publishing
from reposcope.jobs.queue import ClaimedJob
from reposcope.main import app
from reposcope.models.repository import Repository as RepositoryORM

client = TestClient(app)


@pytest.fixture
def isolated_session(monkeypatch):
    session = MagicMock(name="isolated_session")
    session.__enter__.return_value = session
    factory = MagicMock(name="session_factory", return_value=session)
    factory.begin.return_value = session
    monkeypatch.setattr(repos, "SessionLocal", factory)
    return session


def _mock_execute_for_registration(*, active=None, job_statuses=None):
    statuses = list(job_statuses or ["queued"])

    def execute(statement, params=None):
        sql = str(statement)
        result = MagicMock()
        if sql.startswith("SET LOCAL") or "pg_advisory_xact_lock" in sql:
            return result
        if "status IN ('queued', 'running')" in sql:
            result.mappings.return_value.one_or_none.return_value = active
            return result
        if "SELECT status FROM ingestion_jobs WHERE id=:id" in sql:
            result.scalar_one.return_value = statuses.pop(0)
            return result
        raise AssertionError(f"Unexpected SQL: {sql}")

    return execute


def test_duplicate_repository_records_select_canonical_ready_row(isolated_session):
    dup_empty = RepositoryORM(id=1, full_name="nishtha911/RepoScope", remote_url="https://github.com/nishtha911/RepoScope.git")
    dup_ready = RepositoryORM(id=33, full_name="nishtha911/reposcope", remote_url="https://github.com/nishtha911/RepoScope")
    isolated_session.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[dup_empty, dup_ready])),
        MagicMock(all=MagicMock(return_value=[])),  # active_jobs
    ]
    isolated_session.execute.side_effect = [
        MagicMock(),  # SET LOCAL lock_timeout
        MagicMock(),  # SET LOCAL statement_timeout
        MagicMock(),  # pg_advisory_xact_lock
        MagicMock(all=MagicMock(return_value=[(33, 99)])),  # ready_snapshots
        MagicMock(all=MagicMock(return_value=[(33, 12)])),  # file_counts
    ]
    isolated_session.scalar.return_value = 99  # ready snapshot exists on canonical repo 33

    response = client.post("/api/repos", json={"url": "https://github.com/nishtha911/RepoScope"})
    assert response.status_code == 202, response.text
    body = response.json()
    RegisterRepoResponse.model_validate(body)
    assert body["repo_id"] == 33
    assert "already indexed" in body["message"]


def test_register_retries_terminal_failed_job_with_fresh_reindex_key(isolated_session, monkeypatch):
    existing = RepositoryORM(id=15, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    isolated_session.scalars.return_value.all.return_value = [existing]
    isolated_session.scalar.side_effect = [None, 0]  # no ready snapshot, 0 files
    isolated_session.execute.side_effect = _mock_execute_for_registration(
        active=None, job_statuses=["failed", "queued"]
    )
    keys = []

    def fake_enqueue(session, repo_id, key, *, max_attempts=3):
        keys.append((repo_id, key, max_attempts))
        return 80 + len(keys)

    monkeypatch.setattr(repos, "enqueue_job", fake_enqueue)

    response = client.post("/api/repos", json={"url": "https://github.com/owner/repo"})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["repo_id"] == 15
    assert "82" in body["message"]
    assert len(keys) == 2
    assert keys[0][1] == f"register:{repos.INDEX_VERSION}"
    assert keys[1][1].startswith(f"reindex:{repos.INDEX_VERSION}:")


def test_reindex_endpoint_enqueues_reindex_job(isolated_session, monkeypatch):
    existing = RepositoryORM(id=7, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    isolated_session.get.return_value = existing
    isolated_session.scalar.return_value = existing
    isolated_session.execute.side_effect = _mock_execute_for_registration(active=None, job_statuses=["queued"])
    keys = []
    monkeypatch.setattr(repos, "enqueue_job", lambda session, repo_id, key, **kw: keys.append(key) or 91)

    response = client.post("/api/repos/7/reindex")
    assert response.status_code == 202, response.text
    body = response.json()
    RegisterRepoResponse.model_validate(body)
    assert body["repo_id"] == 7
    assert "Re-indexing queued" in body["message"]
    assert len(keys) == 1 and keys[0].startswith(f"reindex:{repos.INDEX_VERSION}:")


def test_reindex_endpoint_returns_404_when_missing(isolated_session):
    isolated_session.get.return_value = None
    response = client.post("/api/repos/999/reindex")
    assert response.status_code == 404


def test_cancel_endpoint_stops_active_jobs(isolated_session, monkeypatch):
    existing = RepositoryORM(id=7, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    isolated_session.get.return_value = existing
    cancelled = []
    monkeypatch.setattr(repos, "cancel_active_jobs", lambda session, repo_id: cancelled.append(repo_id) or [91])

    response = client.post("/api/repos/7/cancel")
    assert response.status_code == 200, response.text
    body = response.json()
    RegisterRepoResponse.model_validate(body)
    assert cancelled == [7]
    assert "Stopped indexing job 91" in body["message"]


def test_cancel_endpoint_handles_no_active_job(isolated_session, monkeypatch):
    existing = RepositoryORM(id=7, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    isolated_session.get.return_value = existing
    monkeypatch.setattr(repos, "cancel_active_jobs", lambda session, repo_id: [])

    response = client.post("/api/repos/7/cancel")
    assert response.status_code == 200, response.text
    assert "No active indexing job" in response.json()["message"]


def test_resume_embeddings_queues_backfill_job_for_missing_chunks(isolated_session, monkeypatch):
    existing = RepositoryORM(id=7, full_name="owner/repo", remote_url="https://github.com/owner/repo")
    isolated_session.get.return_value = existing
    isolated_session.scalar.side_effect = [
        SimpleNamespace(id=14, status="ready"),  # ready snapshot
        50,                                      # 50 missing chunks
    ]
    isolated_session.execute.return_value.mappings.return_value.one_or_none.return_value = None
    keys = []
    monkeypatch.setattr(repos, "enqueue_job", lambda s, r, k, **kw: keys.append(k) or 105)

    response = client.post("/api/repos/7/embeddings/resume")
    assert response.status_code == 202, response.text
    assert "50 remaining chunks" in response.json()["message"]
    assert len(keys) == 1 and keys[0].startswith("embed:14:")


def test_list_repositories_deduplicates_and_orders_ready_first(isolated_session):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    r_dup = RepositoryORM(id=1, full_name="nishtha911/RepoScope", remote_url="https://github.com/nishtha911/RepoScope.git")
    r_ready = RepositoryORM(id=33, full_name="nishtha911/reposcope", remote_url="https://github.com/nishtha911/RepoScope")
    r_other = RepositoryORM(id=40, full_name="octocat/hello", remote_url="https://github.com/octocat/hello")
    snap_33 = SimpleNamespace(id=10, repository_id=33, status="ready", commit_sha="a" * 40, indexed_at=now)
    job_33 = SimpleNamespace(id=50, repository_id=33, idempotency_key="register:v1", status="succeeded", progress_percent=100, progress_stage="ready", error_message=None)
    job_40 = SimpleNamespace(id=51, repository_id=40, idempotency_key="register:v1", status="failed", progress_percent=20, progress_stage="embedding", error_message="EmbeddingQuotaError")

    isolated_session.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[r_other, r_ready, r_dup])),
        MagicMock(all=MagicMock(return_value=[snap_33])),
        MagicMock(all=MagicMock(return_value=[job_40, job_33])),
    ]
    isolated_session.execute.side_effect = [
        MagicMock(all=MagicMock(return_value=[(33, 18)])),       # file_counts
        MagicMock(all=MagicMock(return_value=[(33, 140)])),      # symbol_counts
        MagicMock(all=MagicMock(return_value=[(33, 140, 140)])), # chunk_totals
    ]

    response = client.get("/api/repos")
    assert response.status_code == 200, response.text
    items = response.json()
    assert len(items) == 2
    for item in items:
        RepositoryListItem.model_validate(item)
    assert items[0]["id"] == 33
    assert items[0]["status"] == "ready"
    assert items[0]["file_count"] == 18
    assert items[0]["symbol_count"] == 140
    assert items[1]["id"] == 40
    assert items[1]["status"] == "failed"
    assert items[1]["ingestion_error"] == "EmbeddingQuotaError"


def test_publish_clears_existing_index_only_for_reindex_jobs(monkeypatch):
    prepared = SimpleNamespace(index_version="v-test")
    monkeypatch.setattr(publishing, "_validate", lambda _: ({}, {}, {}, {}, {}, set(), 0))
    cleared = []
    monkeypatch.setattr(publishing, "_clear_existing_repository_index", lambda session, repo_id: cleared.append(repo_id))

    session = MagicMock()
    session.__enter__.return_value = session
    factory = MagicMock()
    factory.begin.return_value = session

    session.scalar.side_effect = [
        RepositoryORM(id=5, full_name="o/r", remote_url="https://github.com/o/r"),
        None,  # no snapshot for new SHA
        12,    # existing_files > 0
        12,    # existing_chunks > 0
        4,     # other_ready snapshot
    ]
    session.execute.return_value.scalar_one_or_none.return_value = 1

    non_reindex = ClaimedJob(id=1, repository_id=5, idempotency_key="register:v-test", attempts=1, max_attempts=3, lease_token="tok")
    with pytest.raises(publishing.PublicationConflictError, match="safe replacement"):
        publishing.publish_prepared_index(non_reindex, prepared, commit_sha="b" * 40, session_factory=factory)
    assert cleared == []

    # Now verify a reindex: job triggers _clear_existing_repository_index
    session.scalar.side_effect = [
        RepositoryORM(id=5, full_name="o/r", remote_url="https://github.com/o/r"),
        None,  # no snapshot for new SHA
        12,    # existing_files > 0
        12,    # existing_chunks > 0
        4,     # other_ready snapshot
        0,     # missing_lexical == 0
    ]
    added = []
    session.add.side_effect = added.append
    def flush():
        if added and getattr(added[0], "id", None) is None:
            added[0].id = 77
    session.flush.side_effect = flush
    monkeypatch.setattr(publishing, "mark_job_succeeded", lambda s, j: None)

    reindex_job = ClaimedJob(id=2, repository_id=5, idempotency_key="reindex:v-test:abc", attempts=1, max_attempts=3, lease_token="tok")
    result = publishing.publish_prepared_index(reindex_job, prepared, commit_sha="b" * 40, session_factory=factory)
    assert cleared == [5]
    assert result.snapshot_id == 77
    assert not result.reused
