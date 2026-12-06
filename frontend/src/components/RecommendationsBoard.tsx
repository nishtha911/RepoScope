import { useCallback, useEffect, useState } from 'react';
import { Check, ChevronDown, ChevronUp, LoaderCircle, RefreshCw, X } from 'lucide-react';
import { getRecommendations } from '../api/recommendations';
import { submitRecommendationFeedback } from '../api/prImpact';
import { sampleRecommendations, sampleRecommendationsResponse } from '../fixtures/recommendations';
import type { RecommendationItem } from '../types/recommendations';
import {
  formatScore,
  getCategoryMeta,
  getImpactBadgeClass,
  getImpactLevel,
} from '../utils/recommendations';
import './RecommendationsBoard.css';

interface Props {
  repoId: number;
  repoName: string;
  apiBase?: string;
  offlinePreview?: boolean;
  onInspectSymbol?: (symbolId: number) => void;
}

const FILTERS = [
  { key: 'ALL', label: 'ALL FINDINGS' },
  { key: 'UNTESTED_HOTSPOT', label: 'UNTESTED HOTSPOTS' },
  { key: 'COMPLEXITY_HOTSPOT', label: 'COMPLEXITY HOTSPOTS' },
  { key: 'API_DOC_GAP', label: 'API DOC GAPS' },
] as const;

type FilterKey = (typeof FILTERS)[number]['key'];

