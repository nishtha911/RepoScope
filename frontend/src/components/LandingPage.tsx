import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, LoaderCircle, Plus, RefreshCw, Square } from 'lucide-react';
import {
  cancelRepositoryIndexing,
  listRepositories,
  registerRepository,
  reindexRepository,
  type RepositoryListItem,
} from '../api/repositories';

interface LandingPageProps {
  onSelectRepository: (repoId: number) => void;
}

function statusToneClass(repo: RepositoryListItem): string {
  if (repo.ingestion_status === 'queued' || repo.ingestion_status === 'running') {
    return 'reposcope-status-pill--running';
  }
  if (repo.status === 'ready') {
    return 'reposcope-status-pill--ready';
  }
  if (repo.status === 'failed' || repo.ingestion_status === 'failed') {
    return 'reposcope-status-pill--failed';
  }
  return 'reposcope-status-pill--pending';
}

function statusLabel(repo: RepositoryListItem): string {
  if (repo.ingestion_status === 'queued') return 'QUEUED';
  if (repo.ingestion_status === 'running') return 'INDEXING';
  if (repo.status === 'ready') return 'READY';
  if (repo.status === 'failed' || repo.ingestion_status === 'failed') return 'FAILED';
  return repo.status.toUpperCase();
}

export default function LandingPage({ onSelectRepository }: LandingPageProps) {
  const [url, setUrl] = useState('');
  const [forceReindex, setForceReindex] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [reindexingId, setReindexingId] = useState<number | null>(null);
  const [stoppingId, setStoppingId] = useState<number | null>(null);

  const reposQuery = useQuery({
    queryKey: ['repositories'],
    queryFn: ({ signal }) => listRepositories(signal),
    retry: false,
    refetchInterval: (query) => {
      const items = query.state.data ?? [];
      return items.some(
        (r) =>
          r.ingestion_status === 'queued' ||
          r.ingestion_status === 'running' ||
          r.embedding_status === 'queued' ||
          r.embedding_status === 'running',
      )
        ? 2500
        : false;
    },
  });

  const repositories = reposQuery.data ?? [];

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      const result = await registerRepository(url.trim(), { reindex: forceReindex });
      onSelectRepository(result.repo_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Repository registration failed.');
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleReindex(repoId: number) {
    setError(null);
    setReindexingId(repoId);
    try {
      await reindexRepository(repoId);
      onSelectRepository(repoId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not queue repository re-indexing.');
      setReindexingId(null);
    }
  }

  async function handleStop(repoId: number) {
    setError(null);
    setStoppingId(repoId);
    try {
      await cancelRepositoryIndexing(repoId);
      await reposQuery.refetch();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not stop repository indexing.');
    } finally {
      setStoppingId(null);
    }
  }

  return (
    <main className="reposcope-setup">
      <div className="reposcope-setup__shell">
        <header className="reposcope-setup__brand">
          <div className="reposcope-sidebar__brand-logo-wrap">
            <img
              src="/image.png"
              alt="RepoScope Logo"
              className="reposcope-sidebar__brand-logo"
            />
          </div>
          <div>
            <span className="reposcope-eyebrow">REPOSCOPE // WORKSPACE SETUP</span>
            <p className="reposcope-setup__brand-caption">
              Code graph, hybrid search, grounded Q&amp;A, recommendations, and PR impact.
            </p>
          </div>
        </header>

        <section className="reposcope-setup__card" aria-labelledby="connect-repo-heading">
          <span className="reposcope-eyebrow">CONNECT REPOSITORY</span>
          <h1 id="connect-repo-heading" className="reposcope-page-title">
            Connect a repository.
          </h1>
          <p className="reposcope-page-subtitle">
            Enter a public GitHub repository URL to index a new codebase, or open and refresh a
            previously indexed workspace below.
          </p>

          <form className="reposcope-setup__form" onSubmit={handleSubmit}>
            <label htmlFor="repository-url">GitHub repository URL</label>
            <div className="reposcope-setup__input-row">
              <input
                id="repository-url"
                className="bauhaus-input"
                type="url"
                required
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder="https://github.com/owner/repository"
              />
              <button className="bauhaus-btn-invert" type="submit" disabled={isSubmitting}>
                {isSubmitting ? <LoaderCircle className="reposcope-spin" size={16} /> : <Plus size={16} />}
                {isSubmitting ? 'CONNECTING…' : 'CONNECT REPOSITORY'}
              </button>
            </div>

            <label className="reposcope-setup__checkbox">
              <input
                type="checkbox"
                checked={forceReindex}
                onChange={(event) => setForceReindex(event.target.checked)}
              />
              <span>Re-index from latest commit if this repository was already indexed</span>
            </label>

            {error && (
              <p className="reposcope-form-error" role="alert">
                {error}
              </p>
            )}
          </form>
        </section>

        <section className="reposcope-setup__card reposcope-setup__list-card" aria-labelledby="indexed-repos-heading">
          <div className="reposcope-setup__list-header">
            <div>
              <span className="reposcope-eyebrow">RECENT WORKSPACES</span>
              <h2 id="indexed-repos-heading" className="reposcope-section-title">
                Previously indexed repositories
              </h2>
            </div>
            <button
              type="button"
              className="bauhaus-btn"
              onClick={() => void reposQuery.refetch()}
              disabled={reposQuery.isFetching}
            >
              <RefreshCw size={14} className={reposQuery.isFetching ? 'reposcope-spin' : ''} />
              REFRESH
            </button>
          </div>

          {reposQuery.isPending && (
            <div className="reposcope-setup__list-state">
              <LoaderCircle className="reposcope-spin" size={16} />
              <span>Loading repositories…</span>
            </div>
          )}

          {reposQuery.isError && (
            <p className="reposcope-form-error" role="alert">
              Could not load existing repositories. You can still connect a GitHub URL above.
            </p>
          )}

          {!reposQuery.isPending && !reposQuery.isError && repositories.length === 0 && (
            <div className="reposcope-setup__list-state">
              <span>No repositories have been indexed yet. Enter a GitHub URL above to begin.</span>
            </div>
          )}

          {!reposQuery.isPending && repositories.length > 0 && (
            <ul className="reposcope-repo-list">
              {repositories.map((repo) => {
                const isActivelyIngesting =
                  repo.ingestion_status === 'queued' ||
                  repo.ingestion_status === 'running';
                const isEmbeddingRunning =
                  !isActivelyIngesting &&
                  (repo.embedding_status === 'queued' || repo.embedding_status === 'running');
                const isBusy = reindexingId === repo.id || isActivelyIngesting;
                const progress = Math.max(0, Math.min(100, repo.ingestion_progress_percent ?? 0));
                const embedProgress = Math.max(0, Math.min(100, repo.embedding_progress_percent ?? 0));
                return (
                  <li key={repo.id} className="reposcope-repo-row">
                    <div className="reposcope-repo-row__info">
                      <div className="reposcope-repo-row__title-line">
                        <strong className="reposcope-repo-row__name">{repo.name}</strong>
                        <span className={`reposcope-status-pill ${statusToneClass(repo)}`}>
                          {statusLabel(repo)}
                        </span>
                      </div>
                      <p className="reposcope-repo-row__meta">
                        {repo.file_count} files · {repo.symbol_count} symbols ·{' '}
                        {repo.head_sha ? repo.head_sha.slice(0, 7) : 'awaiting index'}
                      </p>
                      {isActivelyIngesting && (
                        <div className="reposcope-repo-row__progress">
                          <div
                            className="reposcope-progress-bar"
                            role="progressbar"
                            aria-valuenow={progress}
                            aria-valuemin={0}
                            aria-valuemax={100}
                            aria-label={`${repo.name} indexing progress ${progress}%`}
                          >
                            <div
                              className="reposcope-progress-bar__fill"
                              style={{ width: `${Math.max(progress, repo.ingestion_status === 'running' ? 4 : 0)}%` }}
                            />
                          </div>
                          <span className="reposcope-repo-row__progress-label">
                            {repo.ingestion_stage ?? repo.ingestion_status} · {progress}%
                          </span>
                        </div>
                      )}
                      {isEmbeddingRunning && (
                        <div className="reposcope-repo-row__progress">
                          <div
                            className="reposcope-progress-bar"
                            role="progressbar"
                            aria-valuenow={embedProgress}
                            aria-valuemin={0}
                            aria-valuemax={100}
                            aria-label={`${repo.name} background embedding progress ${embedProgress}%`}
                          >
                            <div
                              className="reposcope-progress-bar__fill"
                              style={{ width: `${Math.max(embedProgress, repo.embedding_status === 'running' ? 4 : 0)}%` }}
                            />
                          </div>
                          <span className="reposcope-repo-row__progress-label">
                            embedding · {repo.embedded_chunks} / {repo.total_chunks} ({embedProgress}%)
                          </span>
                        </div>
                      )}
                      {repo.ingestion_status === 'failed' && repo.ingestion_error && (
                        <p className="reposcope-repo-row__error">
                          Last run failed: {repo.ingestion_error}
                        </p>
                      )}
                      {!isActivelyIngesting && repo.embedding_status === 'failed' && (
                        <p className="reposcope-repo-row__error">
                          Embeddings paused/failed ({repo.embedded_chunks}/{repo.total_chunks}):{' '}
                          {repo.embedding_error ?? 'quota reached'} — graph &amp; lexical search work normally.
                        </p>
                      )}
                    </div>

                    <div className="reposcope-repo-row__actions">
                      {isActivelyIngesting || isEmbeddingRunning ? (
                        <button
                          type="button"
                          className="bauhaus-btn reposcope-stop-btn"
                          disabled={stoppingId === repo.id}
                          onClick={() => void handleStop(repo.id)}
                        >
                          <Square size={12} fill="currentColor" />
                          {stoppingId === repo.id ? 'STOPPING…' : 'STOP'}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="bauhaus-btn"
                          disabled={isBusy}
                          onClick={() => void handleReindex(repo.id)}
                        >
                          <RefreshCw size={14} className={isBusy ? 'reposcope-spin' : ''} />
                          {reindexingId === repo.id
                            ? 'QUEUING…'
                            : repo.ingestion_status === 'failed'
                              ? 'RETRY INDEX'
                              : 'RE-INDEX'}
                        </button>
                      )}
                      <button
                        type="button"
                        className="bauhaus-btn-invert"
                        onClick={() => onSelectRepository(repo.id)}
                      >
                        OPEN <ArrowRight size={14} />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>
    </main>
  );
}
