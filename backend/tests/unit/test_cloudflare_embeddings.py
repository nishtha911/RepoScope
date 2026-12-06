"""Offline tests for Cloudflare Workers AI embeddings, routing, and lexical fallback."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from fastapi.testclient import TestClient
import httpx
import pytest

from reposcope.api import repos
from reposcope.jobs import embedding_backfill
from reposcope.main import app
from reposcope.rag import qa_service as qa
from reposcope.retrieval import cloudflare_embeddings as cf
from reposcope.retrieval import embeddings
from reposcope.retrieval import search_service
from reposcope.retrieval.expanded_pipeline import ExpandedRetrievalResult
from reposcope.retrieval.graph_expand import GraphExpansionResult

VECTOR = [3.0] + [0.0] * 383
FAKE_ACCOUNT = "1234567890abcdef1234567890abcdef"
FAKE_TOKEN = "cf-synthetic-token-not-real-secret"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", FAKE_ACCOUNT)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", FAKE_TOKEN)
    monkeypatch.delenv("REPOSCOPE_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setattr(cf.time, "sleep", Mock())

    def forbidden():
        raise AssertionError("Real network transport is forbidden in unit tests")

    monkeypatch.setattr(cf, "_new_client", forbidden)


def transport(monkeypatch, handler):
    monkeypatch.setattr(
        cf,
        "_new_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False),
    )


def ok_response(count: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={"success": True, "result": {"shape": [count, 384], "data": [VECTOR] * count}},
    )


def test_cloudflare_batch_embeds_and_normalizes(monkeypatch):
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append((str(request.url), request.headers.get("authorization"), body))
        return ok_response(len(body["text"]))

    transport(monkeypatch, handler)
    vectors = embeddings.embed_texts(["def a(): pass", "def b(): pass"])
    assert len(vectors) == 2
    assert vectors[0] == [1.0] + [0.0] * 383
    assert len(calls) == 1
    url, auth, body = calls[0]
    assert FAKE_ACCOUNT in url
    assert FAKE_TOKEN not in url
    assert auth == f"Bearer {FAKE_TOKEN}"
    assert body == {"text": ["def a(): pass", "def b(): pass"]}


def test_cloudflare_query_uses_bge_prefix(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return ok_response(1)

    transport(monkeypatch, handler)
    vec = embeddings.embed_query("  how does login work  ")
    assert vec == [1.0] + [0.0] * 383
    assert seen == [
        {"text": [cf.BGE_QUERY_PREFIX + "how does login work"]}
    ]


def test_cloudflare_400_bisects_and_shrinks_oversized_text(monkeypatch):
    seen_lengths = []

    def handler(request):
        texts = json.loads(request.content)["text"]
        seen_lengths.append([len(t) for t in texts])
        if any(len(t) > 700 for t in texts):
            return httpx.Response(400, json={"success": False})
        return ok_response(len(texts))

    transport(monkeypatch, handler)
    vectors = cf.embed_texts(["short text", "x" * 1000], batch_size=2)
    assert len(vectors) == 2
    assert vectors[0] == [1.0] + [0.0] * 383
    assert vectors[1] == [1.0] + [0.0] * 383
    assert [10, 1000] in seen_lengths
    assert [650] in seen_lengths


def test_cloudflare_quota_and_auth_errors_sanitized(monkeypatch):
    monkeypatch.setattr(cf, "_BATCH_MAX_ATTEMPTS", 2)
    transport(monkeypatch, lambda _: httpx.Response(429, text=FAKE_TOKEN))
    with pytest.raises(cf.EmbeddingQuotaError) as quota_err:
        cf.embed_texts(["hello"])
    assert FAKE_TOKEN not in str(quota_err.value)

    transport(monkeypatch, lambda _: httpx.Response(401, text=FAKE_TOKEN))
    with pytest.raises(cf.EmbeddingAuthenticationError) as auth_err:
        cf.embed_query("hello")
    assert FAKE_TOKEN not in str(auth_err.value)


def test_provider_selection_and_backfill_defaults(monkeypatch):
    assert embeddings.active_provider() == "cloudflare"
    assert embedding_backfill._default_batch_size() == 50
    assert embedding_backfill._default_max_text_chars() == 1400
    assert embedding_backfill._default_stagger_seconds() == pytest.approx(0.1)

    monkeypatch.setenv("REPOSCOPE_EMBEDDING_PROVIDER", "gemini")
    assert embeddings.active_provider() == "gemini"
    assert embedding_backfill._default_batch_size() == 20
    assert embedding_backfill._default_max_text_chars() == 6000
    assert embedding_backfill._default_stagger_seconds() == pytest.approx(4.0)

    monkeypatch.setenv("REPOSCOPE_EMBEDDING_PROVIDER", "unknown")
    with pytest.raises(cf.EmbeddingConfigurationError):
        embeddings.active_provider()


def test_search_service_hybrid_falls_back_to_lexical_on_quota_error(monkeypatch):
    session = Mock()
    session.get.return_value = SimpleNamespace(id=33)
    session.scalar.return_value = SimpleNamespace(
        id=9, status="ready", index_version=embeddings.get_index_version()
    )
    symbol = SimpleNamespace(id=101, name="run", qualname="Example.run")
    session.execute.return_value.all.return_value = [(symbol, "sample/core.py")]

    calls = []

    def hybrid_stub(sess, **kwargs):
        calls.append(kwargs)
        if kwargs.get("include_vector", True):
            raise cf.EmbeddingQuotaError("quota exceeded")
        return [SimpleNamespace(symbol_id=101, repo_id=33, text="def run(): pass", score=0.03)]

    monkeypatch.setattr(search_service.pipeline, "search_chunks_hybrid", hybrid_stub)
    res = search_service.run_repository_search(session, repo_id=33, query="run", mode="hybrid")
    assert len(res.hits) == 1
    assert res.hits[0].symbol_id == 101
    assert len(calls) == 2 and calls[1]["include_vector"] is False


def test_qa_prepare_context_falls_back_when_no_embeddings(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = SimpleNamespace(id=33)
    session.scalar.side_effect = [
        SimpleNamespace(id=9, status="ready", commit_sha="a" * 40, index_version=embeddings.get_index_version()),
        None,  # has_embeddings -> None (0 chunks embedded)
    ]
    factory = Mock(return_value=session)

    expanded_calls = []

    def fake_expanded(sess, repo_id, question, **kwargs):
        expanded_calls.append(kwargs)
        return ExpandedRetrievalResult(
            hybrid_hits=(),
            expansion=GraphExpansionResult(
                repository_id=repo_id,
                intent="general",
                seeds=(),
                symbols=(),
                gaps=(),
                truncated=False,
                truncation_reasons=(),
            ),
            context_chunks=(),
        )

    fake_pack = SimpleNamespace(
        repository_id=33,
        snapshot_id=9,
        commit_sha="a" * 40,
        entries=(),
        gaps=("Vector embeddings have not been generated yet; retrieval used exact-symbol, lexical, and dependency-graph matching only.",),
    )

    monkeypatch.setattr("reposcope.retrieval.expanded_pipeline.search_chunks_hybrid_expanded", fake_expanded)
    monkeypatch.setattr("reposcope.rag.pipeline.assemble_evidence_pack", lambda *a, **kw: fake_pack)
    monkeypatch.setattr(qa, "_validated", lambda p: p)

    prepared = qa.prepare_question_context(factory, 33, "how does auth work?")
    assert prepared.pack.snapshot_id == 9
    assert len(expanded_calls) == 1
    assert expanded_calls[0]["include_vector"] is False


def test_resume_embeddings_migrates_empty_snapshot_version_and_blocks_mixed(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    factory = MagicMock()
    factory.begin.return_value = session
    monkeypatch.setattr(repos, "SessionLocal", factory)
    monkeypatch.setattr(repos, "enqueue_job", lambda *a, **kw: 77)

    session.get.return_value = SimpleNamespace(id=5)
    snap = SimpleNamespace(id=13, status="ready", index_version="python-symbols-gemini-embedding-001-d384-codequery-v1")
    session.execute.return_value.mappings.return_value.one_or_none.return_value = None

    # Case 1: 0 embedded chunks -> safely adopts active version and queues embed job
    session.scalar.side_effect = [snap, 0, 10940]
    with TestClient(app) as client:
        res = client.post("/api/repos/5/embeddings/resume")
        assert res.status_code == 202
        assert snap.index_version == cf.INDEX_VERSION
        assert "10940" in res.json()["message"]

        # Case 2: >0 embedded chunks with old version -> fails closed with 409
        snap_mixed = SimpleNamespace(id=14, status="ready", index_version="python-symbols-gemini-embedding-001-d384-codequery-v1")
        session.scalar.side_effect = [snap_mixed, 50]
        res2 = client.post("/api/repos/5/embeddings/resume")
        assert res2.status_code == 409
