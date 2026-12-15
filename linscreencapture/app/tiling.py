"""Tile several images on one page (Library → Combine). Pure geometry, no GTK.

Supports layout presets (Auto grid, Row, Column, 2 Columns, 3 Columns, Left Hero, Top Hero), configurable gap/margin,
optional proportional size matching so mixed-size captures align edge-to-edge, and pure-Python reordering / drop-target
helpers for the interactive Combine organizer dialog.

In the default 1:1 mode (``match_size=False``), every column is as wide as its widest image, every row as tall as its
tallest, each image sits centred in its cell at 1:1, and cells are ``gap`` px apart with ``margin`` around the whole.
``tile()`` and ``columns_for()`` remain backwards-compatible entry points for the default Auto grid.
"""
from __future__ import annotations
import math
import statistics
from typing import TypeVar

GAP = 10
MARGIN = 10
TARGET_ASPECT = 16 / 9

PRESETS: tuple[tuple[str, str, str], ...] = (
    ("auto", "Auto", "Best-fit grid, balanced towards 16:9"),
    ("row", "Row", "All images side by side in one horizontal row"),
    ("column", "Column", "All images stacked in one vertical column"),
    ("grid2", "2 Cols", "Two-column grid"),
    ("grid3", "3 Cols", "Three-column grid"),
    ("hero-left", "Left Hero", "First image on the left, the rest stacked evenly on the right"),
    ("hero-top", "Top Hero", "First image across the top, the rest lined up evenly below"),
)
PRESET_KEYS = tuple(k for k, _label, _tip in PRESETS)

SORT_MODES: tuple[tuple[str, str], ...] = (
    ("newest", "Newest first"),
    ("oldest", "Oldest first"),
    ("name-asc", "Name A → Z"),
    ("name-desc", "Name Z → A"),
    ("largest", "Largest first"),
    ("smallest", "Smallest first"),
)
SORT_KEYS = tuple(k for k, _label in SORT_MODES)

T = TypeVar("T")


def _median_int(values: list[int]) -> int:
    return max(1, round(statistics.median(values)))


