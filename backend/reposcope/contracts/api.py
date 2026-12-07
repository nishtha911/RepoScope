from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from reposcope.contracts.evidence import Evidence
from reposcope.contracts.finding import Finding
from reposcope.contracts.repository import Repository
from reposcope.contracts.symbol import Symbol
from reposcope.contracts.urls import GitHubPullRequestURL, GitHubRepositoryURL
from reposcope.contracts.vocabulary import Direction, EdgeKind, FeedbackAction, SearchMode

PositiveID = Annotated[int, Field(gt=0)]
Confidence = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class RegisterRepoRequest(APIModel):
    url: GitHubRepositoryURL
    reindex: bool = False


class SearchRequest(APIModel):
    q: str = Field(min_length=1, max_length=2000)
    mode: SearchMode = "hybrid"


class AskRequest(APIModel):
    question: str = Field(min_length=1, max_length=4096)


class PRImpactRequest(APIModel):
    pr_url: GitHubPullRequestURL | None = None
    patch: str | None = Field(default=None, max_length=1_000_000)

    @model_validator(mode="after")
    def validate_inputs(self) -> Self:
        if not self.pr_url and not self.patch:
            raise ValueError("Either pr_url or patch must be provided")
        return self


class FeedbackRequest(APIModel):
    action: FeedbackAction


class RegisterRepoResponse(APIModel):
    repo_id: PositiveID
    status: Literal["pending"]
    message: str = Field(min_length=1)


class RepositoryListItem(APIModel):
    id: PositiveID
    url: str = Field(min_length=1)
    name: str = Field(min_length=1)
    status: str = Field(min_length=1)
    head_sha: str | None = None
    snapshot_id: PositiveID | None = None
    file_count: int = Field(default=0, ge=0)
    symbol_count: int = Field(default=0, ge=0)
    indexed_at: datetime | None = None
    ingestion_job_id: PositiveID | None = None
    ingestion_status: Literal["queued", "running", "succeeded", "failed"] | None = None
    ingestion_progress_percent: int = Field(default=0, ge=0, le=100)
    ingestion_stage: str | None = None
    ingestion_error: str | None = None
    total_chunks: int = Field(default=0, ge=0)
    embedded_chunks: int = Field(default=0, ge=0)
    embedding_status: Literal["queued", "running", "succeeded", "failed"] | None = None
    embedding_progress_percent: int = Field(default=0, ge=0, le=100)
    embedding_error: str | None = None


class RepositoryResponse(Repository):
    id: PositiveID
    snapshot_id: PositiveID | None
    file_count: int | None = Field(ge=0)
    symbol_count: int | None = Field(ge=0)
    ingestion_job_id: PositiveID | None = None
    ingestion_status: Literal["queued", "running", "succeeded", "failed"] | None = None
    ingestion_progress_percent: int = Field(default=0, ge=0, le=100)
    ingestion_stage: str | None = None
    ingestion_error: str | None = None
    total_chunks: int = Field(default=0, ge=0)
    embedded_chunks: int = Field(default=0, ge=0)
    embedding_status: Literal["queued", "running", "succeeded", "failed"] | None = None
    embedding_progress_percent: int = Field(default=0, ge=0, le=100)
    embedding_error: str | None = None

    @model_validator(mode="after")
    def validate_snapshot_context(self) -> Self:
        if self.snapshot_id is None:
            if self.head_sha is not None or self.file_count is not None or self.symbol_count is not None:
                raise ValueError("SHA and counts require an explicit snapshot_id")
        elif self.head_sha is None:
            raise ValueError("An explicit snapshot requires head_sha")
        return self


class SymbolListItem(Symbol):
    id: PositiveID
    qualname: str = Field(min_length=1)
    file_path: str = Field(min_length=1)


class SymbolDetailResponse(SymbolListItem):
    signature: str | None = None
    docstring: str | None = None
    cyclomatic_complexity: int | None = Field(default=None, ge=1)
    source_code: str | None = None


