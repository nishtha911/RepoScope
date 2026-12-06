"""Unit tests for two-phase indexing and staggered background embedding backfill."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from reposcope.ingestion.index_preparation import prepare_python_index
from reposcope.ingestion import publishing
from reposcope.jobs import embedding_backfill
from reposcope.jobs.queue import ClaimedJob
from reposcope.jobs.worker import WorkerServices, run_once
from reposcope.models.repository import Repository as RepositoryORM


def test_prepare_without_embeddings_skips_embedder(tmp_path):
    (tmp_path / "example.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    called = []
    prepared = prepare_python_index(
        tmp_path,
        embedder=lambda t: called.append(t) or [],
        include_embeddings=False,
    )
    assert called == []
    assert len(prepared.chunks) == 1
    assert prepared.embeddings == ()


def test_publish_without_embeddings_enqueues_embed_job(monkeypatch):
    prepared = SimpleNamespace(index_version="v-test", embeddings=(), chunks=(object(),))
    monkeypatch.setattr(
        publishing,
        "_validate",
        lambda _p: (
            {"a.py": SimpleNamespace()},
            {"k1": ("a.py", SimpleNamespace(name="f", qualname="f", kind="function", start_line=1, end_line=2, parent_key=None))},
            {},
            {"k1": SimpleNamespace(text="def f(): pass")},
            {},
            set(),
            0,
        ),
    )
    session = MagicMock()
    session.__enter__.return_value = session
    factory = MagicMock()
    factory.begin.return_value = session
    session.scalar.side_effect = [
        RepositoryORM(id=5, full_name="o/r", remote_url="https://github.com/o/r"),
        None,  # snapshot
        0,     # existing_files
        0,     # existing_chunks
        None,  # other_ready
        0,     # missing_lexical
    ]
    session.execute.return_value.scalar_one_or_none.return_value = 1

    added = []
    def add_one(obj):
        if getattr(obj, "id", None) is None:
            obj.id = 10 + len(added)
        added.append(obj)
    def add_all(objs):
        for o in objs:
            add_one(o)
    session.add.side_effect = add_one
    session.add_all.side_effect = add_all

    enqueued = []
    monkeypatch.setattr(publishing, "mark_job_succeeded", lambda s, j: None)
    monkeypatch.setattr(publishing, "enqueue_job", lambda s, repo_id, key, **kw: enqueued.append((repo_id, key)) or 99)

    job = ClaimedJob(id=1, repository_id=5, idempotency_key="register:v-test", attempts=1, max_attempts=3, lease_token="tok")
    result = publishing.publish_prepared_index(job, prepared, commit_sha="b" * 40, session_factory=factory)
    assert result.snapshot_id == 10
    assert len(enqueued) == 1
    assert enqueued[0][0] == 5 and enqueued[0][1].startswith("embed:10:")


def test_staggered_backfill_commits_per_batch_and_preserves_progress_on_quota_error(monkeypatch):
    # Simulate 2 batches of 2 chunks; batch 1 succeeds, batch 2 raises RuntimeError("EmbeddingQuotaError").
    stored_chunks = {
        1: SimpleNamespace(id=1, text="chunk 1", embedding=None),
        2: SimpleNamespace(id=2, text="chunk 2", embedding=None),
        3: SimpleNamespace(id=3, text="chunk 3", embedding=None),
    }

    class FakeSession:
        def __init__(self):
            self.committed = False
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc, tb):
            if exc_type is None:
                self.committed = True
        def scalar(self, stmt):
            # Alternates total_chunks (3) and embedded_before (count non-None)
            sql = str(stmt)
            if "IS NOT NULL" in sql:
                return sum(1 for c in stored_chunks.values() if c.embedding is not None)
            return len(stored_chunks)
        def execute(self, stmt, params=None):
            sql = str(stmt)
            res = MagicMock()
            if "FROM ingestion_jobs" in sql:
                res.scalar_one_or_none.return_value = 7
                return res
            if "FROM chunks" in sql:
                missing = [(c.id, c.text) for c in stored_chunks.values() if c.embedding is None][:2]
                res.all.return_value = missing
                return res
            return res
        def scalars(self, stmt):
            return MagicMock(all=MagicMock(return_value=[c for c in stored_chunks.values() if c.embedding is None][:2]))

    factory = MagicMock(side_effect=lambda: FakeSession())
    factory.begin.side_effect = lambda: FakeSession()

    calls = []
    def flaky_embedder(texts, batch_size=100):
        calls.append(list(texts))
        if len(calls) == 1:
            return [[1.0] + [0.0] * 383 for _ in texts]
        raise RuntimeError("EmbeddingQuotaError")

    slept = []
    progress_updates = []
    job = ClaimedJob(id=7, repository_id=42, idempotency_key="embed:10:abc", attempts=1, max_attempts=3, lease_token="tok")

    with pytest.raises(RuntimeError, match="EmbeddingQuotaError"):
        embedding_backfill.run_embedding_backfill(
            job,
            session_factory=factory,
            embedder=flaky_embedder,
            on_progress=lambda pct, st: progress_updates.append((pct, st)),
            batch_size=2,
            stagger_seconds=1.5,
            sleep=slept.append,
        )

    # First batch (chunks 1 and 2) stayed saved despite batch 2 failing; stagger ran between batches
    assert stored_chunks[1].embedding is not None
    assert stored_chunks[2].embedding is not None
    assert stored_chunks[3].embedding is None
    assert sum(slept) == pytest.approx(1.5)
    assert any(st == "embedding" for _, st in progress_updates)


def test_worker_routes_embed_jobs_without_cloning(tmp_path):
    job = ClaimedJob(id=8, repository_id=42, idempotency_key="embed:10:xyz", attempts=1, max_attempts=3, lease_token="tok")
    embed_calls = []
    services = WorkerServices(
        claim=lambda *a: job,
        renew=lambda *a: None,
        fail=lambda *a: "failed",
        repository_url=lambda *a: (_ for _ in ()).throw(AssertionError("should not clone")),
        clone=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not clone")),
        prepare=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not prepare")),
        publish=lambda *a: (_ for _ in ()).throw(AssertionError("should not publish")),
        read_commit=lambda *a: (_ for _ in ()).throw(AssertionError("should not read commit")),
        progress=lambda *a: None,
        embed_backfill=lambda j, *, check_cancelled, on_progress=None: embed_calls.append(j.id) or "ok",
    )
    outcome = run_once(services, tmp_path)
    assert outcome.status == "succeeded"
    assert embed_calls == [8]


def test_budgeted_batch_selection_trims_and_caps_chars():
    rows = [(1, "a" * 9000), (2, "b" * 5000), (3, "c" * 5000), (4, "d" * 5000)]
    ids, texts, total_chars = embedding_backfill._select_budgeted_batch(
        rows, max_batch_chars=12000, max_text_chars=6000
    )
    assert ids == [1, 2]
    assert len(texts[0]) == 6000
    assert len(texts[1]) == 5000
    assert total_chars == 11000


def test_embedding_progress_fields_reflects_actual_chunks_without_oscillating():
    from reposcope.api.repos import _embedding_progress_fields

    running_job = SimpleNamespace(status="running", progress_percent=1, error_message="EmbeddingQuotaError")
    queued_job = SimpleNamespace(status="queued", progress_percent=1, error_message="EmbeddingQuotaError")

    running = _embedding_progress_fields(10940, 0, running_job)
    queued = _embedding_progress_fields(10940, 0, queued_job)

    assert running["embedding_progress_percent"] == 0
    assert queued["embedding_progress_percent"] == 0
    assert _embedding_progress_fields(10940, 220, running_job)["embedding_progress_percent"] == 2

