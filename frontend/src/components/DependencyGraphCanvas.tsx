import { useMemo, useState, type MouseEvent, type WheelEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  Crosshair,
  FileCode2,
  GitBranch,
  LoaderCircle,
  RotateCcw,
  Workflow,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  fetchRepositoryGraph,
  type GraphLevel,
  type GraphNode,
} from '../api/graph';
import type { EdgeKind } from '../api/symbols';
import { computeDependencyGraphLayout, truncateLabel } from '../utils/graphLayout';
import './DependencyGraphCanvas.css';

const EDGE_KINDS: EdgeKind[] = ['CALLS', 'IMPORTS', 'INHERITS', 'EXPOSES', 'USES', 'TESTED_BY'];

interface DependencyGraphCanvasProps {
  repoId: number;
  variant?: 'overview' | 'full';
  level?: GraphLevel;
  onLevelChange?: (level: GraphLevel) => void;
  fileId?: number | null;
  onFileIdChange?: (fileId: number | null) => void;
  symbolId?: number | null;
  onSymbolIdChange?: (symbolId: number | null) => void;
  onInspectSymbol?: (symbolId: number) => void;
  onOpenFullGraph?: (options?: { level?: GraphLevel; fileId?: number | null; symbolId?: number | null }) => void;
}

export default function DependencyGraphCanvas({
  repoId,
  variant = 'full',
  level: controlledLevel,
  onLevelChange,
  fileId: controlledFileId,
  onFileIdChange,
  symbolId: controlledSymbolId,
  onSymbolIdChange,
  onInspectSymbol,
  onOpenFullGraph,
}: DependencyGraphCanvasProps) {
  const [internalLevel, setInternalLevel] = useState<GraphLevel>('file');
  const [internalFileId, setInternalFileId] = useState<number | null>(null);
  const [internalSymbolId, setInternalSymbolId] = useState<number | null>(null);
  const [selectedEdgeKind, setSelectedEdgeKind] = useState<EdgeKind | 'ALL'>('ALL');
  const [searchTerm, setSearchTerm] = useState('');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [draggingFrom, setDraggingFrom] = useState<{ x: number; y: number } | null>(null);

  const level = controlledLevel ?? internalLevel;
  const fileId = controlledFileId !== undefined ? controlledFileId : internalFileId;
  const symbolId = controlledSymbolId !== undefined ? controlledSymbolId : internalSymbolId;

  const setLevel = (next: GraphLevel) => {
    setSelectedNodeId(null);
    setHoveredNodeId(null);
    setZoom(1);
    setPan({ x: 0, y: 0 });
    if (onLevelChange) onLevelChange(next);
    else setInternalLevel(next);
  };

  const setFileScope = (nextFileId: number | null) => {
    setSelectedNodeId(null);
    setZoom(1);
    setPan({ x: 0, y: 0 });
    if (onFileIdChange) onFileIdChange(nextFileId);
    else setInternalFileId(nextFileId);
  };

  const setSymbolScope = (nextSymbolId: number | null) => {
    setSelectedNodeId(null);
    setZoom(1);
    setPan({ x: 0, y: 0 });
    if (onSymbolIdChange) onSymbolIdChange(nextSymbolId);
    else setInternalSymbolId(nextSymbolId);
  };

  const limit = variant === 'overview' ? 14 : 45;
  const activeTypes = selectedEdgeKind === 'ALL' ? undefined : [selectedEdgeKind];

  const graphQuery = useQuery({
    queryKey: ['repo-graph', repoId, level, fileId ?? null, symbolId ?? null, selectedEdgeKind, limit],
    queryFn: ({ signal }) =>
      fetchRepositoryGraph({
        repoId,
        level,
        fileId,
        symbolId,
        types: activeTypes,
        limit,
        signal,
      }),
    retry: false,
    staleTime: 30_000,
  });

  const graphData = graphQuery.data;

  const filteredData = useMemo(() => {
    const rawNodes = graphData?.nodes ?? [];
    const rawEdges = graphData?.edges ?? [];
    const term = searchTerm.trim().toLowerCase();
    if (!term) return { nodes: rawNodes, edges: rawEdges };

    const matchingIds = new Set(
      rawNodes
        .filter(
          (n) =>
            n.label.toLowerCase().includes(term) ||
            (n.file_path ?? '').toLowerCase().includes(term),
        )
        .map((n) => n.id),
    );
    const keepIds = new Set(matchingIds);
    for (const e of rawEdges) {
      if (matchingIds.has(e.source) || matchingIds.has(e.target)) {
        keepIds.add(e.source);
        keepIds.add(e.target);
      }
    }
    return {
      nodes: rawNodes.filter((n) => keepIds.has(n.id)),
      edges: rawEdges.filter((e) => keepIds.has(e.source) && keepIds.has(e.target)),
    };
  }, [graphData, searchTerm]);

  const layout = useMemo(
    () => computeDependencyGraphLayout(filteredData.nodes, filteredData.edges),
    [filteredData.edges, filteredData.nodes],
  );

  const activeFocusId = hoveredNodeId ?? selectedNodeId;
  const nodeById = useMemo(
    () => new Map(layout.nodes.map((n) => [n.id, n])),
    [layout.nodes],
  );

  const selectedNode: GraphNode | null =
    (selectedNodeId ? nodeById.get(selectedNodeId) : null) ?? null;

  const relatedSet = useMemo(() => {
    if (!activeFocusId) return null;
    const ids = new Set<string>([activeFocusId]);
    for (const e of layout.edges) {
      if (e.source === activeFocusId) ids.add(e.target);
      if (e.target === activeFocusId) ids.add(e.source);
    }
    return ids;
  }, [activeFocusId, layout.edges]);

  const outboundEdges = useMemo(
    () => (selectedNode ? layout.edges.filter((e) => e.source === selectedNode.id) : []),
    [layout.edges, selectedNode],
  );
  const inboundEdges = useMemo(
    () => (selectedNode ? layout.edges.filter((e) => e.target === selectedNode.id) : []),
    [layout.edges, selectedNode],
  );

  const hotspotNodes = useMemo(
    () =>
      [...layout.nodes]
        .sort((a, b) => (b.in_degree + b.out_degree) - (a.in_degree + a.out_degree))
        .slice(0, 6),
    [layout.nodes],
  );

  function handleWheel(event: WheelEvent<HTMLDivElement>) {
    if (variant !== 'full') return;
    event.preventDefault();
    const delta = event.deltaY < 0 ? 0.12 : -0.12;
    setZoom((prev) => Math.max(0.45, Math.min(2.4, Number((prev + delta).toFixed(2)))));
  }

  function handleMouseDown(event: MouseEvent<SVGSVGElement>) {
    if (variant !== 'full') return;
    if ((event.target as Element).closest('.dep-graph__node-group')) return;
    setDraggingFrom({ x: event.clientX - pan.x, y: event.clientY - pan.y });
  }

  function handleMouseMove(event: MouseEvent<SVGSVGElement>) {
    if (!draggingFrom) return;
    setPan({ x: event.clientX - draggingFrom.x, y: event.clientY - draggingFrom.y });
  }

  function handleMouseUp() {
    setDraggingFrom(null);
  }

  const markerSuffix = variant === 'overview' ? 'ov' : 'full';

  const renderSvgCanvas = () => {
    if (graphQuery.isPending) {
      return (
        <div className="dep-graph__empty">
          <LoaderCircle className="reposcope-spin" size={20} />
          <span>Loading {level} dependency graph…</span>
        </div>
      );
    }

    if (graphQuery.isError) {
      return (
        <div className="dep-graph__empty" role="alert">
          <span>Could not load dependency graph for this repository.</span>
          <button type="button" className="bauhaus-btn" onClick={() => void graphQuery.refetch()}>
            Retry
          </button>
        </div>
      );
    }

    if (layout.nodes.length === 0) {
      return (
        <div className="dep-graph__empty">
          <GitBranch size={20} />
          <span>
            {searchTerm.trim()
              ? `No ${level}s match "${searchTerm.trim()}".`
              : 'No indexed files or dependency edges found yet. Index the repository to explore its graph.'}
          </span>
        </div>
      );
    }

    return (
      <svg
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        className="dep-graph__svg"
        preserveAspectRatio="xMidYMid meet"
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
        style={{ cursor: variant === 'full' ? (draggingFrom ? 'grabbing' : 'grab') : 'default' }}
      >
        <defs>
          <marker
            id={`arrow-default-${markerSuffix}`}
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#94968F" />
          </marker>
          <marker
            id={`arrow-out-${markerSuffix}`}
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#20211F" />
          </marker>
          <marker
            id={`arrow-in-${markerSuffix}`}
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#2B6CB0" />
          </marker>
        </defs>

        <g transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}>
          {/* Edges */}
          <g>
            {layout.edges.map((edge) => {
              const isOutbound = activeFocusId === edge.source;
              const isInbound = activeFocusId === edge.target;
              const isHighlighted = isOutbound || isInbound;
              const dimmed = activeFocusId !== null && !isHighlighted;
              const stroke = isOutbound
                ? '#20211F'
                : isInbound
                  ? '#2B6CB0'
                  : '#94968F';
              const markerId = isOutbound
                ? `arrow-out-${markerSuffix}`
                : isInbound
                  ? `arrow-in-${markerSuffix}`
                  : `arrow-default-${markerSuffix}`;

              return (
                <g key={edge.id} style={{ opacity: dimmed ? 0.16 : 1, transition: 'opacity 0.15s' }}>
                  <path
                    d={edge.path}
                    fill="none"
                    stroke={stroke}
                    strokeWidth={isHighlighted ? 2 : 1.3}
                    strokeLinecap="round"
                    markerEnd={`url(#${markerId})`}
                  />
                  {isHighlighted && (
                    <g transform={`translate(${edge.labelX}, ${edge.labelY})`}>
                      <rect
                        x={-34}
                        y={-9}
                        width={68}
                        height={16}
                        fill="#FCFBF8"
                        stroke={stroke}
                        strokeWidth={1}
                      />
                      <text
                        x={0}
                        y={2.5}
                        textAnchor="middle"
                        fontFamily="var(--font-mono)"
                        fontSize="8.5"
                        fontWeight="700"
                        fill={stroke}
                      >
                        {edge.kinds[0]}{edge.weight > 1 ? ` ×${edge.weight}` : ''}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>

          {/* Nodes */}
          {layout.nodes.map((node) => {
            const isSelected = selectedNodeId === node.id;
            const isHovered = hoveredNodeId === node.id;
            const dimmed = relatedSet !== null && !relatedSet.has(node.id);
            const activeBorder = isSelected || isHovered;
            const titleText = truncateLabel(node.label, 24);
            const subText = truncateLabel(node.subtitle ?? `${node.out_degree} out · ${node.in_degree} in`, 27);

            return (
              <g
                key={node.id}
                className="dep-graph__node-group"
                onClick={() => setSelectedNodeId((prev) => (prev === node.id ? null : node.id))}
                onMouseEnter={() => setHoveredNodeId(node.id)}
                onMouseLeave={() => setHoveredNodeId((prev) => (prev === node.id ? null : prev))}
                style={{
                  cursor: 'pointer',
                  opacity: dimmed ? 0.28 : 1,
                  transition: 'opacity 0.15s',
                }}
              >
                <rect
                  x={node.x}
                  y={node.y}
                  width={node.width}
                  height={node.height}
                  fill={node.fill}
                  stroke={activeBorder ? 'var(--ink)' : 'var(--border)'}
                  strokeWidth={activeBorder ? 2 : 1}
                />
                <text
                  x={node.x + 12}
                  y={node.y + 24}
                  fontFamily={node.level === 'function' ? 'var(--font-mono)' : 'var(--font-sans)'}
                  fontSize="12.5"
                  fontWeight="600"
                  fill="var(--ink)"
                >
                  <title>{node.file_path ?? node.label}</title>
                  {titleText}
                </text>
                <text
                  x={node.x + 12}
                  y={node.y + 44}
                  fontFamily="var(--font-sans)"
                  fontSize="10.5"
                  fill="var(--muted)"
                >
                  {subText}
                </text>
              </g>
            );
          })}
        </g>
      </svg>
    );
  };

  if (variant === 'overview') {
    return (
      <div className="dep-graph">
        <div
          className="dep-graph__canvas-shell dep-graph__canvas-shell--overview"
          onWheel={handleWheel}
        >
          {renderSvgCanvas()}
        </div>

        {selectedNode && (
          <div className="dep-graph__overview-selection">
            <div>
              <strong>{selectedNode.label}</strong>
              <span style={{ color: 'var(--muted)', marginLeft: 8 }}>
                {selectedNode.out_degree} outgoing · {selectedNode.in_degree} incoming
              </span>
            </div>
            {selectedNode.level === 'file' && selectedNode.file_id ? (
              <button
                type="button"
                className="reposcope-inline-link-btn"
                onClick={() =>
                  onOpenFullGraph?.({ level: 'function', fileId: selectedNode.file_id })
                }
              >
                Explore functions <ArrowRight size={12} />
              </button>
            ) : selectedNode.symbol_id ? (
              <button
                type="button"
                className="reposcope-inline-link-btn"
                onClick={() => onInspectSymbol?.(selectedNode.symbol_id!)}
              >
                Inspect symbol <ArrowRight size={12} />
              </button>
            ) : null}
          </div>
        )}

        <div className="dep-graph__legend-bar">
          <div className="dep-graph__legend-items">
            <span>
              <i className="dep-graph__swatch" style={{ background: 'var(--beige)' }} />
              Entrypoint
            </span>
            <span>
              <i className="dep-graph__swatch" style={{ background: 'var(--pastel-blue)' }} />
              Connected
            </span>
            <span>
              <i className="dep-graph__swatch" style={{ background: 'var(--pastel-pink)' }} />
              Hotspot
            </span>
            <span>
              <i className="dep-graph__swatch" style={{ background: 'var(--pastel-green)' }} />
              Leaf
            </span>
          </div>
          <span>
            {graphData
              ? `${graphData.nodes.length} ${level === 'file' ? 'files' : 'functions'} · ${graphData.edges.length} arrows`
              : ''}
          </span>
        </div>
      </div>
    );
  }

  return (
    <div className="dep-graph">
      <div className="dep-graph__toolbar">
        <div className="dep-graph__toolbar-group">
          <div className="dep-graph__segmented" role="group" aria-label="Graph granularity">
            <button
              type="button"
              className={`dep-graph__seg-btn ${level === 'file' ? 'dep-graph__seg-btn--active' : ''}`}
              onClick={() => {
                setSymbolScope(null);
                setLevel('file');
              }}
            >
              <FileCode2 size={14} />
              Files (High-level)
            </button>
            <button
              type="button"
              className={`dep-graph__seg-btn ${level === 'function' ? 'dep-graph__seg-btn--active' : ''}`}
              onClick={() => setLevel('function')}
            >
              <Workflow size={14} />
              Functions (Low-level)
            </button>
          </div>

          {fileId && (
            <span className="dep-graph__scope-pill">
              File #{fileId}
              <button
                type="button"
                className="dep-graph__scope-clear"
                aria-label="Clear file filter"
                onClick={() => setFileScope(null)}
              >
                <X size={12} />
              </button>
            </span>
          )}

          {symbolId && (
            <span className="dep-graph__scope-pill">
              Symbol #{symbolId}
              <button
                type="button"
                className="dep-graph__scope-clear"
                aria-label="Clear symbol filter"
                onClick={() => setSymbolScope(null)}
              >
                <X size={12} />
              </button>
            </span>
          )}
        </div>

        <div className="dep-graph__toolbar-group">
          <input
            type="search"
            className="bauhaus-input dep-graph__search"
            placeholder={`Filter ${level}s…`}
            aria-label={`Filter ${level}s`}
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
          />

          <div className="dep-graph__zoom-controls" aria-label="Zoom controls">
            <button
              type="button"
              className="dep-graph__zoom-btn"
              aria-label="Zoom out"
              onClick={() => setZoom((z) => Math.max(0.45, Number((z - 0.15).toFixed(2))))}
            >
              <ZoomOut size={13} />
            </button>
            <span className="dep-graph__zoom-label">{Math.round(zoom * 100)}%</span>
            <button
              type="button"
              className="dep-graph__zoom-btn"
              aria-label="Zoom in"
              onClick={() => setZoom((z) => Math.min(2.4, Number((z + 0.15).toFixed(2))))}
            >
              <ZoomIn size={13} />
            </button>
            <button
              type="button"
              className="dep-graph__zoom-btn"
              aria-label="Reset view"
              onClick={() => {
                setZoom(1);
                setPan({ x: 0, y: 0 });
              }}
            >
              <RotateCcw size={13} />
            </button>
          </div>
        </div>

        <div className="dep-graph__toolbar-group" style={{ width: '100%' }}>
          <button
            type="button"
            className={`dep-graph__filter-chip ${selectedEdgeKind === 'ALL' ? 'dep-graph__filter-chip--active' : ''}`}
            onClick={() => setSelectedEdgeKind('ALL')}
          >
            ALL EDGES
          </button>
          {EDGE_KINDS.map((kind) => (
            <button
              key={kind}
              type="button"
              className={`dep-graph__filter-chip ${selectedEdgeKind === kind ? 'dep-graph__filter-chip--active' : ''}`}
              onClick={() => setSelectedEdgeKind(kind)}
            >
              {kind}
            </button>
          ))}
        </div>
      </div>

      <div className="dep-graph__workspace">
        <div className="dep-graph__canvas-shell" onWheel={handleWheel}>
          {renderSvgCanvas()}
          <div className="dep-graph__canvas-hint">
            Click a node to trace arrows · Drag to pan · Scroll to zoom
          </div>
        </div>

        <aside className="dep-graph__inspector" aria-label="Graph selection inspector">
          {selectedNode ? (
            <>
              <div className="dep-graph__inspector-header">
                <span className="reposcope-eyebrow">
                  {selectedNode.level === 'file' ? 'FILE NODE' : selectedNode.kind.toUpperCase()}
                  {selectedNode.is_hotspot ? ' // HOTSPOT' : ''}
                </span>
                <h3 className="dep-graph__inspector-title">{selectedNode.label}</h3>
                {selectedNode.file_path && (
                  <p className="dep-graph__inspector-path">
                    {selectedNode.file_path}
                    {selectedNode.start_line ? `:L${selectedNode.start_line}` : ''}
                  </p>
                )}
              </div>

              <div className="dep-graph__inspector-stats">
                <div className="dep-graph__stat-box">
                  <span>Refers to</span>
                  <strong>{selectedNode.out_degree}</strong>
                </div>
                <div className="dep-graph__stat-box">
                  <span>Referenced by</span>
                  <strong>{selectedNode.in_degree}</strong>
                </div>
              </div>

              <div className="dep-graph__edge-section">
                <h4>→ Outgoing references ({outboundEdges.length})</h4>
                {outboundEdges.length === 0 ? (
                  <p style={{ fontSize: 12, color: 'var(--muted)' }}>
                    No outgoing references in the current view.
                  </p>
                ) : (
                  <ul className="dep-graph__edge-list">
                    {outboundEdges.map((edge) => {
                      const target = nodeById.get(edge.target);
                      if (!target) return null;
                      return (
                        <li key={edge.id}>
                          <button
                            type="button"
                            className="dep-graph__edge-item"
                            onClick={() => setSelectedNodeId(target.id)}
                          >
                            <div className="dep-graph__edge-item-top">
                              <span>{target.label}</span>
                              <span className="dep-graph__edge-item-kinds">
                                {edge.kinds.join(', ')}
                              </span>
                            </div>
                            {edge.samples[0] && (
                              <span className="dep-graph__edge-item-sample">
                                {edge.samples[0].source_name} → {edge.samples[0].target_name}
                              </span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              <div className="dep-graph__edge-section">
                <h4>← Incoming callers ({inboundEdges.length})</h4>
                {inboundEdges.length === 0 ? (
                  <p style={{ fontSize: 12, color: 'var(--muted)' }}>
                    No incoming callers in the current view.
                  </p>
                ) : (
                  <ul className="dep-graph__edge-list">
                    {inboundEdges.map((edge) => {
                      const source = nodeById.get(edge.source);
                      if (!source) return null;
                      return (
                        <li key={edge.id}>
                          <button
                            type="button"
                            className="dep-graph__edge-item"
                            onClick={() => setSelectedNodeId(source.id)}
                          >
                            <div className="dep-graph__edge-item-top">
                              <span>{source.label}</span>
                              <span className="dep-graph__edge-item-kinds">
                                {edge.kinds.join(', ')}
                              </span>
                            </div>
                            {edge.samples[0] && (
                              <span className="dep-graph__edge-item-sample">
                                {edge.samples[0].source_name} → {edge.samples[0].target_name}
                              </span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              <div className="dep-graph__inspector-actions">
                {selectedNode.level === 'file' && selectedNode.file_id && (
                  <button
                    type="button"
                    className="bauhaus-btn-invert"
                    onClick={() => {
                      setSymbolScope(null);
                      setFileScope(selectedNode.file_id!);
                      setLevel('function');
                    }}
                  >
                    <Workflow size={14} /> Drill into functions in this file
                  </button>
                )}

                {selectedNode.level === 'function' && selectedNode.symbol_id && (
                  <>
                    <button
                      type="button"
                      className="bauhaus-btn-invert"
                      onClick={() => onInspectSymbol?.(selectedNode.symbol_id!)}
                    >
                      Inspect 1-hop symbol detail <ArrowRight size={14} />
                    </button>
                    <button
                      type="button"
                      className="bauhaus-btn"
                      onClick={() => {
                        setFileScope(null);
                        setSymbolScope(selectedNode.symbol_id!);
                      }}
                    >
                      <Crosshair size={14} /> Focus symbol neighborhood
                    </button>
                  </>
                )}
              </div>
            </>
          ) : (
            <>
              <div className="dep-graph__inspector-header">
                <span className="reposcope-eyebrow">PROJECT GRAPH SUMMARY</span>
                <h3 className="dep-graph__inspector-title">
                  {level === 'file' ? 'File-level map' : 'Function-level map'}
                </h3>
                <p className="dep-graph__inspector-path">
                  Select any node to trace incoming and outgoing dependency arrows.
                </p>
              </div>

              <div className="dep-graph__inspector-stats">
                <div className="dep-graph__stat-box">
                  <span>Showing {level}s</span>
                  <strong>{layout.nodes.length}</strong>
                </div>
                <div className="dep-graph__stat-box">
                  <span>Arrows</span>
                  <strong>{layout.edges.length}</strong>
                </div>
                <div className="dep-graph__stat-box">
                  <span>Total files</span>
                  <strong>{graphData?.total_files ?? 0}</strong>
                </div>
                <div className="dep-graph__stat-box">
                  <span>Total symbols</span>
                  <strong>{graphData?.total_symbols ?? 0}</strong>
                </div>
              </div>

              <div className="dep-graph__edge-section">
                <h4>Key nodes in view</h4>
                <ul className="dep-graph__edge-list">
                  {hotspotNodes.map((node) => (
                    <li key={node.id}>
                      <button
                        type="button"
                        className="dep-graph__edge-item"
                        onClick={() => setSelectedNodeId(node.id)}
                      >
                        <div className="dep-graph__edge-item-top">
                          <span>{node.label}</span>
                          <span className="dep-graph__edge-item-kinds">
                            {node.out_degree}→ · {node.in_degree}←
                          </span>
                        </div>
                        {node.subtitle && (
                          <span className="dep-graph__edge-item-sample">{node.subtitle}</span>
                        )}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            </>
          )}
        </aside>
      </div>

      <div className="dep-graph__legend-bar">
        <div className="dep-graph__legend-items">
          <span>
            <i className="dep-graph__swatch" style={{ background: 'var(--beige)' }} />
            Entrypoint (0 incoming)
          </span>
          <span>
            <i className="dep-graph__swatch" style={{ background: 'var(--pastel-blue)' }} />
            Connected module / function
          </span>
          <span>
            <i className="dep-graph__swatch" style={{ background: 'var(--pastel-pink)' }} />
            Hotspot (high traffic)
          </span>
          <span>
            <i className="dep-graph__swatch" style={{ background: 'var(--pastel-green)' }} />
            Leaf dependency
          </span>
          <span>
            <strong style={{ color: '#20211F' }}>→</strong> Outgoing reference
          </span>
          <span>
            <strong style={{ color: '#2B6CB0' }}>→</strong> Incoming caller
          </span>
        </div>
        <span>
          Showing {layout.nodes.length} of{' '}
          {level === 'file' ? (graphData?.total_files ?? 0) : (graphData?.total_symbols ?? 0)}{' '}
          {level}s
        </span>
      </div>
    </div>
  );
}
