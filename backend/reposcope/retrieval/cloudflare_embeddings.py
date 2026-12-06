"""Hosted Cloudflare Workers AI embeddings (@cf/baai/bge-small-en-v1.5).

No model downloads, database access, or local ML. Credentials are read at
request time, never placed in URLs, and never included in exceptions.
"""
from concurrent.futures import ThreadPoolExecutor
import math
import os
import re
import time

import httpx

from reposcope.retrieval.gemini_embeddings import (
    EMBEDDING_DIMENSION,
    EmbeddingAuthenticationError,
    EmbeddingConfigurationError,
    EmbeddingQuotaError,
    EmbeddingResponseError,
    EmbeddingTransportError,
    GeminiEmbeddingError,
    _new_client,
    _normalize,
    _validate_text,
)

MODEL_NAME = "@cf/baai/bge-small-en-v1.5"
INDEX_VERSION = "python-symbols-cf-bge-small-en-v1.5-d384-v1"
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
_RETRYABLE = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 2
_MAX_RETRY_DELAY_SECONDS = 10.0
_BATCH_MAX_ATTEMPTS = 5
_BATCH_MAX_RETRY_DELAY_SECONDS = 30.0
_MIN_SHRINK_CHARS = 300


def _credentials() -> tuple[str, str]:
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not token:
        raise EmbeddingConfigurationError(
            "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set"
        )
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", account_id):
        raise EmbeddingConfigurationError("CLOUDFLARE_ACCOUNT_ID has an invalid format")
    if "\n" in token or "\r" in token:
        raise EmbeddingConfigurationError("CLOUDFLARE_API_TOKEN has an invalid format")
    return account_id, token


def _endpoint(account_id: str) -> str:
    return (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        f"/ai/run/{MODEL_NAME}"
    )


def _parse_vectors(response: httpx.Response, expected_count: int) -> list[list[float]]:
    try:
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise EmbeddingResponseError("Cloudflare embedding request was unsuccessful")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise EmbeddingResponseError("Malformed Cloudflare embedding response")
        rows = result.get("data")
        if not isinstance(rows, list) or len(rows) != expected_count:
            raise EmbeddingResponseError("Unexpected Cloudflare embedding count")
        return [_normalize(row) for row in rows]
    except EmbeddingResponseError:
        raise
    except (ValueError, AttributeError, TypeError):
        raise EmbeddingResponseError("Malformed Cloudflare embedding response") from None


def _retry_delay(response: httpx.Response, attempt: int, *, default_base: float, cap: float) -> float:
    default_delay = min(default_base * (2 ** attempt), cap)
    try:
        header_delay = float(response.headers.get("Retry-After", str(default_delay)))
        if math.isfinite(header_delay):
            return max(default_delay, header_delay)
    except (TypeError, ValueError):
        pass
    return default_delay


