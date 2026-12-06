"""Project-wide file and function dependency graph aggregation."""
from collections import defaultdict
from pathlib import PurePosixPath
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import aliased

from reposcope.contracts.api import (
    GraphEdge,
    GraphEdgeSample,
    GraphLevel,
    GraphNode,
    RepositoryGraphResponse,
)
from reposcope.contracts.vocabulary import EdgeKind
from reposcope.models import Edge, File, Repository as RepositoryRecord, Symbol


class GraphRepositoryNotFoundError(LookupError):
    pass


_CALLABLE_KINDS = frozenset({"endpoint", "function", "method", "class"})


def _file_graph(
    *,
    repo_id: int,
    files: list,
    symbols_by_id: dict,
    symbol_counts_by_file: dict[int, int],
    edge_rows: list,
    focus_file_id: int | None,
    limit: int,
) -> RepositoryGraphResponse:
    agg: dict[tuple[int, int], dict] = {}
    in_deg: dict[int, int] = defaultdict(int)
    out_deg: dict[int, int] = defaultdict(int)

    for _, src_sym_id, tgt_sym_id, kind, confidence in edge_rows:
        src_sym = symbols_by_id.get(src_sym_id)
        tgt_sym = symbols_by_id.get(tgt_sym_id)
        if not src_sym or not tgt_sym:
            continue
        if src_sym.file_id == tgt_sym.file_id:
            continue
        pair = (src_sym.file_id, tgt_sym.file_id)
        bucket = agg.get(pair)
        if bucket is None:
            bucket = {
                "kinds": set(),
                "weight": 0,
                "confidences": [],
                "samples": [],
            }
            agg[pair] = bucket
            out_deg[src_sym.file_id] += 1
            in_deg[tgt_sym.file_id] += 1
        bucket["kinds"].add(kind)
        bucket["weight"] += 1
        if confidence is not None:
            bucket["confidences"].append(confidence)
        if len(bucket["samples"]) < 5:
            bucket["samples"].append(
                GraphEdgeSample(
                    source_name=src_sym.qualname or src_sym.name,
                    target_name=tgt_sym.qualname or tgt_sym.name,
                    kind=kind,
                )
            )

    neighbor_files: set[int] = set()
    if focus_file_id is not None:
        neighbor_files.add(focus_file_id)
        for src_fid, tgt_fid in agg:
            if src_fid == focus_file_id:
                neighbor_files.add(tgt_fid)
            elif tgt_fid == focus_file_id:
                neighbor_files.add(src_fid)

    ranked_files = sorted(
        files,
        key=lambda f: (
            1 if f.id in neighbor_files else 0,
            1 if (in_deg[f.id] + out_deg[f.id]) > 0 else 0,
            in_deg[f.id] + out_deg[f.id],
            symbol_counts_by_file.get(f.id, 0),
            -f.id,
        ),
        reverse=True,
    )[:limit]
    selected_ids = {f.id for f in ranked_files}

    degrees = [in_deg[f.id] + out_deg[f.id] for f in ranked_files if (in_deg[f.id] + out_deg[f.id]) > 0]
    hotspot_threshold = max(3, sorted(degrees)[max(0, int(len(degrees) * 0.75) - 1)]) if degrees else 999

    nodes: list[GraphNode] = []
    for f in ranked_files:
        total_deg = in_deg[f.id] + out_deg[f.id]
        sym_count = symbol_counts_by_file.get(f.id, 0)
        is_hotspot = total_deg >= hotspot_threshold and in_deg[f.id] >= 2
        posix = PurePosixPath(f.path)
        label = posix.name or f.path
        parent = str(posix.parent)
        dir_label = "" if parent in ("", ".") else parent
        subtitle = f"{sym_count} symbols"
        if is_hotspot:
            subtitle += " · hotspot"
        elif dir_label:
            subtitle = f"{dir_label} · {sym_count} symbols"
        nodes.append(
            GraphNode(
                id=f"file:{f.id}",
                level="file",
                label=label,
                subtitle=subtitle,
                file_id=f.id,
                file_path=f.path,
                kind="file",
                symbol_count=sym_count,
                in_degree=in_deg[f.id],
                out_degree=out_deg[f.id],
                is_hotspot=is_hotspot,
            )
        )

    edges: list[GraphEdge] = []
    for (src_fid, tgt_fid), bucket in sorted(agg.items()):
        if src_fid not in selected_ids or tgt_fid not in selected_ids:
            continue
        confs = bucket["confidences"]
        avg_conf = round(sum(confs) / len(confs), 3) if confs else None
        edges.append(
            GraphEdge(
                id=f"file:{src_fid}->{tgt_fid}",
                source=f"file:{src_fid}",
                target=f"file:{tgt_fid}",
                kinds=sorted(bucket["kinds"]),
                weight=bucket["weight"],
                confidence=avg_conf,
                samples=bucket["samples"],
            )
        )

    return RepositoryGraphResponse(
        repo_id=repo_id,
        level="file",
        file_id=focus_file_id,
        symbol_id=None,
        total_files=len(files),
        total_symbols=len(symbols_by_id),
        total_edges=len(agg),
        nodes=nodes,
        edges=edges,
    )


