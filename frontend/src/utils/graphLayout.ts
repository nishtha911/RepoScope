import type { GraphEdge, GraphNode } from '../api/graph';

export interface PositionedGraphNode extends GraphNode {
  x: number;
  y: number;
  width: number;
  height: number;
  fill: string;
  column: number;
}

export interface PositionedGraphEdge extends GraphEdge {
  path: string;
  labelX: number;
  labelY: number;
  isBackward: boolean;
}

export interface GraphLayoutResult {
  nodes: PositionedGraphNode[];
  edges: PositionedGraphEdge[];
  width: number;
  height: number;
}

function nodeFillColor(node: GraphNode): string {
  if (node.is_hotspot) return 'var(--pastel-pink)';
  if (node.in_degree === 0 && node.out_degree > 0) return 'var(--beige)';
  if (node.out_degree === 0 && node.in_degree > 0) return 'var(--pastel-green)';
  if (node.in_degree > 0 || node.out_degree > 0) return 'var(--pastel-blue)';
  return '#FFFFFF';
}

function nodeWidth(label: string, subtitle: string | null): number {
  const longest = Math.max(label.length, Math.min((subtitle ?? '').length, 28));
  return Math.max(156, Math.min(240, 28 + longest * 6.8));
}

export function truncateLabel(text: string, max = 26): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