def _post_batch(
    client: httpx.Client,
    url: str,
    token: str,
    batch_texts: list[str],
    *,
    max_attempts: int,
    max_retry_delay: float,
    shrink_depth: int = 0,
) -> list[list[float]]:
    headers = {"Authorization": f"Bearer {token}"}
    for attempt in range(max_attempts):
        try:
            response = client.post(url, headers=headers, json={"text": batch_texts})
        except httpx.TransportError:
            if attempt + 1 < max_attempts:
                time.sleep(min(1.0 * (2 ** attempt), 10.0))
                continue
            raise EmbeddingTransportError(
                "Cloudflare embedding transport failed after bounded attempts"
            ) from None

        status = response.status_code
        if status == 200:
            return _parse_vectors(response, len(batch_texts))
        if status in {401, 403}:
            raise EmbeddingAuthenticationError(
                "Cloudflare embedding credentials or account access were rejected"
            )
        # bge-small-en-v1.5 rejects inputs >512 tokens with HTTP 400/413 instead
        # of truncating server-side. Isolate or shrink oversized code snippets.
        if status in {400, 413}:
            if len(batch_texts) > 1:
                mid = len(batch_texts) // 2
                left = _post_batch(
                    client, url, token, batch_texts[:mid],
                    max_attempts=max_attempts, max_retry_delay=max_retry_delay,
                    shrink_depth=shrink_depth,
                )
                right = _post_batch(
                    client, url, token, batch_texts[mid:],
                    max_attempts=max_attempts, max_retry_delay=max_retry_delay,
                    shrink_depth=shrink_depth,
                )
                return left + right
            text = batch_texts[0]
            if shrink_depth < 3 and len(text) > _MIN_SHRINK_CHARS:
                shorter = text[: max(_MIN_SHRINK_CHARS, int(len(text) * 0.65))]
                return _post_batch(
                    client, url, token, [shorter],
                    max_attempts=max_attempts, max_retry_delay=max_retry_delay,
                    shrink_depth=shrink_depth + 1,
                )
            raise GeminiEmbeddingError(
                f"Cloudflare embedding request failed with HTTP {status}"
            )
        if status in _RETRYABLE and attempt + 1 < max_attempts:
            delay = _retry_delay(
                response,
                attempt,
                default_base=2.0 if status == 429 else 1.0,
                cap=max_retry_delay,
            )
            if math.isfinite(delay) and 0 <= delay <= max_retry_delay:
                time.sleep(delay)
                continue
        if status == 429:
            raise EmbeddingQuotaError(
                "Cloudflare embedding quota unavailable; retry later"
            )
        raise GeminiEmbeddingError(
            f"Cloudflare embedding request failed with HTTP {status}"
        )
    raise GeminiEmbeddingError("Cloudflare embedding attempts exhausted")


def embed_texts(texts: list[str], batch_size: int = 50) -> list[list[float]]:
    """Embed code chunks concurrently via Cloudflare Workers AI."""
    if not isinstance(texts, list):
        raise TypeError("texts must be a list")
    if type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError("batch_size must be an integer from 1 to 100")
    if len(texts) > 100000:
        raise ValueError("Too many embedding inputs")
    for text in texts:
        _validate_text(text, 100000)
    if not texts:
        return []

    account_id, token = _credentials()
    url = _endpoint(account_id)
    try:
        concurrency = int(os.getenv("CLOUDFLARE_EMBEDDING_CONCURRENCY", "4"))
    except ValueError:
        raise EmbeddingConfigurationError(
            "CLOUDFLARE_EMBEDDING_CONCURRENCY must be an integer"
        ) from None
    if not 1 <= concurrency <= 8:
        raise EmbeddingConfigurationError(
            "CLOUDFLARE_EMBEDDING_CONCURRENCY must be between 1 and 8"
        )

    batches = [texts[start : start + batch_size] for start in range(0, len(texts), batch_size)]

    def run_batch(batch: list[str]) -> list[list[float]]:
        with _new_client() as client:
            return _post_batch(
                client,
                url,
                token,
                batch,
                max_attempts=_BATCH_MAX_ATTEMPTS,
                max_retry_delay=_BATCH_MAX_RETRY_DELAY_SECONDS,
            )

    if len(batches) == 1:
        return run_batch(batches[0])

    with ThreadPoolExecutor(max_workers=min(concurrency, len(batches))) as executor:
        results: list[list[float]] = []
        for part in executor.map(run_batch, batches):
            results.extend(part)
        return results


def embed_query(query: str) -> list[float]:
    """Embed a single retrieval query using the standard BGE query prefix."""
    _validate_text(query, 4096)
    account_id, token = _credentials()
    url = _endpoint(account_id)
    prefixed = BGE_QUERY_PREFIX + query.strip()
    with _new_client() as client:
        vectors = _post_batch(
            client,
            url,
            token,
            [prefixed],
            max_attempts=_MAX_ATTEMPTS,
            max_retry_delay=_MAX_RETRY_DELAY_SECONDS,
        )
    return vectors[0]
