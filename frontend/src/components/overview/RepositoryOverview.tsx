import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, LoaderCircle, RefreshCw, Search, Sparkles, Square } from 'lucide-react';
import type { Repository } from '../../api/repositories';
import { getRecommendations } from '../../api/recommendations';
import type { GraphLevel } from '../../api/graph';
import ArchitectureMap from './ArchitectureMap';
import './RepositoryOverview.css';

const INGESTION_STEPS = [
  { key: 'cloning', label: 'Clone' },
  { key: 'scanning', label: 'Scan' },
  { key: 'parsing', label: 'Parse' },
  { key: 'resolving', label: 'Resolve' },
  { key: 'publishing', label: 'Publish' },
] as const;

interface Props {
  repository: Repository;
  onAnalyzePR: () => void;
  onOpenGraph: (symbolId?: number, options?: { level?: GraphLevel; fileId?: number | null }) => void;
  onOpenRecommendations: () => void;
  onOpenSearch: () => void;
  onOpenAsk?: () => void;
  onReindex?: () => void;
  onStopIndexing?: () => void;
  onResumeEmbeddings?: () => void;
  isReindexing?: boolean;
  isStopping?: boolean;
  isResumingEmbeddings?: boolean;
  reindexNotice?: string | null;
  reindexError?: string | null;
}

function formatNumber(value: number | null) {
  return value === null ? '—' : new Intl.NumberFormat().format(value);
}

