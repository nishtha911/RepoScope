import { useMemo, useState } from 'react';
import { ArrowUpRight, Flame, GitBranch } from 'lucide-react';
import type { ImpactEdgeItem, ImpactedSymbolItem } from '../../types/prImpact';

interface Props {
  symbols: ImpactedSymbolItem[];
  edges: ImpactEdgeItem[];
  onInspectSymbol?: (symbolId: number) => void;
}

const MAX_GRAPH_NODES = 48;

function heatTier(weight: number, depth: number): {
  label: string;
  bg: string;
  border: string;
  text: string;
  bar: string;
} {
  if (depth === 0) {
    return {
      label: 'MODIFIED',
      bg: '#fee2e2',
      border: '#dc2626',
      text: '#7f1d1d',
      bar: '#dc2626',
    };
  }
  if (weight >= 0.7) {
    return {
      label: 'HIGH',
      bg: '#ffedd5',
      border: '#ea580c',
      text: '#7c2d12',
      bar: '#ea580c',
    };
  }
  if (weight >= 0.4) {
    return {
      label: 'MEDIUM',
      bg: '#fef9c3',
      border: '#ca8a04',
      text: '#713f12',
      bar: '#ca8a04',
    };
  }
  return {
    label: 'LOW',
    bg: '#e0f2fe',
    border: '#0284c7',
    text: '#0c4a6e',
    bar: '#0284c7',
  };
}

function shortFile(path: string): string {
  const parts = path.split('/');
  return parts.length <= 2 ? path : `…/${parts.slice(-2).join('/')}`;
}

function truncate(label: string, maxLen: number): string {
  return label.length > maxLen ? `${label.slice(0, maxLen - 1)}…` : label;
}

