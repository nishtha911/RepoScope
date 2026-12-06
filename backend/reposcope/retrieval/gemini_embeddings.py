"""Hosted Gemini embeddings; no model downloads, database access, or local ML.

This module is not active until callers explicitly import it. Credentials are
read at request time, never placed in URLs, and never included in our errors.
"""
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

MODEL_NAME = "gemini-embedding-001"
EMBEDDING_DIMENSION = 384
INDEX_VERSION = "python-symbols-gemini-embedding-001-d384-codequery-v1"
_ENDPOINT = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:embedContent"
_BATCH_ENDPOINT = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:batchEmbedContents"
_MAX_ATTEMPTS = 2
_MAX_RETRY_DELAY_SECONDS = 10.0
_BATCH_MAX_ATTEMPTS = 6
_BATCH_MAX_RETRY_DELAY_SECONDS = 65.0
_RETRYABLE = {429, 500, 502, 503, 504}


class GeminiEmbeddingError(RuntimeError):
    """Sanitized embedding failure; never log provider response bodies."""


class EmbeddingConfigurationError(GeminiEmbeddingError):
    pass


class EmbeddingAuthenticationError(GeminiEmbeddingError):
    pass


class EmbeddingQuotaError(GeminiEmbeddingError):
    pass


class EmbeddingTransportError(GeminiEmbeddingError):
    pass


class EmbeddingResponseError(GeminiEmbeddingError):
    pass


def _api_key():
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise EmbeddingConfigurationError("GEMINI_API_KEY is missing")
    return key


def _new_client():
    # These are per-phase network timeouts, not a total job deadline.
    return httpx.Client(timeout=httpx.Timeout(20.0, connect=5.0, pool=5.0),
                        follow_redirects=False)


def _normalize(values):
    if not isinstance(values, list) or len(values) != EMBEDDING_DIMENSION:
        raise EmbeddingResponseError("Unexpected embedding dimension")
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values):
        raise EmbeddingResponseError("Embedding values must be numbers")
    try:
        vector = [float(value) for value in values]
        norm = math.hypot(*vector)
    except (ValueError, TypeError, OverflowError):
        raise EmbeddingResponseError("Invalid embedding values") from None
    if not all(math.isfinite(value) for value in vector) or not math.isfinite(norm) or norm <= 0:
        raise EmbeddingResponseError("Embedding must be finite and nonzero")
    return [value / norm for value in vector]


def _validate_text(text, maximum):
    if not isinstance(text, str):
        raise TypeError("Embedding input must be a string")
    if not text.strip() or len(text) > maximum:
        raise ValueError("Embedding input is empty or exceeds the configured character limit")


def _request(client, key, text, task_type):
    payload = {"content": {"parts": [{"text": text}]},
               "taskType": task_type, "outputDimensionality": EMBEDDING_DIMENSION}
    for attempt in range(_MAX_ATTEMPTS):
        try:
            response = client.post(_ENDPOINT, headers={"x-goog-api-key": key}, json=payload)
        except httpx.TransportError:
            if attempt + 1 < _MAX_ATTEMPTS:
                time.sleep(1.0)
                continue
            raise EmbeddingTransportError("Gemini embedding transport failed after bounded attempts") from None
        status = response.status_code
        if status == 200:
            try:
                data = response.json()
                values = data.get("embedding", {}).get("values")
            except (ValueError, AttributeError, TypeError):
                raise EmbeddingResponseError("Malformed Gemini embedding response") from None
            return _normalize(values)
        if status in {401, 403}:
            raise EmbeddingAuthenticationError("Gemini embedding credentials or project access were rejected")
        if status in _RETRYABLE and attempt + 1 < _MAX_ATTEMPTS:
            try:
                delay = float(response.headers.get("Retry-After", "1"))
            except (TypeError, ValueError):
                delay = 1.0
            if math.isfinite(delay) and 0 <= delay <= _MAX_RETRY_DELAY_SECONDS:
                time.sleep(delay)
                continue
        if status == 429:
            raise EmbeddingQuotaError("Gemini embedding quota unavailable; retry later")
        # Never include response.text, input text, request headers, or API keys.
        raise GeminiEmbeddingError(f"Gemini embedding request failed with HTTP {status}")
    raise GeminiEmbeddingError("Gemini embedding attempts exhausted")