export default function RepositoryOverview({
  repository,
  onAnalyzePR,
  onOpenGraph,
  onOpenRecommendations,
  onOpenSearch,
  onOpenAsk,
  onReindex,
  onStopIndexing,
  onResumeEmbeddings,
  isReindexing = false,
  isStopping = false,
  isResumingEmbeddings = false,
  reindexNotice,
  reindexError,
}: Props) {
  const ingestionStatus = repository.ingestion_status ?? repository.status;
  const isIngesting = ingestionStatus === 'queued' || ingestionStatus === 'running';
  const isEmbeddingRunning =
    repository.embedding_status === 'queued' || repository.embedding_status === 'running';
  const hasMissingEmbeddings =
    repository.status === 'ready' &&
    repository.total_chunks > 0 &&
    repository.embedded_chunks < repository.total_chunks;
  const progressPercent = Math.max(0, Math.min(100, repository.ingestion_progress_percent ?? 0));
  const embedPercent = Math.max(0, Math.min(100, repository.embedding_progress_percent ?? 0));
  const currentStage = (repository.ingestion_stage ?? ingestionStatus ?? 'queued').toLowerCase();
  const activeStepIdx = INGESTION_STEPS.findIndex((s) => s.key === currentStage);
  const recommendationsQuery = useQuery({
    queryKey: ['recommendations', repository.id, 'overview'],
    queryFn: ({ signal }) => getRecommendations(repository.id, 3, signal),
    enabled: repository.status === 'ready',
    retry: false,
  });
  const recommendations = recommendationsQuery.data?.recommendations ?? [];

  return (
    <div className="reposcope-overview-screen">
      <header className="reposcope-page-header">
        <div>
          <span className="reposcope-eyebrow">REPOSITORY OVERVIEW</span>
          <h1 className="reposcope-page-title">{repository.name}</h1>
          <p className="reposcope-page-subtitle">
            Live architecture intelligence for the indexed {repository.default_branch} branch.
          </p>
        </div>
        <div className="reposcope-page-actions">
          {isIngesting && onStopIndexing ? (
            <button
              type="button"
              className="bauhaus-btn reposcope-stop-btn"
              onClick={onStopIndexing}
              disabled={isStopping}
            >
              <Square size={13} fill="currentColor" />
              {isStopping ? 'STOPPING…' : 'STOP INDEXING'}
            </button>
          ) : onReindex ? (
            <button
              type="button"
              className="bauhaus-btn"
              onClick={onReindex}
              disabled={isReindexing}
            >
              <RefreshCw size={15} className={isReindexing ? 'reposcope-spin' : ''} />
              {isReindexing
                ? 'QUEUING…'
                : repository.ingestion_status === 'failed'
                  ? 'RETRY INDEX'
                  : 'RE-INDEX'}
            </button>
          ) : null}
          <button type="button" className="bauhaus-btn" onClick={onOpenSearch}>
            <Search size={15} /> SEARCH CODE
          </button>
          <button type="button" className="bauhaus-btn-invert" onClick={onAnalyzePR}>
            ANALYZE PATCH <ArrowUpRight size={15} />
          </button>
        </div>
      </header>

      {isIngesting && (
        <section className="reposcope-progress-card" aria-label="Indexing progress" aria-live="polite">
          <div className="reposcope-progress-card__top">
            <div className="reposcope-progress-card__title-wrap">
              <LoaderCircle size={15} className="reposcope-spin" />
              <strong>
                {currentStage === 'queued'
                  ? 'Queued for indexing worker'
                  : `Indexing · ${currentStage.toUpperCase()}`}
              </strong>
              <span className="reposcope-progress-card__pct">{progressPercent}%</span>
            </div>
            {onStopIndexing && (
              <button
                type="button"
                className="bauhaus-btn reposcope-stop-btn"
                onClick={onStopIndexing}
                disabled={isStopping}
              >
                <Square size={12} fill="currentColor" />
                {isStopping ? 'STOPPING…' : 'STOP INDEXING'}
              </button>
            )}
          </div>

          <div
            className="reposcope-progress-bar"
            role="progressbar"
            aria-valuenow={progressPercent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={`Indexing progress ${progressPercent}%`}
          >
            <div
              className="reposcope-progress-bar__fill"
              style={{ width: `${Math.max(progressPercent, ingestionStatus === 'running' ? 4 : 0)}%` }}
            />
          </div>

          <div className="reposcope-progress-steps">
            {INGESTION_STEPS.map((step, index) => {
              const isDone = activeStepIdx > index;
              const isCurrent = activeStepIdx === index;
              return (
                <span
                  key={step.key}
                  className={`reposcope-progress-step ${
                    isCurrent
                      ? 'reposcope-progress-step--active'
                      : isDone
                        ? 'reposcope-progress-step--done'
                        : ''
                  }`}
                >
                  {step.label}
                </span>
              );
            })}
          </div>
        </section>
      )}

      {repository.status === 'ready' && isEmbeddingRunning && (
        <section className="reposcope-progress-card" aria-label="Background embedding progress" aria-live="polite">
          <div className="reposcope-progress-card__top">
            <div className="reposcope-progress-card__title-wrap">
              <LoaderCircle size={15} className="reposcope-spin" />
              <strong>
                Graph &amp; lexical search ready · Vector embeddings running in background (
                {formatNumber(repository.embedded_chunks)} / {formatNumber(repository.total_chunks)})
              </strong>
              <span className="reposcope-progress-card__pct">{embedPercent}%</span>
            </div>
            {onStopIndexing && (
              <button
                type="button"
                className="bauhaus-btn reposcope-stop-btn"
                onClick={onStopIndexing}
                disabled={isStopping}
              >
                <Square size={12} fill="currentColor" />
                {isStopping ? 'STOPPING…' : 'STOP EMBEDDINGS'}
              </button>
            )}
          </div>
          <div
            className="reposcope-progress-bar"
            role="progressbar"
            aria-valuenow={embedPercent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={`Vector embedding progress ${embedPercent}%`}
          >
            <div
              className="reposcope-progress-bar__fill"
              style={{ width: `${Math.max(embedPercent, repository.embedding_status === 'running' ? 3 : 0)}%` }}
            />
          </div>
        </section>
      )}

      {hasMissingEmbeddings && !isEmbeddingRunning && !isIngesting && (
        <div className="reposcope-status-banner reposcope-status-banner--failed" role="alert">
          <span>
            {repository.embedding_status === 'failed'
              ? `Vector embeddings failed${repository.embedding_error ? ` (${repository.embedding_error})` : ''}`
              : 'Vector embeddings are incomplete'}{' '}
            ({formatNumber(repository.embedded_chunks)} / {formatNumber(repository.total_chunks)} embedded) —
            Dependency graph, symbol table, lexical search, and PR impact work normally.
          </span>
          {onResumeEmbeddings && (
            <button
              type="button"
              className="bauhaus-btn"
              onClick={onResumeEmbeddings}
              disabled={isResumingEmbeddings}
            >
              <RefreshCw size={14} className={isResumingEmbeddings ? 'reposcope-spin' : ''} />
              {isResumingEmbeddings ? 'QUEUING…' : 'RESUME EMBEDDINGS'}
            </button>
          )}
        </div>
      )}

      {repository.ingestion_status === 'failed' && !isIngesting && (
        <div className="reposcope-status-banner reposcope-status-banner--failed" role="alert">
          <span>
            Last indexing run failed{repository.ingestion_error ? `: ${repository.ingestion_error}` : '.'}
          </span>
          {onReindex && (
            <button type="button" className="bauhaus-btn" onClick={onReindex} disabled={isReindexing}>
              <RefreshCw size={14} /> RETRY INDEXING
            </button>
          )}
        </div>
      )}

      {reindexNotice && !isIngesting && (
        <div className="reposcope-status-banner reposcope-status-banner--running" role="status">
          <span>{reindexNotice}</span>
        </div>
      )}

      {reindexError && (
        <div className="reposcope-form-error" role="alert">
          {reindexError}
        </div>
      )}

      <section className="reposcope-telemetry-section" aria-labelledby="repo-telemetry">
        <div className="reposcope-telemetry-header">
          <span id="repo-telemetry" className="reposcope-telemetry-title">LIVE REPOSITORY TELEMETRY</span>
          <span className="reposcope-telemetry-meta">
            {repository.status.toUpperCase()} · {repository.head_sha?.slice(0, 7) ?? 'awaiting index'}
          </span>
        </div>
        <div className="reposcope-telemetry-grid">
          <div className="reposcope-telemetry-card reposcope-telemetry-card--beige">
            <span className="reposcope-telemetry-card__label">Indexed symbols</span>
            <strong className="reposcope-telemetry-card__value">{formatNumber(repository.symbol_count)}</strong>
            <span className="reposcope-telemetry-card__sub">From the current snapshot</span>
          </div>
          <div className="reposcope-telemetry-card reposcope-telemetry-card--blue">
            <span className="reposcope-telemetry-card__label">Source files</span>
            <strong className="reposcope-telemetry-card__value">{formatNumber(repository.file_count)}</strong>
            <span className="reposcope-telemetry-card__sub">Indexed repository files</span>
          </div>
          <div className="reposcope-telemetry-card reposcope-telemetry-card--pink">
            <span className="reposcope-telemetry-card__label">Snapshot</span>
            <strong className="reposcope-telemetry-card__value">{repository.snapshot_id ?? '—'}</strong>
            <span className="reposcope-telemetry-card__sub">Published graph snapshot</span>
          </div>
          <div className="reposcope-telemetry-card reposcope-telemetry-card--green">
            <span className="reposcope-telemetry-card__label">Pipeline health</span>
            <strong className="reposcope-telemetry-card__value reposcope-telemetry-card__value--text">
              {repository.status === 'ready' ? 'Ready' : repository.status}
            </strong>
            <span className="reposcope-telemetry-card__sub">API and worker status</span>
          </div>
        </div>
      </section>

      <section className="reposcope-overview-middle-row" aria-label="Live repository tools">
        <ArchitectureMap
          repoId={repository.id}
          onOpenFullGraph={(opts) =>
            onOpenGraph(opts?.symbolId ?? undefined, {
              level: opts?.level,
              fileId: opts?.fileId ?? null,
            })
          }
          onInspectSymbol={(symId) => onOpenGraph(symId)}
        />
        <div className="reposcope-assistant-panel reposcope-live-panel">
          <div>
            <span className="reposcope-eyebrow">ASK REPOSCOPE</span>
            <h2 className="reposcope-assistant-panel__title">Architecture, explained.</h2>
            <p className="reposcope-assistant-panel__answer">
              Ask grounded questions against the indexed snapshot and jump straight from citations
              into the dependency graph.
            </p>
          </div>
          <button
            type="button"
            className="bauhaus-btn"
            onClick={() => (onOpenAsk ? onOpenAsk() : onOpenGraph())}
          >
            ASK ABOUT THIS CODEBASE <ArrowUpRight size={14} />
          </button>
        </div>
      </section>

      <section className="reposcope-recommendations-section" aria-labelledby="overview-recommendations">
        <div className="reposcope-section-header">
          <div>
            <span className="reposcope-eyebrow">HEURISTIC FINDINGS</span>
            <h2 id="overview-recommendations" className="reposcope-section-title">Recommended next moves</h2>
            <p className="reposcope-section-subtitle">Generated from the current published snapshot.</p>
          </div>
          <button type="button" className="reposcope-inline-link-btn" onClick={onOpenRecommendations}>
            VIEW ALL <ArrowUpRight size={13} />
          </button>
        </div>
        {recommendationsQuery.isPending && <div className="reposcope-live-panel__empty">Loading live recommendations…</div>}
        {recommendationsQuery.isError && (
          <div className="reposcope-form-error" role="alert">
            Recommendations are unavailable until the repository index is ready.
          </div>
        )}
        {!recommendationsQuery.isPending && !recommendationsQuery.isError && recommendations.length === 0 && (
          <div className="reposcope-live-panel__empty">
            <Sparkles size={18} />
            <p>No recommendations were published for this snapshot.</p>
          </div>
        )}
        <div className="reposcope-recommendations-grid">
          {recommendations.map((item, index) => (
            <article key={item.id} className="reposcope-recommendation-card">
              <div>
                <div className="reposcope-recommendation-card__top">
                  <span className="reposcope-recommendation-card__num">{String(index + 1).padStart(2, '0')}</span>
                  <span className="reposcope-recommendation-card__tag">{item.category}</span>
                </div>
                <h3 className="reposcope-recommendation-card__title">{item.title}</h3>
                <p className="reposcope-recommendation-card__desc">{item.description}</p>
              </div>
              {item.symbol_id && (
                <button type="button" className="reposcope-recommendation-card__action" onClick={() => onOpenGraph(item.symbol_id!)}>
                  INSPECT SYMBOL <ArrowUpRight size={13} />
                </button>
              )}
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
