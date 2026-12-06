import { apiRequest } from './client';

export interface Repository {
  id: number;
  url: string;
  name: string;
  default_branch: string;
  status: string;
  head_sha: string | null;
  snapshot_id: number | null;
  file_count: number | null;
  symbol_count: number | null;
  ingestion_job_id: number | null;
  ingestion_status: 'queued' | 'running' | 'succeeded' | 'failed' | null;
  ingestion_progress_percent: number;
  ingestion_stage: string | null;
  ingestion_error: string | null;
  total_chunks: number;
  embedded_chunks: number;
  embedding_status: 'queued' | 'running' | 'succeeded' | 'failed' | null;
  embedding_progress_percent: number;
  embedding_error: string | null;
}

export interface RepositoryListItem {
  id: number;
  url: string;
  name: string;
  status: string;
  head_sha: string | null;
  snapshot_id: number | null;
  file_count: number;
  symbol_count: number;
  indexed_at: string | null;
  ingestion_job_id: number | null;
  ingestion_status: 'queued' | 'running' | 'succeeded' | 'failed' | null;
  ingestion_progress_percent: number;
  ingestion_stage: string | null;
  ingestion_error: string | null;
  total_chunks: number;
  embedded_chunks: number;
  embedding_status: 'queued' | 'running' | 'succeeded' | 'failed' | null;
  embedding_progress_percent: number;
  embedding_error: string | null;
}

export interface RegisterRepositoryResponse {
  repo_id: number;
  status: 'pending';
  message: string;
}

export function listRepositories(signal?: AbortSignal) {
  return apiRequest<RepositoryListItem[]>('/repos', { signal });
}

export function getRepository(repoId: number, signal?: AbortSignal) {
  return apiRequest<Repository>(`/repos/${repoId}`, { signal });
}

export function registerRepository(url: string, options?: { reindex?: boolean }) {
  return apiRequest<RegisterRepositoryResponse>('/repos', {
    method: 'POST',
    body: JSON.stringify({
      url,
      ...(options?.reindex ? { reindex: true } : {}),
    }),
  });
}

export function reindexRepository(repoId: number) {
  return apiRequest<RegisterRepositoryResponse>(`/repos/${repoId}/reindex`, {
    method: 'POST',
  });
}

export function cancelRepositoryIndexing(repoId: number) {
  return apiRequest<RegisterRepositoryResponse>(`/repos/${repoId}/cancel`, {
    method: 'POST',
  });
}

export function resumeRepositoryEmbeddings(repoId: number) {
  return apiRequest<RegisterRepositoryResponse>(`/repos/${repoId}/embeddings/resume`, {
    method: 'POST',
  });
}