def _request_batch(client, key, batch_texts, task_type):
    payload = {
        "requests": [
            {
                "model": f"models/{MODEL_NAME}",
                "content": {"parts": [{"text": text}]},
                "taskType": task_type,
                "outputDimensionality": EMBEDDING_DIMENSION,
            }
            for text in batch_texts
        ]
    }
    for attempt in range(_BATCH_MAX_ATTEMPTS):
        try:
            response = client.post(_BATCH_ENDPOINT, headers={"x-goog-api-key": key}, json=payload)
        except httpx.TransportError:
            if attempt + 1 < _BATCH_MAX_ATTEMPTS:
                time.sleep(min(2.0 * (2 ** attempt), 30.0))
                continue
            raise EmbeddingTransportError("Gemini batch embedding transport failed after bounded attempts") from None
        status = response.status_code
        if status == 200:
            try:
                data = response.json()
                entries = data.get("embeddings")
                if not isinstance(entries, list) or len(entries) != len(batch_texts):
                    raise EmbeddingResponseError("Unexpected batch embedding count")
                return [_normalize(item.get("values")) for item in entries]
            except EmbeddingResponseError:
                raise
            except (ValueError, AttributeError, TypeError):
                raise EmbeddingResponseError("Malformed Gemini batch embedding response") from None
        if status in {401, 403}:
            raise EmbeddingAuthenticationError("Gemini embedding credentials or project access were rejected")
        if status in _RETRYABLE and attempt + 1 < _BATCH_MAX_ATTEMPTS:
            default_delay = min(5.0 * (2 ** attempt), 60.0) if status == 429 else min(2.0 * (2 ** attempt), 20.0)
            try:
                header_delay = float(response.headers.get("Retry-After", str(default_delay)))
                delay = max(default_delay, header_delay) if math.isfinite(header_delay) else default_delay
            except (TypeError, ValueError):
                delay = default_delay
            if math.isfinite(delay) and 0 <= delay <= _BATCH_MAX_RETRY_DELAY_SECONDS:
                time.sleep(delay)
                continue
        if status == 429:
            raise EmbeddingQuotaError("Gemini embedding quota unavailable; retry later")
        raise GeminiEmbeddingError(f"Gemini batch embedding request failed with HTTP {status}")
    raise GeminiEmbeddingError("Gemini batch embedding attempts exhausted")


def embed_texts(texts: list[str], batch_size: int = 100) -> list[list[float]]:
    """Embed documents concurrently with bounded provider pressure."""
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
    key = _api_key()
    try:
        concurrency = int(os.getenv("GEMINI_EMBEDDING_CONCURRENCY", "8"))
    except ValueError:
        raise EmbeddingConfigurationError("GEMINI_EMBEDDING_CONCURRENCY must be an integer") from None
    if not 1 <= concurrency <= 16:
        raise EmbeddingConfigurationError("GEMINI_EMBEDDING_CONCURRENCY must be between 1 and 16")

    if len(texts) > 8 and batch_size > 1:
        batches = [texts[start:start + batch_size] for start in range(0, len(texts), batch_size)]

        def embed_batch(batch: list[str]) -> list[list[float]]:
            with _new_client() as client:
                return _request_batch(client, key, batch, "RETRIEVAL_DOCUMENT")

        with ThreadPoolExecutor(max_workers=min(concurrency, len(batches))) as executor:
            results: list[list[float]] = []
            for part in executor.map(embed_batch, batches):
                results.extend(part)
            return results

    def embed_one(text: str) -> list[float]:
        # Clients are intentionally scoped to a worker thread. This avoids
        # sharing mutable httpx client state while still overlapping requests.
        with _new_client() as client:
            return _request(client, key, text, "RETRIEVAL_DOCUMENT")

    with ThreadPoolExecutor(max_workers=min(concurrency, len(texts))) as executor:
        return list(executor.map(embed_one, texts))


def embed_query(query: str) -> list[float]:
    """Native code-query task; do not add the old BGE query prefix."""
    _validate_text(query, 4096)
    key = _api_key()
    with _new_client() as client:
        return _request(client, key, query.strip(), "CODE_RETRIEVAL_QUERY")