def _function_graph(
    *,
    repo_id: int,
    files_by_id: dict,
    symbols: list,
    symbols_by_id: dict,
    edge_rows: list,
    focus_file_id: int | None,
    focus_symbol_id: int | None,
    limit: int,
) -> RepositoryGraphResponse:
    in_deg: dict[int, int] = defaultdict(int)
    out_deg: dict[int, int] = defaultdict(int)
    connected_ids: set[int] = set()
    agg: dict[tuple[int, int], dict] = {}

    for _, src_id, tgt_id, kind, confidence in edge_rows:
        if src_id not in symbols_by_id or tgt_id not in symbols_by_id or src_id == tgt_id:
            continue
        connected_ids.add(src_id)
        connected_ids.add(tgt_id)
        pair = (src_id, tgt_id)
        bucket = agg.get(pair)
        if bucket is None:
            bucket = {"kinds": set(), "weight": 0, "confidences": [], "samples": []}
            agg[pair] = bucket
            out_deg[src_id] += 1
            in_deg[tgt_id] += 1
        bucket["kinds"].add(kind)
        bucket["weight"] += 1
        if confidence is not None:
            bucket["confidences"].append(confidence)
        if len(bucket["samples"]) < 3:
            src_sym = symbols_by_id[src_id]
            tgt_sym = symbols_by_id[tgt_id]
            bucket["samples"].append(
                GraphEdgeSample(
                    source_name=src_sym.qualname or src_sym.name,
                    target_name=tgt_sym.qualname or tgt_sym.name,
                    kind=kind,
                )
            )

    candidates = [
        sym for sym in symbols
        if sym.kind in _CALLABLE_KINDS or sym.id in connected_ids
    ]

    focus_neighbors: set[int] = set()
    if focus_symbol_id is not None and focus_symbol_id in symbols_by_id:
        focus_neighbors.add(focus_symbol_id)
        for src_id, tgt_id in agg:
            if src_id == focus_symbol_id:
                focus_neighbors.add(tgt_id)
            elif tgt_id == focus_symbol_id:
                focus_neighbors.add(src_id)
        candidates = [sym for sym in candidates if sym.id in focus_neighbors]
    elif focus_file_id is not None:
        in_file_ids = {sym.id for sym in candidates if sym.file_id == focus_file_id}
        focus_neighbors.update(in_file_ids)
        for src_id, tgt_id in agg:
            if src_id in in_file_ids:
                focus_neighbors.add(tgt_id)
            elif tgt_id in in_file_ids:
                focus_neighbors.add(src_id)
        candidates = [sym for sym in candidates if sym.id in focus_neighbors]

    kind_priority = {"endpoint": 4, "function": 3, "method": 2, "class": 1}
    ranked = sorted(
        candidates,
        key=lambda sym: (
            1 if sym.id == focus_symbol_id else 0,
            1 if (focus_file_id is not None and sym.file_id == focus_file_id) else 0,
            1 if (in_deg[sym.id] + out_deg[sym.id]) > 0 else 0,
            in_deg[sym.id] + out_deg[sym.id],
            kind_priority.get(sym.kind, 0),
            -sym.id,
        ),
        reverse=True,
    )[:limit]
    selected_ids = {sym.id for sym in ranked}

    nodes: list[GraphNode] = []
    for sym in ranked:
        file_rec = files_by_id.get(sym.file_id)
        file_path = file_rec.path if file_rec else ""
        short_file = PurePosixPath(file_path).name if file_path else ""
        is_hotspot = in_deg[sym.id] >= 3 or (in_deg[sym.id] + out_deg[sym.id]) >= 5
        subtitle = f"{short_file}:L{sym.start_line} · {sym.kind}" if short_file else sym.kind
        nodes.append(
            GraphNode(
                id=f"sym:{sym.id}",
                level="function",
                label=sym.qualname or sym.name,
                subtitle=subtitle,
                file_id=sym.file_id,
                file_path=file_path or None,
                symbol_id=sym.id,
                kind=sym.kind,
                start_line=sym.start_line,
                end_line=sym.end_line,
                symbol_count=1,
                in_degree=in_deg[sym.id],
                out_degree=out_deg[sym.id],
                is_hotspot=is_hotspot,
            )
        )

    edges: list[GraphEdge] = []
    for (src_id, tgt_id), bucket in sorted(agg.items()):
        if src_id not in selected_ids or tgt_id not in selected_ids:
            continue
        confs = bucket["confidences"]
        avg_conf = round(sum(confs) / len(confs), 3) if confs else None
        edges.append(
            GraphEdge(
                id=f"sym:{src_id}->{tgt_id}",
                source=f"sym:{src_id}",
                target=f"sym:{tgt_id}",
                kinds=sorted(bucket["kinds"]),
                weight=bucket["weight"],
                confidence=avg_conf,
                samples=bucket["samples"],
            )
        )

    return RepositoryGraphResponse(
        repo_id=repo_id,
        level="function",
        file_id=focus_file_id,
        symbol_id=focus_symbol_id,
        total_files=len(files_by_id),
        total_symbols=len(symbols),
        total_edges=len(agg),
        nodes=nodes,
        edges=edges,
    )


