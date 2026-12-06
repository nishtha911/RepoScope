"""Staggered, incremental chunk embedding backfill for ready snapshots."""
from dataclasses import dataclass
from math import isfinite
import os
import time
from typing import Callable

from sqlalchemy import func, select, text

from reposcope.jobs.queue import ClaimedJob, LeaseLostError, mark_job_succeeded
from reposcope.models import Chunk, File, Symbol
from reposcope.retrieval.gemini_embeddings import EMBEDDING_DIMENSION


@dataclass(frozen=True)
class BackfillOutcome:
    embedded_now: int
    total_chunks: int
    embedded_chunks: int


def _default_stagger_seconds() -> float:
    raw = os.getenv("REPOSCOPE_EMBED_STAGGER_SECONDS", "3.5").strip()
    try:
        value = float(raw)
    except ValueError:
        return 3.5
    return max(0.0, min(60.0, value)) if isfinite(value) else 3.5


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
    batch_size: int = 100,
    stagger_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> BackfillOutcome:
    """Embed missing chunks in bounded batches, committing each batch immediately."""
    if embedder is None:
        from reposcope.retrieval.embeddings import embed_texts
        embedder = embed_texts
    check = checkpoint or (lambda: None)
    report = on_progress or (lambda _pct, _stage: None)
    delay = _default_stagger_seconds() if stagger_seconds is None else stagger_seconds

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
                .limit(batch_size)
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
            pct = min(99, max(1, int((embedded_before / total_chunks) * 100)))
            report(pct, "embedding")

        chunk_ids = [int(chunk_id) for chunk_id, _ in rows]
        texts = [text_body for _, text_body in rows]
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
            pct = min(99, max(1, int((done_total / total_chunks) * 100)))
            report(pct, "embedding")

        if len(rows) == batch_size and delay > 0:
            remaining = delay
            while remaining > 0:
                check()
                step = min(0.5, remaining)
                sleep(step)
                remaining -= step