class SymbolListResponse(APIModel):
    symbols: list[SymbolListItem]


class SearchHit(APIModel):
    symbol_id: PositiveID
    name: str = Field(min_length=1)
    score: float = Field(allow_inf_nan=False)
    file_path: str = Field(min_length=1)
    snippet: str


class SearchResponse(APIModel):
    query: str = Field(min_length=1)
    hits: list[SearchHit]


class AskTimings(APIModel):
    """Per-stage latency breakdown for a single /ask call (all values in milliseconds)."""

    retrieval_ms: int = Field(ge=0, description="Hybrid RRF retrieval + vector search duration")
    expansion_ms: int = Field(ge=0, description="Graph neighbourhood expansion duration")
    synthesis_ms: int = Field(ge=0, description="LLM synthesis (Gemini / Groq) duration")

    @property
    def total_ms(self) -> int:
        return self.retrieval_ms + self.expansion_ms + self.synthesis_ms


class AskResponse(APIModel):
    answer: str = Field(min_length=1)
    evidence: list[Evidence]
    gaps: list[str]
    timings: AskTimings | None = None

    @model_validator(mode="after")
    def validate_evidence_ids(self) -> Self:
        ids = [item.evidence_id for item in self.evidence]
        if len(ids) != len(set(ids)):
            raise ValueError("evidence_id values must be unique within an answer")
        return self


class RecommendationItem(Finding):
    id: PositiveID
    rationale: str | None = None
    rationale_source: Literal["llm_constrained", "deterministic"] | None = None
    rationale_degraded_reason: str | None = None
    feature_citations: list[dict[str, Any]] = Field(default_factory=list)
    computed_features: dict[str, Any] = Field(default_factory=dict)
    detector_evidence: dict[str, Any] = Field(default_factory=dict)


class RecommendationsResponse(APIModel):
    recommendations: list[RecommendationItem]
    repo_id: PositiveID | None = None
    snapshot_id: PositiveID | None = None
    commit_sha: str | None = None
    run_id: PositiveID | None = None
    gaps: list[dict[str, Any]] = Field(default_factory=list)


class Neighbor(APIModel):
    symbol_id: PositiveID
    name: str = Field(min_length=1)
    relationship_type: EdgeKind
    confidence: Confidence | None = None
    direction: Direction


GraphLevel = Literal["file", "function"]


class GraphEdgeSample(APIModel):
    source_name: str = Field(min_length=1)
    target_name: str = Field(min_length=1)
    kind: EdgeKind


class GraphNode(APIModel):
    id: str = Field(min_length=1)
    level: GraphLevel
    label: str = Field(min_length=1)
    subtitle: str | None = None
    file_id: PositiveID | None = None
    file_path: str | None = None
    symbol_id: PositiveID | None = None
    kind: str = Field(min_length=1)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    symbol_count: int = Field(default=0, ge=0)
    in_degree: int = Field(default=0, ge=0)
    out_degree: int = Field(default=0, ge=0)
    is_hotspot: bool = False


class GraphEdge(APIModel):
    id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    kinds: list[EdgeKind]
    weight: int = Field(default=1, ge=1)
    confidence: Confidence | None = None
    samples: list[GraphEdgeSample] = Field(default_factory=list)


class RepositoryGraphResponse(APIModel):
    repo_id: PositiveID
    level: GraphLevel
    file_id: PositiveID | None = None
    symbol_id: PositiveID | None = None
    total_files: int = Field(default=0, ge=0)
    total_symbols: int = Field(default=0, ge=0)
    total_edges: int = Field(default=0, ge=0)
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class NeighborsResponse(APIModel):
    neighbors: list[Neighbor]


class FeedbackResponse(APIModel):
    status: Literal["ok"]
    id: PositiveID
    action: FeedbackAction


class HealthResponse(APIModel):
    status: Literal["ok"]
    v: str = Field(min_length=1)


class ErrorDetail(APIModel):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)
    status: int = Field(ge=400, le=599)


class ErrorResponse(APIModel):
    error: ErrorDetail