export default function BlastRadiusVisualizer({ symbols, edges, onInspectSymbol }: Props) {
  const [view, setView] = useState<'graph' | 'heatmap'>('graph');
  const [selectedId, setSelectedId] = useState<number | null>(
    () => symbols[0]?.symbol_id ?? null,
  );

  const graphLayout = useMemo(() => {
    const shown = symbols.slice(0, MAX_GRAPH_NODES);
    const shownIds = new Set(shown.map((s) => s.symbol_id));
    const columns = new Map<number, ImpactedSymbolItem[]>();
    for (const sym of shown) {
      const list = columns.get(sym.depth) ?? [];
      list.push(sym);
      columns.set(sym.depth, list);
    }
    const depths = Array.from(columns.keys()).sort((a, b) => a - b);
    const colWidth = 220;
    const nodeW = 176;
    const nodeH = 54;
    const rowGap = 14;
    const padX = 24;
    const padY = 44;

    const maxRows = Math.max(1, ...Array.from(columns.values()).map((c) => c.length));
    const width = Math.max(540, padX * 2 + depths.length * colWidth);
    const height = Math.max(220, padY + 24 + maxRows * (nodeH + rowGap));

    const positions = new Map<
      number,
      { x: number; y: number; sym: ImpactedSymbolItem }
    >();
    depths.forEach((depth, colIdx) => {
      const items = columns.get(depth) ?? [];
      const colHeight = items.length * nodeH + Math.max(0, items.length - 1) * rowGap;
      const startY = padY + Math.max(0, (height - padY - 24 - colHeight) / 2);
      items.forEach((sym, rowIdx) => {
        positions.set(sym.symbol_id, {
          x: padX + colIdx * colWidth,
          y: startY + rowIdx * (nodeH + rowGap),
          sym,
        });
      });
    });

    const visibleEdges = edges.filter(
      (e) => shownIds.has(e.source_id) && shownIds.has(e.target_id),
    );

    return {
      depths,
      positions,
      visibleEdges,
      width,
      height,
      nodeW,
      nodeH,
      colWidth,
      padX,
      truncatedCount: Math.max(0, symbols.length - shown.length),
    };
  }, [edges, symbols]);

  const heatmapGroups = useMemo(() => {
    const byFile = new Map<string, ImpactedSymbolItem[]>();
    for (const sym of symbols) {
      const list = byFile.get(sym.file_path) ?? [];
      list.push(sym);
      byFile.set(sym.file_path, list);
    }
    return Array.from(byFile.entries())
      .map(([filePath, items]) => {
        const sorted = [...items].sort((a, b) => b.weight - a.weight || a.depth - b.depth);
        const maxWeight = Math.max(...sorted.map((i) => i.weight));
        return { filePath, items: sorted, maxWeight };
      })
      .sort((a, b) => b.maxWeight - a.maxWeight || b.items.length - a.items.length);
  }, [symbols]);

  const selectedSymbol =
    symbols.find((s) => s.symbol_id === selectedId) ?? symbols[0] ?? null;

  const connectedToSelected = useMemo(() => {
    const set = new Set<number>();
    if (!selectedSymbol) return set;
    set.add(selectedSymbol.symbol_id);
    for (const e of edges) {
      if (e.source_id === selectedSymbol.symbol_id) set.add(e.target_id);
      if (e.target_id === selectedSymbol.symbol_id) set.add(e.source_id);
    }
    return set;
  }, [edges, selectedSymbol]);

  if (symbols.length === 0) {
    return null;
  }

  return (
    <section className="reposcope-blast-panel" aria-labelledby="blast-visual-title">
      <div className="reposcope-blast-panel__header">
        <div>
          <span className="reposcope-eyebrow">BLAST RADIUS VISUALIZATION</span>
          <h3 id="blast-visual-title">Affected Functions & Ripple Map</h3>
        </div>
        <div className="reposcope-blast-panel__controls">
          <div className="reposcope-blast-legend" aria-label="Heat legend">
            <span className="reposcope-blast-legend__dot" style={{ background: '#dc2626' }} /> Modified
            <span className="reposcope-blast-legend__dot" style={{ background: '#ea580c' }} /> High
            <span className="reposcope-blast-legend__dot" style={{ background: '#ca8a04' }} /> Med
            <span className="reposcope-blast-legend__dot" style={{ background: '#0284c7' }} /> Low
          </div>
          <div className="reposcope-blast-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={view === 'graph'}
              className={`bauhaus-btn ${view === 'graph' ? 'bauhaus-btn-invert' : ''}`}
              onClick={() => setView('graph')}
            >
              <GitBranch size={13} /> RIPPLE GRAPH
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'heatmap'}
              className={`bauhaus-btn ${view === 'heatmap' ? 'bauhaus-btn-invert' : ''}`}
              onClick={() => setView('heatmap')}
            >
              <Flame size={13} /> IMPACT HEATMAP
            </button>
          </div>
        </div>
      </div>

      {view === 'graph' ? (
        <div className="reposcope-blast-graph-wrap">
          {graphLayout.truncatedCount > 0 && (
            <div className="reposcope-blast-note">
              Showing top {MAX_GRAPH_NODES} highest-impact nodes in the graph ({graphLayout.truncatedCount} more in Impact Heatmap).
            </div>
          )}
          <div className="reposcope-blast-svg-scroll">
            <svg
              className="reposcope-blast-svg"
              width={graphLayout.width}
              height={graphLayout.height}
              viewBox={`0 0 ${graphLayout.width} ${graphLayout.height}`}
              role="img"
              aria-label="Blast radius dependency graph"
            >
              <defs>
                <marker
                  id="blast-arrow"
                  markerWidth="8"
                  markerHeight="8"
                  refX="7"
                  refY="3.5"
                  orient="auto"
                >
                  <polygon points="0 0, 8 3.5, 0 7" fill="#475569" />
                </marker>
                <marker
                  id="blast-arrow-active"
                  markerWidth="8"
                  markerHeight="8"
                  refX="7"
                  refY="3.5"
                  orient="auto"
                >
                  <polygon points="0 0, 8 3.5, 0 7" fill="#dc2626" />
                </marker>
              </defs>

              {graphLayout.depths.map((depth, colIdx) => (
                <text
                  key={`col-label-${depth}`}
                  x={graphLayout.padX + colIdx * graphLayout.colWidth}
                  y={22}
                  className="reposcope-blast-col-label"
                >
                  {depth === 0 ? 'D0 · MODIFIED' : `D${depth} · RIPPLE`}
                </text>
              ))}

              {/* Draw ripple curves from target_id (earlier depth) -> source_id (dependent caller) */}
              {graphLayout.visibleEdges.map((edge, idx) => {
                const fromPos = graphLayout.positions.get(edge.target_id);
                const toPos = graphLayout.positions.get(edge.source_id);
                if (!fromPos || !toPos) return null;
                const active =
                  selectedSymbol &&
                  (edge.source_id === selectedSymbol.symbol_id ||
                    edge.target_id === selectedSymbol.symbol_id);
                const x1 = fromPos.x + graphLayout.nodeW;
                const y1 = fromPos.y + graphLayout.nodeH / 2;
                const x2 = toPos.x;
                const y2 = toPos.y + graphLayout.nodeH / 2;
                const dx = Math.max(36, Math.abs(x2 - x1) * 0.45);
                const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
                return (
                  <path
                    key={`edge-${edge.source_id}-${edge.target_id}-${idx}`}
                    d={d}
                    fill="none"
                    stroke={active ? '#dc2626' : '#94a3b8'}
                    strokeWidth={active ? 2.2 : 1.3}
                    strokeOpacity={selectedSymbol && !active ? 0.3 : 0.9}
                    markerEnd={active ? 'url(#blast-arrow-active)' : 'url(#blast-arrow)'}
                  />
                );
              })}

              {Array.from(graphLayout.positions.values()).map(({ x, y, sym }) => {
                const tier = heatTier(sym.weight, sym.depth);
                const isSelected = selectedSymbol?.symbol_id === sym.symbol_id;
                const isDimmed =
                  selectedSymbol !== null && !connectedToSelected.has(sym.symbol_id);
                return (
                  <g
                    key={`node-${sym.symbol_id}`}
                    transform={`translate(${x}, ${y})`}
                    className="reposcope-blast-node"
                    style={{ opacity: isDimmed ? 0.42 : 1, cursor: 'pointer' }}
                    onClick={() => setSelectedId(sym.symbol_id)}
                  >
                    <rect
                      width={graphLayout.nodeW}
                      height={graphLayout.nodeH}
                      rx={2}
                      fill={tier.bg}
                      stroke={isSelected ? '#000000' : tier.border}
                      strokeWidth={isSelected ? 2.8 : 1.5}
                    />
                    <rect
                      width={5}
                      height={graphLayout.nodeH}
                      fill={tier.bar}
                    />
                    <text x={12} y={20} fill={tier.text} className="reposcope-blast-node__title">
                      {truncate(sym.name, 20)}
                    </text>
                    <text x={12} y={35} fill="#475569" className="reposcope-blast-node__file">
                      {truncate(shortFile(sym.file_path), 24)}
                    </text>
                    <text
                      x={graphLayout.nodeW - 8}
                      y={47}
                      textAnchor="end"
                      fill={tier.text}
                      className="reposcope-blast-node__heat"
                    >
                      {Math.round(sym.weight * 100)}%
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
        </div>
      ) : (
        <div className="reposcope-heatmap-grid">
          {heatmapGroups.map((group) => (
            <div key={group.filePath} className="reposcope-heatmap-file">
              <div className="reposcope-heatmap-file__head">
                <span className="reposcope-heatmap-file__path" title={group.filePath}>
                  {group.filePath}
                </span>
                <span className="reposcope-heatmap-file__meta">
                  {group.items.length} fn · max {Math.round(group.maxWeight * 100)}%
                </span>
              </div>
              <div className="reposcope-heatmap-cells">
                {group.items.map((sym) => {
                  const tier = heatTier(sym.weight, sym.depth);
                  const isSelected = selectedSymbol?.symbol_id === sym.symbol_id;
                  return (
                    <button
                      key={sym.symbol_id}
                      type="button"
                      className={`reposcope-heatmap-cell ${
                        isSelected ? 'reposcope-heatmap-cell--selected' : ''
                      }`}
                      style={{
                        backgroundColor: tier.bg,
                        borderColor: isSelected ? '#000000' : tier.border,
                        color: tier.text,
                      }}
                      onClick={() => setSelectedId(sym.symbol_id)}
                      title={`${sym.name} (${sym.kind}) · Depth ${sym.depth} · Heat ${Math.round(
                        sym.weight * 100,
                      )}%`}
                    >
                      <span className="reposcope-heatmap-cell__name">{sym.name}</span>
                      <span className="reposcope-heatmap-cell__badge">
                        D{sym.depth} · {Math.round(sym.weight * 100)}%
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}

      {selectedSymbol && (
        <div className="reposcope-blast-inspector">
          <div>
            <strong>{selectedSymbol.name}</strong>
            <span>
              {selectedSymbol.file_path} · {selectedSymbol.kind} ·{' '}
              {selectedSymbol.depth === 0
                ? 'Directly modified'
                : `Depth ${selectedSymbol.depth} ripple`}{' '}
              · Heat {Math.round(selectedSymbol.weight * 100)}%
              {selectedSymbol.relationship_path.length > 0
                ? ` · via ${selectedSymbol.relationship_path.join(' → ')}`
                : ''}
            </span>
          </div>
          {onInspectSymbol && (
            <button
              type="button"
              className="bauhaus-btn"
              onClick={() => onInspectSymbol(selectedSymbol.symbol_id)}
            >
              OPEN IN FULL GRAPH <ArrowUpRight size={13} />
            </button>
          )}
        </div>
      )}
    </section>
  );
}
