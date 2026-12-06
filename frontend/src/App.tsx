import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, LoaderCircle, RefreshCw } from 'lucide-react';
import Sidebar, { type NavTab } from './components/layout/Sidebar';
import TopBar from './components/layout/TopBar';
import LandingPage from './components/LandingPage';
import RepositoryOverview from './components/overview/RepositoryOverview';
import PRImpactScreen from './components/pr-impact/PRImpactScreen';
import GlobalSearch from './components/GlobalSearch';
import DependencyGraphScreen from './components/DependencyGraphScreen';
import CodebaseChat from './components/CodebaseChat';
import RecommendationsBoard from './components/RecommendationsBoard';
import {
  cancelRepositoryIndexing,
  getRepository,
  reindexRepository,
  resumeRepositoryEmbeddings,
} from './api/repositories';
import type { GraphLevel } from './api/graph';
import { ApiError } from './api/client';
import './App.css';

const STORAGE_KEY = 'reposcope.selectedRepositoryId';

function readStoredRepositoryId(): number | null {
  const value = Number(window.localStorage.getItem(STORAGE_KEY));
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function RepositoryLoading({ message }: { message: string }) {
  return (
    <main className="reposcope-setup">
      <div className="reposcope-setup__card reposcope-setup__card--loading">
        <LoaderCircle className="reposcope-spin" size={24} />
        <p>{message}</p>
      </div>
    </main>
  );
}

export default function App() {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<NavTab>('OVERVIEW');
  const [searchQuery, setSearchQuery] = useState('');
  const [searchLatencyMs, setSearchLatencyMs] = useState<number | null>(null);
  const [inspectedSymbolId, setInspectedSymbolId] = useState<number | null>(null);
  const [graphLevel, setGraphLevel] = useState<GraphLevel>('file');
  const [graphFileId, setGraphFileId] = useState<number | null>(null);
  const [repositoryId, setRepositoryId] = useState<number | null>(() => readStoredRepositoryId());
  const [reindexNotice, setReindexNotice] = useState<string | null>(null);
  const [reindexError, setReindexError] = useState<string | null>(null);
  const previousJobStatusRef = useRef<string | null>(null);
  const previousEmbeddingStatusRef = useRef<string | null>(null);

  const repositoryQuery = useQuery({
    queryKey: ['repository', repositoryId],
    queryFn: ({ signal }) => getRepository(repositoryId!, signal),
    enabled: repositoryId !== null,
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      const jobStatus = query.state.data?.ingestion_status;
      const embeddingStatus = query.state.data?.embedding_status;
      return status === 'pending' ||
        status === 'indexing' ||
        status === 'queued' ||
        status === 'running' ||
        jobStatus === 'queued' ||
        jobStatus === 'running' ||
        embeddingStatus === 'queued' ||
        embeddingStatus === 'running'
        ? 2000
        : false;
    },
  });

  const repository = repositoryQuery.data;
  const apiError = repositoryQuery.error;

  const reindexMutation = useMutation({
    mutationFn: (id: number) => reindexRepository(id),
    onMutate: () => {
      setReindexError(null);
      setReindexNotice(null);
    },
    onSuccess: (result, id) => {
      setReindexNotice(result.message);
      void queryClient.invalidateQueries({ queryKey: ['repository', id] });
      void queryClient.invalidateQueries({ queryKey: ['repositories'] });
    },
    onError: (err) => {
      setReindexError(err instanceof Error ? err.message : 'Could not queue repository re-indexing.');
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (id: number) => cancelRepositoryIndexing(id),
    onMutate: () => {
      setReindexError(null);
    },
    onSuccess: (result, id) => {
      setReindexNotice(result.message);
      void queryClient.invalidateQueries({ queryKey: ['repository', id] });
      void queryClient.invalidateQueries({ queryKey: ['repositories'] });
    },
    onError: (err) => {
      setReindexError(err instanceof Error ? err.message : 'Could not stop indexing.');
    },
  });

  const resumeEmbeddingsMutation = useMutation({
    mutationFn: (id: number) => resumeRepositoryEmbeddings(id),
    onMutate: () => {
      setReindexError(null);
      setReindexNotice(null);
    },
    onSuccess: (result, id) => {
      setReindexNotice(result.message);
      void queryClient.invalidateQueries({ queryKey: ['repository', id] });
      void queryClient.invalidateQueries({ queryKey: ['repositories'] });
    },
    onError: (err) => {
      setReindexError(err instanceof Error ? err.message : 'Could not resume background embeddings.');
    },
  });

  useEffect(() => {
    const currentJobStatus = repository?.ingestion_status ?? null;
    const prev = previousJobStatusRef.current;
    if ((prev === 'queued' || prev === 'running') && currentJobStatus === 'succeeded' && repository) {
      setReindexNotice(null);
      void queryClient.invalidateQueries({ queryKey: ['repositories'] });
      void queryClient.invalidateQueries({ queryKey: ['recommendations', repository.id] });
    }
    previousJobStatusRef.current = currentJobStatus;

    const currentEmbeddingStatus = repository?.embedding_status ?? null;
    const prevEmbedding = previousEmbeddingStatusRef.current;
    if (
      (prevEmbedding === 'queued' || prevEmbedding === 'running') &&
      currentEmbeddingStatus === 'succeeded' &&
      repository
    ) {
      setReindexNotice(null);
      void queryClient.invalidateQueries({ queryKey: ['repositories'] });
    }
    previousEmbeddingStatusRef.current = currentEmbeddingStatus;
  }, [queryClient, repository]);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        document.getElementById('header-global-search')?.focus();
      } else if (
        event.key === '/' &&
        document.activeElement?.tagName !== 'INPUT' &&
        document.activeElement?.tagName !== 'TEXTAREA'
      ) {
        event.preventDefault();
        document.getElementById('header-global-search')?.focus();
      } else if (
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey &&
        document.activeElement?.tagName !== 'INPUT' &&
        document.activeElement?.tagName !== 'TEXTAREA'
      ) {
        const tabs: Record<string, NavTab> = {
          '1': 'OVERVIEW',
          '2': 'SEARCH',
          '3': 'GRAPH',
          '4': 'PR_IMPACT',
          '5': 'RAG',
          '6': 'RECOMMENDATIONS',
        };
        if (tabs[event.key]) setActiveTab(tabs[event.key]);
      }
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const repoName = useMemo(() => repository?.name ?? 'Repository', [repository]);

  const selectRepository = (id: number) => {
    window.localStorage.setItem(STORAGE_KEY, String(id));
    setActiveTab('OVERVIEW');
    setSearchQuery('');
    setSearchLatencyMs(null);
    setInspectedSymbolId(null);
    setGraphLevel('file');
    setGraphFileId(null);
    setReindexNotice(null);
    setReindexError(null);
    previousJobStatusRef.current = null;
    setRepositoryId(id);
  };

  const changeRepository = () => {
    window.localStorage.removeItem(STORAGE_KEY);
    setReindexNotice(null);
    setReindexError(null);
    previousJobStatusRef.current = null;
    setRepositoryId(null);
  };

  if (repositoryId === null) {
    return <LandingPage onSelectRepository={selectRepository} />;
  }

  if (repositoryQuery.isPending) {
    return <RepositoryLoading message="Loading repository workspace…" />;
  }

  if (repositoryQuery.isError || !repository) {
    return (
      <main className="reposcope-setup">
        <div className="reposcope-setup__card">
          <span className="reposcope-eyebrow">WORKSPACE UNAVAILABLE</span>
          <h1 className="reposcope-page-title">Could not load this repository.</h1>
          <p className="reposcope-page-subtitle">
            {apiError instanceof ApiError ? apiError.message : 'The API did not return repository data.'}
          </p>
          <div className="reposcope-setup__actions">
            <button type="button" className="bauhaus-btn-invert" onClick={() => void repositoryQuery.refetch()}>
              <RefreshCw size={15} /> RETRY
            </button>
            <button
              type="button"
              className="bauhaus-btn"
              onClick={changeRepository}
            >
              CHOOSE ANOTHER REPOSITORY
            </button>
          </div>
        </div>
      </main>
    );
  }

  const triggerReindex = () => {
    if (!reindexMutation.isPending) {
      reindexMutation.mutate(repository.id);
    }
  };

  const triggerStopIndexing = () => {
    if (!cancelMutation.isPending) {
      cancelMutation.mutate(repository.id);
    }
  };

  const triggerResumeEmbeddings = () => {
    if (!resumeEmbeddingsMutation.isPending) {
      resumeEmbeddingsMutation.mutate(repository.id);
    }
  };

  return (
    <div className="reposcope-app">
      <Sidebar
        activeTab={activeTab}
        onTabChange={(tab) => {
          if (tab === 'GRAPH' && activeTab !== 'GRAPH') {
            setInspectedSymbolId(null);
          }
          setActiveTab(tab);
        }}
        repository={repository}
        onChangeRepository={changeRepository}
        onReindex={triggerReindex}
        onStopIndexing={triggerStopIndexing}
        onResumeEmbeddings={triggerResumeEmbeddings}
        isReindexing={reindexMutation.isPending}
        isStopping={cancelMutation.isPending}
        isResumingEmbeddings={resumeEmbeddingsMutation.isPending}
      />
      <div className="reposcope-main-wrapper">
        <TopBar
          activeTab={activeTab}
          repositoryName={repoName}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          onSearchSubmit={() => setActiveTab('SEARCH')}
          searchLatencyMs={searchLatencyMs}
        />
        <main className="reposcope-content">
          {activeTab === 'OVERVIEW' && (
            <RepositoryOverview
              repository={repository}
              onAnalyzePR={() => setActiveTab('PR_IMPACT')}
              onOpenGraph={(symbolId, options) => {
                setInspectedSymbolId(symbolId ?? null);
                setGraphLevel(options?.level ?? (symbolId ? 'function' : 'file'));
                setGraphFileId(options?.fileId ?? null);
                setActiveTab('GRAPH');
              }}
              onOpenRecommendations={() => setActiveTab('RECOMMENDATIONS')}
              onOpenSearch={() => setActiveTab('SEARCH')}
              onOpenAsk={() => setActiveTab('RAG')}
              onReindex={triggerReindex}
              onStopIndexing={triggerStopIndexing}
              onResumeEmbeddings={triggerResumeEmbeddings}
              isReindexing={reindexMutation.isPending}
              isStopping={cancelMutation.isPending}
              isResumingEmbeddings={resumeEmbeddingsMutation.isPending}
              reindexNotice={reindexNotice}
              reindexError={reindexError}
            />
          )}
          {activeTab === 'PR_IMPACT' && (
            <PRImpactScreen
              repoId={repository.id}
              onExploreGraph={(symbolId) => {
                if (symbolId) setInspectedSymbolId(symbolId);
                setActiveTab('GRAPH');
              }}
            />
          )}
          {activeTab === 'SEARCH' && (
            <GlobalSearch
              repoId={repository.id}
              repoName={repoName}
              query={searchQuery}
              onQueryChange={setSearchQuery}
              hasEmbeddings={repository.embedded_chunks > 0}
              onSelectSymbol={(symbolId) => {
                setInspectedSymbolId(symbolId);
                setActiveTab('GRAPH');
              }}
              onLatencyChange={setSearchLatencyMs}
            />
          )}
          {activeTab === 'GRAPH' && (
            <DependencyGraphScreen
              key={`${repository.id}-${graphLevel}-${graphFileId ?? 'all'}-${inspectedSymbolId ?? 'map'}`}
              repoId={repository.id}
              repoName={repoName}
              initialLevel={graphLevel}
              initialFileId={graphFileId}
              inspectedSymbolId={inspectedSymbolId}
              onSelectSymbol={setInspectedSymbolId}
              onBackToOverview={() => setActiveTab('OVERVIEW')}
            />
          )}
          {activeTab === 'RAG' && (
            <CodebaseChat
              repoId={repository.id}
              repoName={repoName}
              onSelectSymbol={(symbolId) => {
                setInspectedSymbolId(symbolId);
                setActiveTab('GRAPH');
              }}
            />
          )}
          {activeTab === 'RECOMMENDATIONS' && (
            <RecommendationsBoard
              repoId={repository.id}
              repoName={repoName}
              onInspectSymbol={(symbolId) => {
                setInspectedSymbolId(symbolId);
                setActiveTab('GRAPH');
              }}
            />
          )}
        </main>
      </div>
      <button
        type="button"
        className="reposcope-mobile-repo-button"
        onClick={changeRepository}
        aria-label="Change repository"
      >
        <ArrowRight size={16} />
      </button>
    </div>
  );
}
