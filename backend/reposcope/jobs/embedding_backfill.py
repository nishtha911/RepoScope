"""Staggered, incremental chunk embedding backfill for ready snapshots."""
from dataclasses import dataclass
from math import isfinite
import os
import time
from typing import Callable

from sqlalchemy import func, select, text

from reposcope.jobs.queue import ClaimedJob, LeaseLostError, mark_job_succeeded
from reposcope.models import Chunk, File, Symbol
from reposcope.retrieval.embeddings import EMBEDDING_DIMENSION, active_provider


@dataclass(frozen=True)
class BackfillOutcome:
    embedded_now: int
    total_chunks: int
    embedded_chunks: int


def _env_float(name: str, default: float, *, low: float, high: float) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(low, min(high, value)) if isfinite(value) else default


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(low, min(high, value))


def _is_cloudflare() -> bool:
    return active_provider() == "cloudflare"


def _default_stagger_seconds() -> float:
    default = 0.1 if _is_cloudflare() else 4.0
    return _env_float("REPOSCOPE_EMBED_STAGGER_SECONDS", default, low=0.0, high=60.0)


def _default_batch_size() -> int:
    default = 50 if _is_cloudflare() else 20
    return _env_int("REPOSCOPE_EMBED_BATCH_SIZE", default, low=1, high=100)


def _default_max_batch_chars() -> int:
    default = 60000 if _is_cloudflare() else 18000
    return _env_int("REPOSCOPE_EMBED_MAX_BATCH_CHARS", default, low=1000, high=200000)


def _default_max_text_chars() -> int:
    default = 1400 if _is_cloudflare() else 6000
    return _env_int("REPOSCOPE_EMBED_MAX_TEXT_CHARS", default, low=500, high=50000)


def _default_target_chars_per_sec() -> float:
    default = 50000.0 if _is_cloudflare() else 1100.0
    return _env_float("REPOSCOPE_EMBED_TARGET_CHARS_PER_SEC", default, low=100.0, high=100000.0)


def _prepare_embedding_text(body: str, max_chars: int) -> str:
    if len(body) <= max_chars:
        return body
    return body[:max_chars]


def _select_budgeted_batch(
    rows: list[tuple[int, str]],
    *,
    max_batch_chars: int,
    max_text_chars: int,
) -> tuple[list[int], list[str], int]:
    """Take at least one row and up to max_batch_chars of trimmed embedding text."""
    chunk_ids: list[int] = []
    texts: list[str] = []
    total_chars = 0
    for chunk_id, raw_text in rows:
        trimmed = _prepare_embedding_text(raw_text, max_text_chars)
        if chunk_ids and total_chars + len(trimmed) > max_batch_chars:
            break
        chunk_ids.append(int(chunk_id))
        texts.append(trimmed)
        total_chars += len(trimmed)
    return chunk_ids, texts, total_chars


def _validate_batch_vectors(vectors, expected: int) -> list[list[float]]:
    if len(vectors) != expected:
        raise ValueError("Embedding count mismatch")
    cleaned: list[list[float]] = []
    for row in vectors:
        values = [float(v) for v in row]
        if len(values) != EMBEDDING_DIMENSION or not all(isfinite(v) for v in values):
            raise ValueError("Invalid embedding vector")
        if sum(v * v for v in values) <= 0:
            raise ValueError("Zero embedding vector")
        cleaned.append(values)
    return cleaned


def run_embedding_backfill(
    job: ClaimedJob,
    *,
    session_factory,
    embedder: Callable | None = None,
    checkpoint: Callable[[], None] | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    batch_size: int | None = None,
    max_batch_chars: int | None = None,
    max_text_chars: int | None = None,
    stagger_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> BackfillOutcome:
    """Embed missing chunks in token-budgeted batches, committing each batch immediately."""
    if embedder is None:
        from reposcope.retrieval.embeddings import embed_texts
        embedder = embed_texts
    check = checkpoint or (lambda: None)
    report = on_progress or (lambda _pct, _stage: None)
    effective_batch_size = _default_batch_size() if batch_size is None else batch_size
    effective_max_batch_chars = (
        _default_max_batch_chars() if max_batch_chars is None else max_batch_chars
    )
    effective_max_text_chars = (
        _default_max_text_chars() if max_text_chars is None else max_text_chars
    )
    base_delay = _default_stagger_seconds() if stagger_seconds is None else stagger_seconds
    target_chars_per_sec = _default_target_chars_per_sec()

    embedded_now = 0
    while True:
        check()
        with session_factory() as session:
            total_chunks = int(
                session.scalar(
                    select(func.count(Chunk.id)).where(Chunk.repo_id == job.repository_id)
                ) or 0
            )
            embedded_before = int(
                session.scalar(
                    select(func.count(Chunk.id)).where(
                        Chunk.repo_id == job.repository_id,
                        Chunk.embedding.is_not(None),
                    )
                ) or 0
            )
            rows = session.execute(
                select(Chunk.id, Chunk.text)
                .join(Symbol, Symbol.id == Chunk.symbol_id)
                .join(File, File.id == Symbol.file_id)
                .where(
                    Chunk.repo_id == job.repository_id,
                    File.repository_id == job.repository_id,
                    Chunk.embedding.is_(None),
                )
                .order_by(Chunk.id)
                .limit(effective_batch_size)
            ).all()

        if not rows:
            with session_factory.begin() as session:
                session.execute(text("SET LOCAL lock_timeout = '5s'"))
                session.execute(text("SET LOCAL statement_timeout = '15s'"))
                mark_job_succeeded(session, job)
            return BackfillOutcome(
                embedded_now=embedded_now,
                total_chunks=total_chunks,
                embedded_chunks=embedded_before,
            )

        if embedded_now == 0 and total_chunks > 0:
            pct = min(99, int((embedded_before / total_chunks) * 100))
            report(pct, "embedding")

        chunk_ids, texts, batch_chars = _select_budgeted_batch(
            [(int(cid), body) for cid, body in rows],
            max_batch_chars=effective_max_batch_chars,
            max_text_chars=effective_max_text_chars,
        )
        vectors = _validate_batch_vectors(embedder(texts, batch_size=len(texts)), len(texts))

        check()
        with session_factory.begin() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("SET LOCAL statement_timeout = '30s'"))
            owned = session.execute(text("""
                SELECT id FROM ingestion_jobs
                WHERE id = :id AND repository_id = :repo_id AND status = 'running'
                  AND lease_token = :token AND leased_until > clock_timestamp()
                FOR UPDATE
            """), {
                "id": job.id,
                "repo_id": job.repository_id,
                "token": job.lease_token,
            }).scalar_one_or_none()
            if owned is None:
                raise LeaseLostError(f"Job {job.id} has no matching active lease")

            stored = session.scalars(
                select(Chunk).where(Chunk.id.in_(chunk_ids), Chunk.repo_id == job.repository_id)
            ).all()
            vec_by_id = dict(zip(chunk_ids, vectors))
            for chunk_row in stored:
                chunk_row.embedding = vec_by_id[chunk_row.id]

        embedded_now += len(chunk_ids)
        done_total = embedded_before + len(chunk_ids)
        if total_chunks > 0:
            pct = min(99, int((done_total / total_chunks) * 100))
            report(pct, "embedding")

        has_more = len(chunk_ids) < len(rows) or len(rows) == effective_batch_size
        if has_more and base_delay > 0:
            if stagger_seconds is not None:
                remaining = base_delay
            else:
                remaining = min(60.0, max(base_delay, batch_chars / target_chars_per_sec))
            while remaining > 0:
                check()
                step = min(0.5, remaining)
                sleep(step)
                remaining -= step