def build_repository_graph(
    session,
    repo_id: int,
    *,
    level: GraphLevel = "file",
    file_id: int | None = None,
    symbol_id: int | None = None,
    edge_kinds: tuple[EdgeKind, ...] | None = None,
    limit: int = 40,
) -> RepositoryGraphResponse:
    if session.get(RepositoryRecord, repo_id) is None:
        raise GraphRepositoryNotFoundError("Repository was not found")

    files = session.scalars(select(File).where(File.repository_id == repo_id)).all()
    files_by_id = {f.id: f for f in files}
    symbols = session.scalars(
        select(Symbol).join(File, Symbol.file_id == File.id).where(File.repository_id == repo_id)
    ).all()
    symbols_by_id = {s.id: s for s in symbols}
    symbol_counts_by_file: dict[int, int] = defaultdict(int)
    for sym in symbols:
        symbol_counts_by_file[sym.file_id] += 1

    allowed = tuple(get_args(EdgeKind))
    requested = edge_kinds if edge_kinds else allowed
    src_sym = aliased(Symbol)
    tgt_sym = aliased(Symbol)
    src_file = aliased(File)
    tgt_file = aliased(File)

    edge_rows = session.execute(
        select(Edge.id, Edge.source_symbol_id, Edge.target_symbol_id, Edge.kind, Edge.confidence)
        .join(src_sym, src_sym.id == Edge.source_symbol_id)
        .join(tgt_sym, tgt_sym.id == Edge.target_symbol_id)
        .join(src_file, src_file.id == src_sym.file_id)
        .join(tgt_file, tgt_file.id == tgt_sym.file_id)
        .where(
            src_file.repository_id == repo_id,
            tgt_file.repository_id == repo_id,
            Edge.kind.in_(requested),
        )
        .order_by(Edge.id)
    ).all()

    if level == "function":
        return _function_graph(
            repo_id=repo_id,
            files_by_id=files_by_id,
            symbols=symbols,
            symbols_by_id=symbols_by_id,
            edge_rows=edge_rows,
            focus_file_id=file_id,
            focus_symbol_id=symbol_id,
            limit=limit,
        )

    return _file_graph(
        repo_id=repo_id,
        files=files,
        symbols_by_id=symbols_by_id,
        symbol_counts_by_file=symbol_counts_by_file,
        edge_rows=edge_rows,
        focus_file_id=file_id,
        limit=limit,
    )