def _grid(sizes: list[tuple[int, int]], cols: int, gap: int, margin: int):
    rows = math.ceil(len(sizes) / cols)
    col_w = [0] * cols
    row_h = [0] * rows
    for n, (w, h) in enumerate(sizes):
        col_w[n % cols] = max(col_w[n % cols], w)
        row_h[n // cols] = max(row_h[n // cols], h)
    width = 2 * margin + sum(col_w) + gap * (cols - 1)
    height = 2 * margin + sum(row_h) + gap * (rows - 1)
    xs = [margin + sum(col_w[:c]) + gap * c for c in range(cols)]
    ys = [margin + sum(row_h[:r]) + gap * r for r in range(rows)]
    places = []
    for n, (w, h) in enumerate(sizes):
        c, r = n % cols, n // cols
        places.append((xs[c] + (col_w[c] - w) // 2, ys[r] + (row_h[r] - h) // 2))
    return width, height, places


def _grid_rects(sizes: list[tuple[int, int]], cols: int, gap: int, margin: int,
                match_size: bool = False) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    n = len(sizes)
    cols = max(1, min(cols, n))
    if not match_size:
        w, h, places = _grid(sizes, cols, gap, margin)
        return w, h, [(x, y, sw, sh) for (x, y), (sw, sh) in zip(places, sizes)]

    rows = math.ceil(n / cols)
    if rows == 1:
        # Single row: equalize heights so top & bottom edges line up flush
        target_h = _median_int([h for _w, h in sizes])
        scaled = [(max(1, round(w * target_h / max(1, h))), target_h) for w, h in sizes]
        w, h, places = _grid(scaled, cols, gap, margin)
        return w, h, [(x, y, sw, sh) for (x, y), (sw, sh) in zip(places, scaled)]
    if cols == 1:
        # Single column: equalize widths so left & right edges line up flush
        target_w = _median_int([w for w, _h in sizes])
        scaled = [(target_w, max(1, round(h * target_w / max(1, w)))) for w, h in sizes]
        w, h, places = _grid(scaled, 1, gap, margin)
        return w, h, [(x, y, sw, sh) for (x, y), (sw, sh) in zip(places, scaled)]

    # Multi-row grid: uniform cell box, each image fit proportionally and centred inside its cell
    cell_w = _median_int([w for w, _h in sizes])
    cell_h = _median_int([h for _w, h in sizes])
    width = 2 * margin + cols * cell_w + gap * (cols - 1)
    height = 2 * margin + rows * cell_h + gap * (rows - 1)
    rects: list[tuple[int, int, int, int]] = []
    for i, (w, h) in enumerate(sizes):
        c, r = i % cols, i // cols
        scale = min(cell_w / max(1, w), cell_h / max(1, h))
        sw = max(1, round(w * scale))
        sh = max(1, round(h * scale))
        cx = margin + c * (cell_w + gap)
        cy = margin + r * (cell_h + gap)
        rects.append((cx + (cell_w - sw) // 2, cy + (cell_h - sh) // 2, sw, sh))
    return width, height, rects


def _hero_left(sizes: list[tuple[int, int]], gap: int, margin: int,
               match_size: bool = False) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    if len(sizes) <= 2:
        return _grid_rects(sizes, len(sizes), gap, margin, match_size=match_size)
    hw, hh = sizes[0]
    rest = sizes[1:]
    if match_size:
        right_w = _median_int([w for w, _h in rest])
        r_scaled = [(right_w, max(1, round(h * right_w / max(1, w)))) for w, h in rest]
        right_h = sum(sh for _sw, sh in r_scaled) + gap * (len(r_scaled) - 1)
        hero_h = right_h
        hero_w = max(1, round(hw * hero_h / max(1, hh)))
    else:
        hero_w, hero_h = hw, hh
        r_scaled = list(rest)
        right_w = max(sw for sw, _sh in r_scaled)
        right_h = sum(sh for _sw, sh in r_scaled) + gap * (len(r_scaled) - 1)

    content_h = max(hero_h, right_h)
    width = 2 * margin + hero_w + gap + right_w
    height = 2 * margin + content_h
    rects: list[tuple[int, int, int, int]] = [
        (margin, margin + (content_h - hero_h) // 2, hero_w, hero_h),
    ]
    rx = margin + hero_w + gap
    ry = margin + (content_h - right_h) // 2
    for sw, sh in r_scaled:
        rects.append((rx + (right_w - sw) // 2, ry, sw, sh))
        ry += sh + gap
    return width, height, rects


def _hero_top(sizes: list[tuple[int, int]], gap: int, margin: int,
              match_size: bool = False) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    if len(sizes) <= 2:
        return _grid_rects(sizes, 1, gap, margin, match_size=match_size)
    hw, hh = sizes[0]
    rest = sizes[1:]
    if match_size:
        bot_h = _median_int([h for _w, h in rest])
        b_scaled = [(max(1, round(w * bot_h / max(1, h))), bot_h) for w, h in rest]
        bot_w = sum(sw for sw, _sh in b_scaled) + gap * (len(b_scaled) - 1)
        hero_w = bot_w
        hero_h = max(1, round(hh * hero_w / max(1, hw)))
    else:
        hero_w, hero_h = hw, hh
        b_scaled = list(rest)
        bot_h = max(sh for _sw, sh in b_scaled)
        bot_w = sum(sw for sw, _sh in b_scaled) + gap * (len(b_scaled) - 1)

    content_w = max(hero_w, bot_w)
    width = 2 * margin + content_w
    height = 2 * margin + hero_h + gap + bot_h
    rects: list[tuple[int, int, int, int]] = [
        (margin + (content_w - hero_w) // 2, margin, hero_w, hero_h),
    ]
    bx = margin + (content_w - bot_w) // 2
    by = margin + hero_h + gap
    for sw, sh in b_scaled:
        rects.append((bx, by + (bot_h - sh) // 2, sw, sh))
        bx += sw + gap
    return width, height, rects


def _score(width: int, height: int, sizes, aspect: float) -> float:
    used = sum(w * h for w, h in sizes) or 1
    waste = width * height / used                       # 1.0 = no empty page at all
    shape = abs(math.log((width / height) / aspect))    # 0 = exactly the target shape
    return waste + 0.35 * shape


def columns_for(sizes: list[tuple[int, int]], gap: int = GAP, margin: int = MARGIN,
                aspect: float = TARGET_ASPECT) -> int:
    """The column count ``tile`` uses for ``sizes``."""
    n = len(sizes)
    if n <= 2:
        return max(1, n)                                 # one image alone, two side by side
    best, best_cols = None, 1
    for cols in range(1, n + 1):
        if cols > 1 and math.ceil(n / cols) == math.ceil(n / (cols - 1)):
            continue                                     # same row count as fewer columns: a ragged last row only
        w, h, _ = _grid(sizes, cols, gap, margin)
        s = _score(w, h, sizes, aspect)
        if best is None or s < best - 1e-9:
            best, best_cols = s, cols
    return best_cols


def layout(sizes: list[tuple[int, int]], preset: str = "auto", gap: int = GAP, margin: int = MARGIN,
           match_size: bool = False, aspect: float = TARGET_ASPECT) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    """Page size and ``[(x, y, w, h), …]`` for ``sizes`` arranged by ``preset``."""
    sizes = list(sizes)
    gap = max(0, int(gap))
    margin = max(0, int(margin))
    if not sizes:
        return 2 * margin, 2 * margin, []
    if len(sizes) == 1:
        w, h = sizes[0]
        return w + 2 * margin, h + 2 * margin, [(margin, margin, w, h)]

    if preset == "row":
        return _grid_rects(sizes, len(sizes), gap, margin, match_size=match_size)
    if preset == "column":
        return _grid_rects(sizes, 1, gap, margin, match_size=match_size)
    if preset == "grid2":
        return _grid_rects(sizes, min(2, len(sizes)), gap, margin, match_size=match_size)
    if preset == "grid3":
        return _grid_rects(sizes, min(3, len(sizes)), gap, margin, match_size=match_size)
    if preset == "hero-left":
        return _hero_left(sizes, gap, margin, match_size=match_size)
    if preset == "hero-top":
        return _hero_top(sizes, gap, margin, match_size=match_size)
    if preset == "auto":
        return _grid_rects(sizes, columns_for(sizes, gap, margin, aspect), gap, margin, match_size=match_size)
    raise ValueError(f"unknown combine preset: {preset!r}")


def tile(sizes: list[tuple[int, int]], gap: int = GAP, margin: int = MARGIN,
         aspect: float = TARGET_ASPECT) -> tuple[int, int, list[tuple[int, int]]]:
    """Page size and each image's top-left for ``sizes`` (w, h) in order: ``(width, height, [(x, y), …])``."""
    if not sizes:
        return 2 * margin, 2 * margin, []
    width, height, rects = layout(sizes, preset="auto", gap=gap, margin=margin, match_size=False, aspect=aspect)
    return width, height, [(x, y) for x, y, _w, _h in rects]


def reorder(items: list[T], src: int, dst: int) -> list[T]:
    """Return a new list with the item at ``src`` moved to ``dst`` (shifting neighbours in order)."""
    n = len(items)
    if n <= 1 or src < 0 or src >= n:
        return list(items)
    dst = max(0, min(n - 1, dst))
    if src == dst:
        return list(items)
    out = list(items)
    item = out.pop(src)
    out.insert(dst, item)
    return out


def drop_index(rects: list[tuple[int, int, int, int]], px: float, py: float) -> int:
    """Pick the slot index for a drop at page point ``(px, py)``: hit rect first, else nearest centre."""
    if not rects:
        return 0
    for i, (x, y, w, h) in enumerate(rects):
        if x <= px <= x + w and y <= py <= y + h:
            return i
    best_i, best_d = 0, float("inf")
    for i, (x, y, w, h) in enumerate(rects):
        dx = px - (x + w / 2.0)
        dy = py - (y + h / 2.0)
        d = dx * dx + dy * dy
        if d < best_d:
            best_d, best_i = d, i
    return best_i


def sort_items(items: list[T], mode: str, *, key_mtime, key_name, key_area=None) -> list[T]:
    """Return ``items`` sorted by ``mode`` (newest/oldest by capture time, name asc/desc, or area)."""
    if mode == "newest":
        return sorted(items, key=lambda it: (-float(key_mtime(it)), str(key_name(it)).lower()))
    if mode == "oldest":
        return sorted(items, key=lambda it: (float(key_mtime(it)), str(key_name(it)).lower()))
    if mode == "name-asc":
        return sorted(items, key=lambda it: (str(key_name(it)).lower(), -float(key_mtime(it))))
    if mode == "name-desc":
        return sorted(items, key=lambda it: str(key_name(it)).lower(), reverse=True)
    if mode == "largest" and key_area is not None:
        return sorted(items, key=lambda it: (-int(key_area(it)), -float(key_mtime(it))))
    if mode == "smallest" and key_area is not None:
        return sorted(items, key=lambda it: (int(key_area(it)), float(key_mtime(it))))
    raise ValueError(f"unknown sort mode: {mode!r}")

