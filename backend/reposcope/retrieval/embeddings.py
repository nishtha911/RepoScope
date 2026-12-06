"""Application embedding interface: hosted Cloudflare or Gemini; no local ML."""
import os

from reposcope.retrieval import cloudflare_embeddings, gemini_embeddings
from reposcope.retrieval.gemini_embeddings import (
    EMBEDDING_DIMENSION,
    EmbeddingAuthenticationError,
    EmbeddingConfigurationError,
    EmbeddingQuotaError,
    EmbeddingResponseError,
    EmbeddingTransportError,
    GeminiEmbeddingError,
)

# Default constant retained for backward-compatible static imports; callers that
# depend on the active provider should use get_index_version() / get_model_name().
MODEL_NAME = gemini_embeddings.MODEL_NAME
INDEX_VERSION = gemini_embeddings.INDEX_VERSION


def active_provider(environ=None) -> str:
    """Resolve the active hosted embedding provider from environment variables."""
    env = os.environ if environ is None else environ
    explicit = (env.get("REPOSCOPE_EMBEDDING_PROVIDER") or "auto").strip().lower()
    if explicit in {"cloudflare", "gemini"}:
        return explicit
    if explicit != "auto":
        raise EmbeddingConfigurationError(
            "REPOSCOPE_EMBEDDING_PROVIDER must be 'auto', 'cloudflare', or 'gemini'"
        )
    if (env.get("CLOUDFLARE_ACCOUNT_ID") or "").strip() and (
        env.get("CLOUDFLARE_API_TOKEN") or ""
    ).strip():
        return "cloudflare"
    return "gemini"


def _provider_module(environ=None):
    return (
        cloudflare_embeddings
        if active_provider(environ) == "cloudflare"
        else gemini_embeddings
    )


def get_index_version(environ=None) -> str:
    return _provider_module(environ).INDEX_VERSION


def get_model_name(environ=None) -> str:
    return _provider_module(environ).MODEL_NAME


def embed_texts(texts: list[str], batch_size: int | None = None) -> list[list[float]]:
    module = _provider_module()
    if batch_size is None:
        return module.embed_texts(texts)
    return module.embed_texts(texts, batch_size=batch_size)


def embed_query(query: str) -> list[float]:
    return _provider_module().embed_query(query)


def get_model():
    raise RuntimeError(
        "Hosted embeddings have no local model; use embed_texts or embed_query"
    )
