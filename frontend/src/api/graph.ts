import { apiRequest } from './client';
import type { EdgeKind } from './symbols';

export type GraphLevel = 'file' | 'function';

export interface GraphEdgeSample {
  source_name: string;
  target_name: string;
  kind: EdgeKind;
}

export interface GraphNode {
  id: string;
  level: GraphLevel;
  label: string;
  subtitle: string | null;
  file_id: number | null;
  file_path: string | null;
  symbol_id: number | null;
  kind: string;
  start_line: number | null;
  end_line: number | null;
  symbol_count: number;
  in_degree: number;
  out_degree: number;
  is_hotspot: boolean;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  kinds: EdgeKind[];
  weight: number;
  confidence: number | null;
  samples: GraphEdgeSample[];
}

export interface RepositoryGraphResponse {
  repo_id: number;
  level: GraphLevel;
  file_id: number | null;
  symbol_id: number | null;
  total_files: number;
  total_symbols: number;
  total_edges: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface FetchRepositoryGraphParams {
  repoId: number;
  level: GraphLevel;
  fileId?: number | null;
  symbolId?: number | null;
  types?: EdgeKind[];
  limit?: number;
  signal?: AbortSignal;
}

export function fetchRepositoryGraph({
  repoId,
  level,
  fileId,
  symbolId,
  types,
  limit = 40,
  signal,
}: FetchRepositoryGraphParams): Promise<RepositoryGraphResponse> {
  const params = new URLSearchParams();
  params.set('level', level);
  params.set('limit', String(limit));
  if (fileId) params.set('file_id', String(fileId));
  if (symbolId) params.set('symbol_id', String(symbolId));
  if (types && types.length > 0) params.set('types', types.join(','));
  return apiRequest<RepositoryGraphResponse>(`/repos/${repoId}/graph?${params.toString()}`, {
    signal,
  });
}