export default function RecommendationsBoard({
  repoId,
  repoName,
  apiBase,
  offlinePreview = false,
  onInspectSymbol,
}: Props) {
  const [filter, setFilter] = useState<FilterKey>('ALL');
  const [items, setItems] = useState<RecommendationItem[]>(() =>
    offlinePreview ? sampleRecommendations : [],
  );
  const [commitSha, setCommitSha] = useState<string | null>(() =>
    offlinePreview ? sampleRecommendationsResponse.commit_sha : null,
  );
  const [loading, setLoading] = useState(!offlinePreview);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [feedback, setFeedback] = useState<Record<number, string>>({});

  const loadRecommendations = useCallback(
    async (isRefresh = false, signal?: AbortSignal) => {
      if (offlinePreview) {
        if (isRefresh) {
          setRefreshing(true);
          setTimeout(() => {
            setItems(sampleRecommendations);
            setCommitSha(sampleRecommendationsResponse.commit_sha);
            setRefreshing(false);
          }, 180);
        }
        return;
      }

      if (isRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);

      try {
        let data;
        if (apiBase) {
          const base = apiBase.replace(/\/$/, '');
          const response = await fetch(`${base}/repos/${repoId}/recommendations?k=10`);
          if (!response.ok) {
            const payload = await response.json().catch(() => null);
            const msg =
              payload?.error?.message ??
              payload?.detail ??
              `Request failed (HTTP ${response.status}).`;
            throw new Error(msg);
          }
          data = await response.json();
        } else {
          data = await getRecommendations(repoId, 10, signal);
        }
        setItems(data.recommendations ?? []);
        setCommitSha(data.commit_sha ?? null);
      } catch (reason) {
        if (signal?.aborted) return;
        setError(reason instanceof Error ? reason.message : 'Unable to load recommendations.');
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [apiBase, offlinePreview, repoId],
  );

  useEffect(() => {
    if (offlinePreview) {
      setItems(sampleRecommendations);
      setCommitSha(sampleRecommendationsResponse.commit_sha);
      setLoading(false);
      setError(null);
      return;
    }
    const controller = new AbortController();
    void loadRecommendations(false, controller.signal);
    return () => controller.abort();
  }, [loadRecommendations, offlinePreview]);

  const visible = items.filter((item) => {
    if (filter === 'ALL') return true;
    return getCategoryMeta(item.category).key === filter;
  });

  const allExpanded = visible.length > 0 && visible.every((item) => expanded.has(item.id));

  function toggleAllRationales() {
    if (allExpanded) {
      setExpanded(new Set());
    } else {
      setExpanded(new Set(visible.map((item) => item.id)));
    }
  }

  async function sendFeedback(item: RecommendationItem, action: 'accepted' | 'dismissed') {
    if (offlinePreview) {
      setFeedback((previous) => ({ ...previous, [item.id]: action }));
      return;
    }
    try {
      await submitRecommendationFeedback(item.id, action);
      setFeedback((previous) => ({ ...previous, [item.id]: action }));
    } catch {
      setFeedback((previous) => ({ ...previous, [item.id]: 'failed' }));
    }
  }

  return (
    <section className="rec-board" aria-labelledby="recommendations-title">
      <header className="rec-board__header">
        <div className="rec-board__title-wrap">
          <span className="rec-board__kicker">LIVE RECOMMENDER // PUBLISHED SNAPSHOT</span>
          <h1 id="recommendations-title" className="rec-board__title">
            WHAT TO WORK ON NEXT
          </h1>
          <p className="rec-board__desc">
            Findings ranked by deterministic impact, likelihood, effort, and confidence with
            grounded feature citations.
          </p>
        </div>
        <div className="rec-board__meta-box">
          <span
            className={`rec-board__mode-badge ${
              offlinePreview ? 'rec-board__mode-badge--offline' : ''
            }`}
          >
            {offlinePreview ? 'OFFLINE FIXTURE MODE' : 'LIVE API'}
          </span>
          <span className="rec-board__repo-info">
            {repoName} · {commitSha ? commitSha.slice(0, 7) : 'current snapshot'}
          </span>
        </div>
      </header>

      <div className="rec-board__filter-bar">
        <div className="rec-board__filter-chips" role="tablist">
          {FILTERS.map((option) => {
            const count =
              option.key === 'ALL'
                ? items.length
                : items.filter((item) => getCategoryMeta(item.category).key === option.key).length;
            return (
              <button
                key={option.key}
                type="button"
                role="tab"
                aria-selected={filter === option.key}
                className={`rec-board__filter-chip ${
                  filter === option.key ? 'rec-board__filter-chip--active' : ''
                }`}
                onClick={() => setFilter(option.key)}
              >
                {option.label} ({count})
              </button>
            );
          })}
        </div>
        <div className="rec-board__filter-chips">
          <button
            type="button"
            className="bauhaus-btn"
            aria-label="Toggle all rationale dropdowns"
            onClick={toggleAllRationales}
            disabled={visible.length === 0}
          >
            {allExpanded ? 'COLLAPSE ALL RATIONALES' : 'EXPAND ALL RATIONALES'}
          </button>
          <button
            type="button"
            className="bauhaus-btn-invert"
            aria-label="Refresh recommendations"
            onClick={() => void loadRecommendations(true)}
            disabled={loading || refreshing}
          >
            <RefreshCw size={14} className={refreshing ? 'reposcope-spin' : ''} />{' '}
            {refreshing ? 'REFRESHING…' : '↻ REFRESH'}
          </button>
        </div>
      </div>

      <div className="rec-board__content">
        {loading && (
          <div className="rec-board__state-box">
            <LoaderCircle className="reposcope-spin" /> Loading recommendations…
          </div>
        )}

        {!loading && error && (
          <div className="rec-board__error-box" role="alert">
            <strong>FAILED TO LOAD RECOMMENDATIONS</strong>
            <p>{error}</p>
            <button
              type="button"
              className="bauhaus-btn"
              onClick={() => void loadRecommendations(false)}
            >
              RETRY FETCH
            </button>
          </div>
        )}

        {!loading && !error && visible.length === 0 && (
          <div className="rec-board__state-box">No findings match this filter.</div>
        )}

        <div className="rec-board__list">
          {visible.map((item, index) => {
            const isExpanded = expanded.has(item.id);
            const action = feedback[item.id];
            const catMeta = getCategoryMeta(item.category);
            const impactLevel = getImpactLevel(
              typeof item.computed_features?.impact === 'number'
                ? item.computed_features.impact
                : undefined,
              item.score,
            );
            const isLlm = item.rationale_source === 'llm_constrained';

            return (
              <article key={item.id} className="rec-card" data-testid="recommendation-card">
                <div className="rec-card__header">
                  <div className="rec-card__header-left">
                    <span className="rec-card__rank-badge" data-testid="rank-badge">
                      #{String(index + 1).padStart(2, '0')}
                    </span>
                    <span className={`rec-cat-tag ${catMeta.className}`} data-testid="category-tag">
                      <span aria-hidden="true">{catMeta.icon}</span>
                      <span>{catMeta.label}</span>
                    </span>
                    <span
                      className={`rec-impact-badge ${getImpactBadgeClass(impactLevel)}`}
                      data-testid="impact-badge"
                    >
                      {impactLevel} IMPACT
                    </span>
                  </div>
                  <div className="rec-card__header-right">
                    <div className="rec-card__score-wrap">
                      <span className="rec-card__score-label">PRIORITY SCORE</span>
                      <span className="rec-card__score-val" data-testid="priority-score">
                        {formatScore(item.score)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="rec-card__body">
                  <h2 className="rec-card__title">{item.title}</h2>
                  <p className="rec-card__desc">{item.description}</p>
                  {item.file_path && (
                    <div className="rec-card__location">
                      <span>{item.file_path}</span>
                      {item.start_line ? <span>L{item.start_line}</span> : null}
                    </div>
                  )}
                  <div className="rec-card__metrics-bar">
                    {typeof item.computed_features?.impact === 'number' && (
                      <span className="rec-card__metric-token">
                        <span className="rec-card__metric-name">IMPACT:</span>
                        <span className="rec-card__metric-val">
                          {item.computed_features.impact.toFixed(2)}
                        </span>
                      </span>
                    )}
                    {typeof item.computed_features?.likelihood === 'number' && (
                      <span className="rec-card__metric-token">
                        <span className="rec-card__metric-name">LIKELIHOOD:</span>
                        <span className="rec-card__metric-val">
                          {item.computed_features.likelihood.toFixed(2)}
                        </span>
                      </span>
                    )}
                    {typeof item.computed_features?.effort === 'number' && (
                      <span className="rec-card__metric-token">
                        <span className="rec-card__metric-name">EFFORT:</span>
                        <span className="rec-card__metric-val">
                          {item.computed_features.effort.toFixed(2)}
                        </span>
                      </span>
                    )}
                    {typeof item.confidence === 'number' && (
                      <span className="rec-card__metric-token">
                        <span className="rec-card__metric-name">CONFIDENCE:</span>
                        <span className="rec-card__metric-val">{item.confidence.toFixed(2)}</span>
                      </span>
                    )}
                  </div>
                </div>

                <div className="rec-card__rationale-wrap">
                  <button
                    type="button"
                    className="rec-card__dropdown-toggle"
                    data-testid={`rationale-toggle-${item.id}`}
                    aria-expanded={isExpanded}
                    onClick={() =>
                      setExpanded((previous) => {
                        const next = new Set(previous);
                        if (next.has(item.id)) next.delete(item.id);
                        else next.add(item.id);
                        return next;
                      })
                    }
                  >
                    <span>{isExpanded ? 'HIDE RATIONALE' : 'SHOW RATIONALE'}</span>
                    {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                  </button>

                  {isExpanded && (
                    <div
                      className="rec-card__dropdown-panel"
                      data-testid={`rationale-panel-${item.id}`}
                    >
                      <div className="rec-card__rationale-header">
                        <span
                          className={`rec-card__rationale-source ${
                            isLlm
                              ? 'rec-card__rationale-source--llm'
                              : 'rec-card__rationale-source--deterministic'
                          }`}
                        >
                          {item.rationale_source ?? 'deterministic'}
                        </span>
                        {item.rationale_degraded_reason && (
                          <span className="rec-board__count-pill">
                            Fallback: {item.rationale_degraded_reason}
                          </span>
                        )}
                      </div>
                      <p className="rec-card__rationale-text">
                        {item.rationale ?? 'No rationale was returned for this finding.'}
                      </p>
                      {item.feature_citations && item.feature_citations.length > 0 && (
                        <div className="rec-card__citations-strip">
                          <span className="rec-card__citations-label">CITATIONS:</span>
                          {item.feature_citations.map((citation, idx) => (
                            <span
                              key={`${citation.feature}-${idx}`}
                              className="rec-card__citation-pill"
                              data-testid="citation-pill"
                            >
                              {citation.feature}: {citation.value}
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="rec-card__panel-actions">
                        <button
                          type="button"
                          className="bauhaus-btn"
                          onClick={() => void sendFeedback(item, 'accepted')}
                          disabled={Boolean(action)}
                        >
                          <Check size={14} /> {action === 'accepted' ? 'ACCEPTED' : 'ACCEPT'}
                        </button>
                        <button
                          type="button"
                          className="bauhaus-btn"
                          onClick={() => void sendFeedback(item, 'dismissed')}
                          disabled={Boolean(action)}
                        >
                          <X size={14} /> {action === 'dismissed' ? 'DISMISSED' : 'DISMISS'}
                        </button>
                        {item.symbol_id && onInspectSymbol && (
                          <button
                            type="button"
                            className="bauhaus-btn-invert rec-card__inspect-btn"
                            onClick={() => onInspectSymbol(item.symbol_id!)}
                          >
                            INSPECT SYMBOL IN GRAPH →
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}
