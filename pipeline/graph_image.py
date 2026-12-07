"""Render a run's graph to PNG, offline, with PyMuPDF (already a dependency).

Input is the node/edge data written to graph.json. Layout is top-down by
longest path from __start__. Nodes inside a subgraph ("process_invoice:...")
are framed together; hashed nodes show their params class and hash;
conditional edges (the Send fan-out) are dashed. All styling comes from a
``GraphImageStyle`` passed in.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

type Color = tuple[float, float, float]


@dataclass(frozen=True)
class GraphImageStyle:
    font: str = "helv"
    bold_font: str = "hebo"
    ink: Color = (0.13, 0.15, 0.19)
    muted: Color = (0.42, 0.45, 0.5)
    edge: Color = (0.35, 0.38, 0.45)
    hashed_fill: Color = (0.9, 0.93, 1.0)
    hashed_line: Color = (0.33, 0.42, 0.85)
    plain_fill: Color = (0.97, 0.97, 0.98)
    plain_line: Color = (0.6, 0.63, 0.68)
    frame_line: Color = (0.55, 0.58, 0.65)
    frame_fill: Color = (0.985, 0.985, 0.99)
    background: Color = (1.0, 1.0, 1.0)
    row_height: float = 78
    gap_x: float = 28
    margin: float = 36
    min_width: float = 380
    name_size: float = 10
    sub_size: float = 7.5
    title_size: float = 11
    title_height: float = 26
    arrow_size: float = 7
    hash_chars: int = 8
    dpi: int = 144


def _layers(node_ids: list[str], edges: list[dict[str, Any]]) -> dict[str, int]:
    """Longest-path layering (the graph is a DAG)."""
    succ = defaultdict(list)
    indeg = {n: 0 for n in node_ids}
    for e in edges:
        succ[e["source"]].append(e["target"])
        indeg[e["target"]] = indeg.get(e["target"], 0) + 1
    layer = {n: 0 for n in node_ids}
    queue = [n for n in node_ids if indeg[n] == 0]
    while queue:
        n = queue.pop(0)
        for m in succ[n]:
            layer[m] = max(layer[m], layer[n] + 1)
            indeg[m] -= 1
            if indeg[m] == 0:
                queue.append(m)
    return layer


def _is_terminal(node: dict[str, Any]) -> bool:
    return node["name"] in ("__start__", "__end__")


def _label(node: dict[str, Any], style: GraphImageStyle) -> tuple[str, str | None]:
    if _is_terminal(node):
        return node["name"].strip("_").upper(), None
    params = node.get("params")
    sub = f"{params['class']} #{params['hash'][:style.hash_chars]}" if params else None
    return node["name"], sub


def _box_size(node: dict[str, Any], style: GraphImageStyle) -> tuple[float, float]:
    name, sub = _label(node, style)
    w = pymupdf.get_text_length(name, fontname=style.bold_font, fontsize=style.name_size)
    if sub:
        w = max(w, pymupdf.get_text_length(sub, fontname=style.font, fontsize=style.sub_size))
    return w + 28, (44 if sub else 30)


def _arrow(page, start, end, dashed: bool, style: GraphImageStyle) -> None:
    shape = page.new_shape()
    shape.draw_line(start, end)
    shape.finish(color=style.edge, width=1.1, dashes="[4 3] 0" if dashed else None)
    vx, vy = end[0] - start[0], end[1] - start[1]
    length = max((vx * vx + vy * vy) ** 0.5, 1e-6)
    ux, uy = vx / length, vy / length
    size, half = style.arrow_size, style.arrow_size * 0.55
    left = (end[0] - ux * size - uy * half, end[1] - uy * size + ux * half)
    right = (end[0] - ux * size + uy * half, end[1] - uy * size - ux * half)
    shape.draw_polyline([end, left, right, end])
    shape.finish(color=style.edge, fill=style.edge, width=0.5, closePath=True)
    shape.commit()


def render_graph_png(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    path: Path,
    *,
    style: GraphImageStyle,
    title: str | None = None,
) -> Path:
    ids = [n["id"] for n in nodes]
    by_id = {n["id"]: n for n in nodes}
    layer = _layers(ids, edges)
    rows: dict[int, list[str]] = defaultdict(list)
    for n in ids:
        rows[layer[n]].append(n)
    for row in rows.values():  # stable, readable order inside a row
        row.sort(key=lambda n: (n == "__end__", by_id[n]["name"]))

    sizes = {n: _box_size(by_id[n], style) for n in ids}
    row_widths = {r: sum(sizes[n][0] for n in row) + style.gap_x * (len(row) - 1) for r, row in rows.items()}
    title_h = style.title_height if title else 0
    width = max(max(row_widths.values()) + 2 * style.margin + 40, style.min_width)
    height = style.margin * 2 + title_h + style.row_height * (max(rows) + 1) - (style.row_height - 44)

    centers: dict[str, tuple[float, float]] = {}
    for r, row in rows.items():
        x = (width - row_widths[r]) / 2
        y = style.margin + title_h + r * style.row_height + 22
        for n in row:
            w, _ = sizes[n]
            centers[n] = (x + w / 2, y)
            x += w + style.gap_x

    def rect(n: str) -> pymupdf.Rect:
        (cx, cy), (w, h) = centers[n], sizes[n]
        return pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.draw_rect(page.rect, color=None, fill=style.background, width=0)

    if title:
        page.insert_text((style.margin, style.margin + 6), title,
                         fontname=style.bold_font, fontsize=style.title_size, color=style.ink)

    # Subgraph frames: ids like "process_invoice:parse"
    groups: dict[str, list[str]] = defaultdict(list)
    for n in ids:
        if ":" in n:
            groups[n.split(":", 1)[0]].append(n)
    for group, members in groups.items():
        frame = rect(members[0])
        for m in members[1:]:
            frame |= rect(m)
        frame = pymupdf.Rect(frame.x0 - 18, frame.y0 - 24, frame.x1 + 18, frame.y1 + 12)
        shape = page.new_shape()
        shape.draw_rect(frame, radius=0.06)
        shape.finish(color=style.frame_line, width=0.9, dashes="[2 2] 0", fill=style.frame_fill)
        shape.commit()
        page.insert_text((frame.x0 + 8, frame.y0 + 13), f"{group}  (one branch per PDF)",
                         fontname=style.font, fontsize=style.sub_size, color=style.muted)

    for e in edges:
        s, t = rect(e["source"]), rect(e["target"])
        start = ((s.x0 + s.x1) / 2, s.y1)
        end = ((t.x0 + t.x1) / 2, t.y0 - 1)
        _arrow(page, start, end, bool(e.get("conditional")), style)

    for n in ids:
        node = by_id[n]
        name, sub = _label(node, style)
        r = rect(n)
        terminal = _is_terminal(node)
        hashed = sub is not None
        page.draw_rect(
            r,
            color=style.hashed_line if hashed else style.plain_line,
            fill=style.background if terminal else (style.hashed_fill if hashed else style.plain_fill),
            width=1.2 if hashed else 0.9,
            radius=0.5 if terminal else 0.18,
        )
        name_w = pymupdf.get_text_length(name, fontname=style.bold_font, fontsize=style.name_size)
        cx, cy = centers[n]
        name_y = cy - 3 if sub else cy + 3.5
        page.insert_text((cx - name_w / 2, name_y), name, fontname=style.bold_font,
                         fontsize=style.name_size, color=style.muted if terminal else style.ink)
        if sub:
            sub_w = pymupdf.get_text_length(sub, fontname=style.font, fontsize=style.sub_size)
            page.insert_text((cx - sub_w / 2, cy + 11), sub, fontname=style.font,
                             fontsize=style.sub_size, color=style.muted)

    path.parent.mkdir(parents=True, exist_ok=True)
    page.get_pixmap(dpi=style.dpi).save(path)
    doc.close()
    return path