export function computeDependencyGraphLayout(
  rawNodes: GraphNode[],
  rawEdges: GraphEdge[],
): GraphLayoutResult {
  if (rawNodes.length === 0) {
    return { nodes: [], edges: [], width: 640, height: 260 };
  }

  const nodeMap = new Map(rawNodes.map((n) => [n.id, n]));
  const validEdges = rawEdges.filter(
    (e) => nodeMap.has(e.source) && nodeMap.has(e.target) && e.source !== e.target,
  );

  const outMap = new Map<string, string[]>();
  const inMap = new Map<string, string[]>();
  const inDegree = new Map<string, number>();

  for (const n of rawNodes) {
    outMap.set(n.id, []);
    inMap.set(n.id, []);
    inDegree.set(n.id, 0);
  }
  for (const e of validEdges) {
    outMap.get(e.source)!.push(e.target);
    inMap.get(e.target)!.push(e.source);
    inDegree.set(e.target, (inDegree.get(e.target) ?? 0) + 1);
  }

  const connected = rawNodes.filter(
    (n) => (outMap.get(n.id)?.length ?? 0) > 0 || (inMap.get(n.id)?.length ?? 0) > 0,
  );
  const isolated = rawNodes.filter(
    (n) => (outMap.get(n.id)?.length ?? 0) === 0 && (inMap.get(n.id)?.length ?? 0) === 0,
  );

  // Cycle-tolerant topological layering for connected nodes
  const remaining = new Set(connected.map((n) => n.id));
  const remIn = new Map<string, number>();
  for (const id of remaining) remIn.set(id, inDegree.get(id) ?? 0);

  const topoOrder: string[] = [];
  while (remaining.size > 0) {
    let picked: string | null = null;
    let bestIn = Infinity;
    let bestOut = -1;
    for (const id of remaining) {
      const curIn = remIn.get(id) ?? 0;
      const curOut = outMap.get(id)?.length ?? 0;
      if (curIn < bestIn || (curIn === bestIn && curOut > bestOut)) {
        bestIn = curIn;
        bestOut = curOut;
        picked = id;
      }
    }
    if (!picked) break;
    remaining.delete(picked);
    topoOrder.push(picked);
    for (const next of outMap.get(picked) ?? []) {
      if (remaining.has(next)) {
        remIn.set(next, Math.max(0, (remIn.get(next) ?? 0) - 1));
      }
    }
  }

  const layer = new Map<string, number>();
  const positionInOrder = new Map(topoOrder.map((id, idx) => [id, idx]));

  for (const id of topoOrder) {
    let maxParentLayer = -1;
    for (const parent of inMap.get(id) ?? []) {
      if ((positionInOrder.get(parent) ?? 0) < (positionInOrder.get(id) ?? 0)) {
        maxParentLayer = Math.max(maxParentLayer, layer.get(parent) ?? 0);
      }
    }
    layer.set(id, maxParentLayer + 1);
  }

  const maxConnectedCol = Math.max(0, ...Array.from(layer.values()));
  const columns = new Map<number, GraphNode[]>();
  for (const id of topoOrder) {
    const col = layer.get(id) ?? 0;
    const list = columns.get(col) ?? [];
    list.push(nodeMap.get(id)!);
    columns.set(col, list);
  }

  // Barycenter sort within each column to reduce edge crossings
  const yIndex = new Map<string, number>();
  const sortedColKeys = Array.from(columns.keys()).sort((a, b) => a - b);
  for (const col of sortedColKeys) {
    const group = columns.get(col)!;
    if (col > 0) {
      group.sort((a, b) => {
        const predsA = (inMap.get(a.id) ?? []).filter((p) => (layer.get(p) ?? 0) < col);
        const predsB = (inMap.get(b.id) ?? []).filter((p) => (layer.get(p) ?? 0) < col);
        const avgA =
          predsA.length > 0
            ? predsA.reduce((acc, p) => acc + (yIndex.get(p) ?? 0), 0) / predsA.length
            : Number.MAX_SAFE_INTEGER;
        const avgB =
          predsB.length > 0
            ? predsB.reduce((acc, p) => acc + (yIndex.get(p) ?? 0), 0) / predsB.length
            : Number.MAX_SAFE_INTEGER;
        if (avgA !== avgB) return avgA - avgB;
        return (b.in_degree + b.out_degree) - (a.in_degree + a.out_degree);
      });
    } else {
      group.sort((a, b) => b.out_degree - a.out_degree || a.label.localeCompare(b.label));
    }
    group.forEach((n, idx) => yIndex.set(n.id, idx));
  }

  const padX = 36;
  const padY = 30;
  const colGap = 86;
  const rowGap = 24;
  const nodeHeight = 62;

  const colWidths = new Map<number, number>();
  for (const col of sortedColKeys) {
    const maxW = Math.max(...columns.get(col)!.map((n) => nodeWidth(n.label, n.subtitle)));
    colWidths.set(col, maxW);
  }

  const colX = new Map<number, number>();
  let cursorX = padX;
  for (const col of sortedColKeys) {
    colX.set(col, cursorX);
    cursorX += (colWidths.get(col) ?? 170) + colGap;
  }

  const maxRowsInConnected = Math.max(
    1,
    ...sortedColKeys.map((col) => columns.get(col)!.length),
  );
  const connectedBlockHeight =
    maxRowsInConnected * nodeHeight + Math.max(0, maxRowsInConnected - 1) * rowGap;

  const positioned: PositionedGraphNode[] = [];
  const positionedById = new Map<string, PositionedGraphNode>();

  for (const col of sortedColKeys) {
    const group = columns.get(col)!;
    const colH = group.length * nodeHeight + Math.max(0, group.length - 1) * rowGap;
    const offsetY = padY + (connectedBlockHeight - colH) / 2;
    const x = colX.get(col) ?? padX;

    group.forEach((node, idx) => {
      const width = nodeWidth(node.label, node.subtitle);
      const y = offsetY + idx * (nodeHeight + rowGap);
      const item: PositionedGraphNode = {
        ...node,
        x,
        y,
        width,
        height: nodeHeight,
        fill: nodeFillColor(node),
        column: col,
      };
      positioned.push(item);
      positionedById.set(item.id, item);
    });
  }

  // Place isolated nodes neatly below connected graph (or in a grid if there are no edges)
  let totalHeight = padY * 2 + connectedBlockHeight;
  let totalWidth = Math.max(640, cursorX - colGap + padX);

  if (isolated.length > 0) {
    const isoStartY = connected.length > 0 ? totalHeight + 8 : padY;
    const colsPerRow = Math.max(3, Math.min(5, sortedColKeys.length || 4));
    let rowX = padX;
    let rowY = isoStartY;
    let maxRowX = totalWidth;
    let rowCount = 0;

    for (const node of isolated) {
      const width = nodeWidth(node.label, node.subtitle);
      if (rowCount >= colsPerRow) {
        rowCount = 0;
        rowX = padX;
        rowY += nodeHeight + rowGap;
      }
      const item: PositionedGraphNode = {
        ...node,
        x: rowX,
        y: rowY,
        width,
        height: nodeHeight,
        fill: nodeFillColor(node),
        column: maxConnectedCol + 1,
      };
      positioned.push(item);
      positionedById.set(item.id, item);
      rowX += width + 24;
      maxRowX = Math.max(maxRowX, rowX + padX);
      rowCount += 1;
    }
    totalWidth = Math.max(totalWidth, maxRowX);
    totalHeight = rowY + nodeHeight + padY;
  }

  const edges: PositionedGraphEdge[] = [];
  for (const edge of validEdges) {
    const src = positionedById.get(edge.source);
    const tgt = positionedById.get(edge.target);
    if (!src || !tgt) continue;

    const isBackward = tgt.column <= src.column;
    let path = '';
    let labelX = 0;
    let labelY = 0;

    if (!isBackward) {
      const x1 = src.x + src.width;
      const y1 = src.y + src.height / 2;
      const x2 = tgt.x - 4;
      const y2 = tgt.y + tgt.height / 2;
      const dx = Math.max(36, (x2 - x1) * 0.5);
      path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      labelX = (x1 + x2) / 2;
      labelY = (y1 + y2) / 2;
    } else {
      // Graceful loop over the top/bottom for cycles or same-column edges
      const x1 = src.x + src.width / 2;
      const y1 = src.y;
      const x2 = tgt.x + tgt.width / 2;
      const y2 = tgt.y - 4;
      const arcTop = Math.min(y1, y2) - 42;
      path = `M ${x1} ${y1} C ${x1} ${arcTop}, ${x2} ${arcTop}, ${x2} ${y2}`;
      labelX = (x1 + x2) / 2;
      labelY = arcTop + 12;
    }

    edges.push({
      ...edge,
      path,
      labelX,
      labelY,
      isBackward,
    });
  }

  return {
    nodes: positioned,
    edges,
    width: Math.max(640, Math.ceil(totalWidth)),
    height: Math.max(260, Math.ceil(totalHeight)),
  };
}
