"""Annotation model and Cairo drawing, ported from the 1.4 ``editor_tools.c``.

Pure Python: cairo, Pango (via GI, no GTK), numpy and Pillow only, so it runs headless.

Kinds: arrow, line, box, circle, text, pen, marker, eraser, step, callout, fill, blur, pixelate, image.
The eraser is a stroke that clears what lies beneath it (DEST_OUT), so erased pixels become transparent.
Coordinates are document pixels. ``draw(annotation, cr, target)`` paints one annotation onto a
cairo context whose target image surface is ``target`` (needed by blur and pixelate, which sample
what is already painted beneath them, exactly as 1.4 did).
"""
from __future__ import annotations
import math
from collections import OrderedDict
from dataclasses import dataclass, field, asdict, replace
from typing import Iterable

import cairo
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

KINDS = ("arrow", "line", "bezier", "box", "circle", "text", "pen", "marker", "eraser", "step", "callout", "fill", "blur", "pixelate", "image", "cutout",
         "bucket")
PICTURE_KINDS = ("image", "bucket")                # a surface drawn into the rect (a paste; a bucket fill's pixels)
AREA_SHAPES = ("box", "round", "points")          # the Area tool's three ways of marking a region
SHAPE_KINDS = ("arrow", "line", "bezier", "box", "circle")  # share the "Shapes" settings
REDACT_KINDS = ("blur", "pixelate")
STROKE_KINDS = ("line", "bezier", "pen", "marker", "eraser")
NAMES = {"arrow": "Arrow", "line": "Line", "bezier": "Bézier", "box": "Box", "circle": "Circle", "text": "Text", "pen": "Pen",
         "marker": "Marker", "eraser": "Eraser", "step": "Step", "callout": "Callout", "fill": "Fill", "blur": "Blur", "pixelate": "Pixelate", "image": "Image", "cutout": "Cutout", "bucket": "Bucket"}
# the layer label names the tool that made the layer ("BLUR", "PIXELATE"), never a category like "REDACT"
BADGE = {k: v.upper() for k, v in NAMES.items()}
SHADOW_KINDS = ("arrow", "line", "bezier", "box", "circle", "text", "pen", "marker", "step", "callout", "image")


# ---------------------------------------------------------------- colours
def parse_hex(hx: str) -> tuple[float, float, float]:
    hx = hx.strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if len(hx) != 6:
        raise ValueError(f"not a hex colour: {hx!r}")
    return tuple(int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def to_hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c * 255))) for c in (r, g, b))


# ---------------------------------------------------------------- data
@dataclass
class Style:
    colour: str = "#e5484d"
    width: float = 4.0
    shadow: bool = False
    shadow_intensity: float = 0.4
    fill: bool = False
    blur_block: int = 10          # pixelate block size, 2..64
    blur_radius: float = 6.0      # soft blur radius in px
    font_family: str = "Ubuntu"
    font_size: float = 18.0       # points
    bold: bool = True
    italic: bool = False
    opacity: float = 1.0          # whole-annotation alpha (the marker tool defaults to 0.4 in Settings)

    def copy(self) -> "Style":
        return replace(self)


@dataclass
class Annotation:
    kind: str
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    style: Style = field(default_factory=Style)
    text: str = ""
    points: list[tuple[float, float]] = field(default_factory=list)   # pen, marker
    number: int = 0                                                   # step
    shape: str = ""                                                   # cutout: box | round | points (see area_path)
    surface: object = field(default=None, repr=False, compare=False)  # image: a cairo surface drawn into the rect
    angle: float = 0.0                                                # image: degrees clockwise about the rect's centre

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown annotation kind {self.kind!r}")

    # -- geometry ---------------------------------------------------------
    @property
    def rect(self) -> tuple[float, float, float, float]:
        """Normalised (x, y, w, h)."""
        return normalised_rect(self.x1, self.y1, self.x2, self.y2)

    def move_by(self, dx: float, dy: float) -> None:
        self.x1 += dx; self.y1 += dy; self.x2 += dx; self.y2 += dy
        if self.points:
            self.points = [(x + dx, y + dy) for x, y in self.points]

    def bounding_box(self) -> tuple[float, float, float, float]:
        """(x, y, w, h) that fully contains the painted pixels, shadow included."""
        lw = self.style.width
        if self.kind in ("pen", "marker", "eraser", "cutout") and self.points:
            xs = [p[0] for p in self.points]; ys = [p[1] for p in self.points]
            x, y, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
            pad = (lw * 4 if self.kind == "marker" else lw) / 2 + 1
        elif self.kind == "bezier":
            x, y, w, h = bezier_bounds(self)
            pad = lw / 2 + 1
        elif self.kind == "arrow":
            x, y, w, h = self.rect
            pad = lw * 3.0 + 1
        elif self.kind == "step":
            r = step_radius(self.style)
            x, y, w, h, pad = self.x1 - r, self.y1 - r, 2 * r, 2 * r, 2
        elif self.kind == "callout":
            bx, by, bw, bh = callout_box(self)
            tx, ty = self.x2, self.y2
            x, y = min(bx, tx), min(by, ty)
            w, h, pad = max(bx + bw, tx) - x, max(by + bh, ty) - y, 2
        elif self.kind in PICTURE_KINDS:
            x, y, w, h = _aabb(image_corners(self)) if self.angle else self.rect
            pad = 0
        else:
            x, y, w, h = self.rect
            pad = lw / 2 + 1
        if self.style.shadow and self.kind in SHADOW_KINDS:
            pad += shadow_extent(self.style, self.kind)
        return x - pad, y - pad, w + 2 * pad, h + 2 * pad

    def contains(self, px: float, py: float) -> bool:
        if self.kind == "bezier":
            return bezier_distance(self, px, py) <= max(8.0, self.style.width / 2 + 4.0)
        if self.kind in PICTURE_KINDS and self.angle:          # the turned picture itself, not its upright bounding box
            lx, ly = to_local(self, px, py)
            x, y, w, h = self.rect
            return x <= lx <= x + w and y <= ly <= y + h
        x, y, w, h = self.bounding_box()
        return x <= px <= x + w and y <= py <= y + h

    # -- (de)serialisation ------------------------------------------------
    def to_dict(self) -> dict:
        """Plain data (the image surface of an ``image`` kind is not included; pass it to ``from_dict``)."""
        return {"kind": self.kind, "x1": self.x1, "y1": self.y1, "x2": self.x2, "y2": self.y2,
                "style": asdict(self.style), "text": self.text,
                "points": [list(p) for p in self.points], "number": self.number, "shape": self.shape,
                "angle": self.angle}

    def copy(self) -> "Annotation":
        return Annotation.from_dict(self.to_dict(), surface=self.surface)

    @classmethod
    def from_dict(cls, d: dict, surface=None) -> "Annotation":
        d = dict(d)
        d.pop("surface", None)
        style = Style(**d.pop("style", {}))
        d["points"] = [tuple(p) for p in d.get("points", [])]
        return cls(style=style, surface=surface, **d)

    def transformed(self, mapper) -> dict:
        """Field changes that move this annotation through ``mapper(x, y) -> (x, y)``.

        An image layer keeps its picture upright in its own frame: a page rotation turns it (``angle``) about its
        mapped centre instead of stretching its rect. A flip (mirror) cannot be expressed that way and maps corners."""
        if self.kind in PICTURE_KINDS:
            ch = _image_transformed(self, mapper)
            if ch is not None:
                return ch
        x1, y1 = mapper(self.x1, self.y1)
        x2, y2 = mapper(self.x2, self.y2)
        ch = {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
        if self.points:
            ch["points"] = [tuple(mapper(x, y)) for x, y in self.points]
        return ch


# ---------------------------------------------------------------- geometry helpers
def _rotate(x: float, y: float, cx: float, cy: float, degrees: float) -> tuple[float, float]:
    """(x, y) turned ``degrees`` clockwise (screen coordinates, y down) about (cx, cy)."""
    r = math.radians(degrees)
    c, s = math.cos(r), math.sin(r)
    dx, dy = x - cx, y - cy
    return cx + dx * c - dy * s, cy + dx * s + dy * c


def image_centre(a: "Annotation") -> tuple[float, float]:
    x, y, w, h = a.rect
    return x + w / 2, y + h / 2


def to_local(a: "Annotation", px: float, py: float) -> tuple[float, float]:
    """A page point in the image layer's own upright frame (undoes its ``angle``)."""
    cx, cy = image_centre(a)
    return _rotate(px, py, cx, cy, -a.angle)


def to_page(a: "Annotation", lx: float, ly: float) -> tuple[float, float]:
    cx, cy = image_centre(a)
    return _rotate(lx, ly, cx, cy, a.angle)


def image_corners(a: "Annotation") -> list[tuple[float, float]]:
    """The four corners (nw, ne, se, sw) of an image layer on the page, its rotation applied."""
    x, y, w, h = a.rect
    return [to_page(a, px, py) for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]


def _aabb(points) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]; ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def normalise_angle(degrees: float) -> float:
    """-180 < angle <= 180, rounded to 0.01°."""
    d = math.fmod(degrees, 360.0)
    if d <= -180:
        d += 360
    elif d > 180:
        d -= 360
    return round(d, 2) + 0.0


def _image_transformed(a: "Annotation", mapper) -> dict | None:
    """Rotation / scale / translation of the page applied to an upright-framed image; None for a mirror."""
    cx, cy = image_centre(a)
    ncx, ncy = mapper(cx, cy)
    ex = [v - n for v, n in zip(mapper(cx + 1, cy), (ncx, ncy))]
    ey = [v - n for v, n in zip(mapper(cx, cy + 1), (ncx, ncy))]
    if ex[0] * ey[1] - ex[1] * ey[0] <= 0:
        return None
    _x, _y, w, h = a.rect
    nw, nh = w * math.hypot(*ex), h * math.hypot(*ey)
    return {"x1": ncx - nw / 2, "y1": ncy - nh / 2, "x2": ncx + nw / 2, "y2": ncy + nh / 2,
            "angle": normalise_angle(a.angle + math.degrees(math.atan2(ex[1], ex[0])))}


def normalised_rect(x1: float, y1: float, x2: float, y2: float) -> tuple[float, float, float, float]:
    return min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)


def snap45(x1: float, y1: float, x2: float, y2: float) -> tuple[float, float]:
    """Snap the end point so the segment lies on a multiple of 45 degrees (Shift-drag)."""
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length == 0:
        return x2, y2
    angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
    return x1 + length * math.cos(angle), y1 + length * math.sin(angle)


def bezier_default_controls(x1: float, y1: float, x2: float, y2: float, bow: float = 0.25) -> list[tuple[float, float]]:
    """Initial cubic control points bowed gently perpendicular to the chord so a newly dragged curve bends visibly."""
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [(x1, y1), (x2, y2)]
    # Perpendicular unit vector pointing visually "upward/leftward" relative to drag direction
    nx, ny = dy / length, -dx / length
    off = length * bow
    return [
        (x1 + dx / 3.0 + nx * off, y1 + dy / 3.0 + ny * off),
        (x1 + 2.0 * dx / 3.0 + nx * off, y1 + 2.0 * dy / 3.0 + ny * off),
    ]


def bezier_points(a: "Annotation") -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Return ``(start, cp1, cp2, end)`` for a cubic Bézier annotation."""
    p0 = (a.x1, a.y1)
    p3 = (a.x2, a.y2)
    if len(a.points) >= 2:
        return p0, a.points[0], a.points[1], p3
    c1, c2 = bezier_default_controls(a.x1, a.y1, a.x2, a.y2, bow=0.0)
    return p0, c1, c2, p3


def bezier_eval(p0: tuple[float, float], p1: tuple[float, float],
                p2: tuple[float, float], p3: tuple[float, float], t: float) -> tuple[float, float]:
    """Evaluate a cubic Bézier curve at ``t`` in ``[0, 1]``."""
    u = 1.0 - t
    b0 = u * u * u
    b1 = 3.0 * u * u * t
    b2 = 3.0 * u * t * t
    b3 = t * t * t
    return (b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0],
            b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1])


def _cubic_extrema(v0: float, v1: float, v2: float, v3: float) -> tuple[float, float]:
    """Exact minimum and maximum of a 1D cubic Bézier on ``t in [0, 1]``."""
    vals = [v0, v3]
    a = -v0 + 3.0 * v1 - 3.0 * v2 + v3
    b = 2.0 * (v0 - 2.0 * v1 + v2)
    c = v1 - v0
    roots: list[float] = []
    if abs(a) < 1e-9:
        if abs(b) > 1e-9:
            roots.append(-c / b)
    else:
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            sq = math.sqrt(disc)
            roots.append((-b - sq) / (2.0 * a))
            roots.append((-b + sq) / (2.0 * a))
    for t in roots:
        if 0.0 < t < 1.0:
            u = 1.0 - t
            vals.append(u * u * u * v0 + 3.0 * u * u * t * v1 + 3.0 * u * t * t * v2 + t * t * t * v3)
    return min(vals), max(vals)


def bezier_bounds(a: "Annotation") -> tuple[float, float, float, float]:
    """Tight analytical ``(x, y, w, h)`` bounding box of a cubic Bézier curve."""
    p0, p1, p2, p3 = bezier_points(a)
    x0, x1 = _cubic_extrema(p0[0], p1[0], p2[0], p3[0])
    y0, y1 = _cubic_extrema(p0[1], p1[1], p2[1], p3[1])
    return x0, y0, x1 - x0, y1 - y0


def _point_to_seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom < 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def bezier_distance(a: "Annotation", px: float, py: float, steps: int = 32) -> float:
    """Approximate shortest distance from ``(px, py)`` to a cubic Bézier curve."""
    p0, p1, p2, p3 = bezier_points(a)
    prev = p0
    best = float("inf")
    for i in range(1, steps + 1):
        cur = bezier_eval(p0, p1, p2, p3, i / steps)
        d = _point_to_seg_dist(px, py, prev[0], prev[1], cur[0], cur[1])
        if d < best:
            best = d
        prev = cur
    return best


def constrain_square(x1: float, y1: float, x2: float, y2: float) -> tuple[float, float]:
    """Constrain the end point so the box is a square / the ellipse a circle (Ctrl-drag)."""
    side = max(abs(x2 - x1), abs(y2 - y1))
    return x1 + math.copysign(side, x2 - x1 or 1), y1 + math.copysign(side, y2 - y1 or 1)


def step_radius(style: Style) -> float:
    return max(10.0, style.font_size * 0.75)


def callout_box(a: Annotation) -> tuple[float, float, float, float]:
    """The bubble rectangle of a callout: anchored at (x1, y1); text decides its size."""
    w, h = measure_text(a.text or " ", a.style)
    pad = 8.0
    return a.x1, a.y1, w + 2 * pad, h + 2 * pad


# ---------------------------------------------------------------- text
def _font(style: Style) -> Pango.FontDescription:
    desc = Pango.FontDescription()
    desc.set_family(style.font_family or "Sans")
    desc.set_size(int(style.font_size * Pango.SCALE))
    desc.set_weight(Pango.Weight.BOLD if style.bold else Pango.Weight.NORMAL)
    desc.set_style(Pango.Style.ITALIC if style.italic else Pango.Style.NORMAL)
    return desc


def _layout(cr: cairo.Context, text: str, style: Style) -> Pango.Layout:
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(_font(style))
    layout.set_text(text, -1)
    return layout


_measure_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)


def measure_text(text: str, style: Style) -> tuple[float, float]:
    """Logical (width, height) in px of ``text`` in ``style``'s font."""
    cr = cairo.Context(_measure_surface)
    layout = _layout(cr, text, style)
    _ink, logical = layout.get_extents()
    return logical.width / Pango.SCALE, logical.height / Pango.SCALE


# ---------------------------------------------------------------- drawing
def draw(a: Annotation, cr: cairo.Context, target: cairo.ImageSurface | None = None) -> None:
    """Paint ``a`` on ``cr``. ``target`` is the image surface beneath (for blur/pixelate)."""
    if a.kind in REDACT_KINDS:
        if target is not None:
            _draw_redaction(a, cr, target)
        return
    alpha = max(0.0, min(1.0, a.style.opacity))
    if alpha <= 0.0:
        return
    if a.kind == "eraser":
        _erase(a, cr, alpha)
        return
    if a.kind == "cutout":
        _cutout(a, cr, alpha)
        return
    cr.save()
    if alpha < 1.0:
        cr.push_group()          # shadow + shape composited once, so overlaps never double up
    _draw_shadow(a, cr)
    r, g, b = parse_hex(a.style.colour)
    cr.set_source_rgb(r, g, b)
    cr.set_line_width(a.style.width)
    _PAINTERS[a.kind](a, cr)
    if alpha < 1.0:
        cr.pop_group_to_source()
        cr.paint_with_alpha(alpha)
    cr.restore()


def _arrow_path(a: Annotation, cr: cairo.Context, extra: float = 0.0) -> bool:
    dx, dy = a.x2 - a.x1, a.y2 - a.y1
    length = math.hypot(dx, dy)
    if length < 2.0:
        return False
    angle = math.atan2(dy, dx)
    lw = a.style.width
    shaft_half = lw * 0.5 + extra * 0.5
    head_length, head_half = lw * 5.0, lw * 3.0
    if head_length > length * 0.6:
        head_length = length * 0.6
        head_half = head_length * 0.6
    sin_a, cos_a = math.sin(angle), math.cos(angle)
    tip_x, tip_y = a.x2, a.y2
    neck_x, neck_y = tip_x - head_length * cos_a, tip_y - head_length * sin_a
    tail_x, tail_y = a.x1, a.y1
    sx, sy = sin_a * shaft_half, cos_a * shaft_half
    hx, hy = sin_a * head_half, cos_a * head_half
    cr.move_to(neck_x - sx, neck_y + sy)
    cr.line_to(tail_x - sx, tail_y + sy)
    cr.arc(tail_x, tail_y, shaft_half, angle + math.pi / 2, angle - math.pi / 2)
    cr.line_to(neck_x + sx, neck_y - sy)
    cr.line_to(neck_x + hx, neck_y - hy)
    cr.line_to(tip_x, tip_y)
    cr.line_to(neck_x - hx, neck_y + hy)
    cr.close_path()
    return True


def _ellipse_path(a: Annotation, cr: cairo.Context) -> bool:
    x, y, w, h = a.rect
    if w <= 0 or h <= 0:
        return False
    cr.save()
    cr.translate(x + w / 2, y + h / 2)
    cr.scale(w / 2, h / 2)
    cr.arc(0, 0, 1, 0, 2 * math.pi)
    cr.restore()
    return True


def _stroke_points(a: Annotation, cr: cairo.Context) -> None:
    if len(a.points) == 1:
        x, y = a.points[0]
        cr.arc(x, y, cr.get_line_width() / 2, 0, 2 * math.pi)
        cr.fill()
        return
    cr.move_to(*a.points[0])
    for p in a.points[1:]:
        cr.line_to(*p)
    cr.stroke()


IMAGE_SHADOW_SIGMA, IMAGE_SHADOW_OFFSET = 6.0, 4.0   # a pasted image: close to the stage's own page shadow


def shadow_sigma(style: Style, kind: str = "") -> float:
    return IMAGE_SHADOW_SIGMA if kind == "image" else 1.5 + style.width * 0.35


def shadow_offset(style: Style, kind: str = "") -> float:
    return IMAGE_SHADOW_OFFSET if kind == "image" else 1.0 + style.width * 0.3


def shadow_extent(style: Style, kind: str = "") -> float:
    """How far the shadow can reach beyond the shape (offset plus blur tail)."""
    return shadow_offset(style, kind) + shadow_sigma(style, kind) * 3 + 1


_MAX_SHADOW_PIXELS = 4096 * 4096
_SHADOW_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_SHADOW_CACHE_SIZE = 24


def _shadow_origin(a: Annotation) -> tuple[float, float]:
    return a.points[0] if a.points else (a.x1, a.y1)


def _shadow_key(a: Annotation) -> tuple:
    """The silhouette's shape relative to the annotation's origin: a moved layer (or a moved copy, as the drag
    preview is) reuses its blurred shadow instead of blurring again on every motion event."""
    st = a.style
    ox, oy = _shadow_origin(a)

    def rel(x: float, y: float) -> tuple[float, float]:
        return round(x - ox, 2), round(y - oy, 2)

    return (a.kind, rel(a.x1, a.y1), rel(a.x2, a.y2), round(ox % 1, 2), round(oy % 1, 2), st.width, st.fill,
            a.text, st.font_family, st.font_size, st.bold, st.italic, a.number, tuple(rel(*q) for q in a.points),
            id(a.surface) if a.surface is not None else None, a.angle)


def _paint_silhouette(a: Annotation, cr: cairo.Context) -> None:
    """``a`` in opaque black: through its painter, or from its own alpha for an image."""
    if a.kind == "image":
        sw, sh = a.surface.get_width(), a.surface.get_height()
        if a.rect[2] >= 1 and a.rect[3] >= 1 and sw >= 1 and sh >= 1:
            cr.save()
            _image_frame(a, cr)
            cr.mask_surface(a.surface, 0, 0)
            cr.restore()
        return
    ghost = replace(a, style=replace(a.style, colour="#000000", opacity=1.0, shadow=False), surface=None)
    _PAINTERS[a.kind](ghost, cr)


def _shadow_surface(a: Annotation):
    """A Gaussian-blurred black silhouette of ``a`` (cached by shape) and its top-left in image px."""
    key = _shadow_key(a)
    ox, oy = _shadow_origin(a)
    hit = _SHADOW_CACHE.get(key)
    if hit is not None:
        _SHADOW_CACHE.move_to_end(key)
        out, rx, ry, _keep = hit
        return out, ox + rx, oy + ry
    st = a.style
    sigma = shadow_sigma(st, a.kind)
    pad = int(sigma * 3 + 2)
    if a.kind == "text":
        tw, th = measure_text(a.text, st)
        bx, by, bw, bh = a.x1 - 2, a.y1 - 2, tw + 4, th + 4
    else:
        bx, by, bw, bh = Annotation.bounding_box(replace(a, style=replace(st, shadow=False)))
    x0, y0 = int(math.floor(bx)) - pad, int(math.floor(by)) - pad
    w, h = int(math.ceil(bw)) + 2 * pad + 1, int(math.ceil(bh)) + 2 * pad + 1
    if w < 1 or h < 1 or w * h > _MAX_SHADOW_PIXELS:
        return None, 0, 0
    sil = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(sil)
    cr.translate(-x0, -y0)
    cr.set_source_rgb(0, 0, 0)
    cr.set_line_width(st.width)
    _paint_silhouette(a, cr)
    sil.flush()
    import numpy as np
    from PIL import Image, ImageFilter
    stride = sil.get_stride()
    alpha = np.ndarray((h, stride // 4, 4), dtype=np.uint8, buffer=sil.get_data())[:, :w, 3].copy()
    blurred = Image.fromarray(alpha, "L").filter(ImageFilter.GaussianBlur(sigma))
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    buf = np.ndarray((h, out.get_stride() // 4, 4), dtype=np.uint8, buffer=out.get_data())
    buf[:, :w, 3] = np.asarray(blurred, dtype=np.uint8)
    out.mark_dirty()
    _SHADOW_CACHE[key] = (out, x0 - ox, y0 - oy, a.surface)   # the surface is held so its id() stays unique
    while len(_SHADOW_CACHE) > _SHADOW_CACHE_SIZE:
        _SHADOW_CACHE.popitem(last=False)
    return out, x0, y0


def has_shadow(a: Annotation) -> bool:
    return a.style.shadow and a.style.shadow_intensity > 0 and a.kind in SHADOW_KINDS


def _draw_shadow(a: Annotation, cr: cairo.Context) -> None:
    """A soft Gaussian shadow under the shape (1.4 stacked three offset copies, which banded)."""
    if not has_shadow(a):
        return
    if a.kind in ("pen", "marker") and not a.points or a.kind == "text" and not a.text \
            or a.kind == "image" and a.surface is None:
        return
    surf, x0, y0 = _shadow_surface(a)
    if surf is None:
        return
    off = shadow_offset(a.style, a.kind)
    cr.save()
    cr.set_source_surface(surf, x0 + off, y0 + off)
    cr.paint_with_alpha(min(1.0, a.style.shadow_intensity * 0.85))
    cr.restore()


def _paint_arrow(a: Annotation, cr: cairo.Context) -> None:
    if _arrow_path(a, cr):
        cr.fill()


def _paint_line(a: Annotation, cr: cairo.Context) -> None:
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.move_to(a.x1, a.y1); cr.line_to(a.x2, a.y2); cr.stroke()


def _paint_bezier(a: Annotation, cr: cairo.Context) -> None:
    (x1, y1), (cx1, cy1), (cx2, cy2), (x2, y2) = bezier_points(a)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(x1, y1)
    cr.curve_to(cx1, cy1, cx2, cy2, x2, y2)
    cr.stroke()


def _paint_box(a: Annotation, cr: cairo.Context) -> None:
    cr.rectangle(*a.rect)
    if a.style.fill:
        cr.fill_preserve()
    cr.stroke()


def _paint_circle(a: Annotation, cr: cairo.Context) -> None:
    if _ellipse_path(a, cr):
        if a.style.fill:
            cr.fill_preserve()
        cr.stroke()


def _paint_text(a: Annotation, cr: cairo.Context) -> None:
    if not a.text:
        return
    layout = _layout(cr, a.text, a.style)
    _ink, logical = layout.get_extents()
    a.x2 = a.x1 + logical.width / Pango.SCALE     # keep bounds in step with the glyphs, as 1.4 did
    a.y2 = a.y1 + logical.height / Pango.SCALE
    cr.move_to(a.x1, a.y1)
    PangoCairo.show_layout(cr, layout)


def _paint_pen(a: Annotation, cr: cairo.Context) -> None:
    if not a.points:
        return
    cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _stroke_points(a, cr)


def _erase(a: Annotation, cr: cairo.Context, alpha: float) -> None:
    """Clear the pixels under the stroke: DEST_OUT with the tool opacity as the erase strength."""
    if not a.points:
        return
    cr.save()
    cr.set_operator(cairo.OPERATOR_DEST_OUT)
    cr.set_source_rgba(0, 0, 0, alpha)
    cr.set_line_width(a.style.width)
    cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _stroke_points(a, cr)
    cr.restore()


def area_path(cr: cairo.Context, a: Annotation) -> bool:
    """Trace the region an Area annotation (``shape`` box | round | points) encloses; False if degenerate."""
    if a.shape == "points":
        if len(a.points) < 3:
            return False
        cr.new_sub_path()
        cr.move_to(*a.points[0])
        for p in a.points[1:]:
            cr.line_to(*p)
        cr.close_path()
        return True
    x, y, w, h = a.rect
    if w < 1 or h < 1:
        return False
    if a.shape == "round":
        return _ellipse_path(a, cr)
    cr.rectangle(x, y, w, h)
    return True


def _cutout(a: Annotation, cr: cairo.Context, alpha: float) -> None:
    """Clear the pixels inside the area: DEST_OUT with the opacity as the strength."""
    cr.save()
    cr.set_operator(cairo.OPERATOR_DEST_OUT)
    cr.set_source_rgba(0, 0, 0, alpha)
    if area_path(cr, a):
        cr.fill()
    cr.restore()


def _paint_cutout_ghost(a: Annotation, cr: cairo.Context) -> None:
    cr.save()
    cr.set_source_rgba(1, 1, 1, 0.45)
    if area_path(cr, a):
        cr.fill()
    cr.restore()


def _paint_eraser_ghost(a: Annotation, cr: cairo.Context) -> None:
    """How an eraser stroke is shown where it cannot clear (previews, thumbnails): a translucent band."""
    if not a.points:
        return
    cr.save()
    cr.set_source_rgba(1, 1, 1, 0.55)
    cr.set_line_width(a.style.width)
    cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _stroke_points(a, cr)
    cr.restore()


def _paint_marker(a: Annotation, cr: cairo.Context) -> None:
    if not a.points:
        return
    cr.set_line_width(a.style.width * 4)
    cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _stroke_points(a, cr)


def _paint_step(a: Annotation, cr: cairo.Context) -> None:
    rad = step_radius(a.style)
    cr.save()
    cr.translate(1.5, 1.5); cr.set_source_rgba(0, 0, 0, 0.35)
    cr.arc(a.x1, a.y1, rad, 0, 2 * math.pi); cr.fill()
    cr.restore()
    cr.arc(a.x1, a.y1, rad, 0, 2 * math.pi); cr.fill()
    st = replace(a.style, bold=True, font_size=max(9.0, rad * 0.95))
    layout = _layout(cr, str(a.number or 1), st)
    _ink, logical = layout.get_extents()
    w, h = logical.width / Pango.SCALE, logical.height / Pango.SCALE
    cr.set_source_rgb(1, 1, 1)
    cr.move_to(a.x1 - w / 2, a.y1 - h / 2)
    PangoCairo.show_layout(cr, layout)


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _paint_callout(a: Annotation, cr: cairo.Context) -> None:
    x, y, w, h = callout_box(a)
    tx, ty = a.x2, a.y2                       # the tail points at the target
    cr.save()
    cr.translate(1.5, 2.0); cr.set_source_rgba(0, 0, 0, 0.3)
    _rounded_rect(cr, x, y, w, h, 6); cr.fill()
    cr.restore()
    # tail: a triangle from the nearest bubble edge to the target point
    cx, cy = x + w / 2, y + h / 2
    base = 10.0
    if abs(tx - cx) > abs(ty - cy):
        ex = x + w if tx > cx else x
        cr.move_to(ex, max(y + 4, min(y + h - 4, ty - base))); cr.line_to(tx, ty)
        cr.line_to(ex, max(y + 4, min(y + h - 4, ty + base)))
    else:
        ey = y + h if ty > cy else y
        cr.move_to(max(x + 4, min(x + w - 4, tx - base)), ey); cr.line_to(tx, ty)
        cr.line_to(max(x + 4, min(x + w - 4, tx + base)), ey)
    cr.close_path(); cr.fill()
    _rounded_rect(cr, x, y, w, h, 6); cr.fill()
    cr.set_source_rgb(1, 1, 1)
    cr.move_to(x + 8, y + 8)
    PangoCairo.show_layout(cr, _layout(cr, a.text or " ", a.style))


def _paint_fill(a: Annotation, cr: cairo.Context) -> None:
    cr.rectangle(*a.rect); cr.fill()


def _image_frame(a: Annotation, cr: cairo.Context) -> None:
    """Map the image surface's own pixels onto its (turned) rect on the page."""
    x, y, w, h = a.rect
    if a.angle:
        cx, cy = x + w / 2, y + h / 2
        cr.translate(cx, cy)
        cr.rotate(math.radians(a.angle))
        cr.translate(-w / 2, -h / 2)
    else:
        cr.translate(x, y)
    cr.scale(w / a.surface.get_width(), h / a.surface.get_height())


def _paint_image(a: Annotation, cr: cairo.Context) -> None:
    if a.surface is None:
        return
    _x, _y, w, h = a.rect
    sw, sh = a.surface.get_width(), a.surface.get_height()
    if w < 1 or h < 1 or sw < 1 or sh < 1:
        return
    cr.save()
    _image_frame(a, cr)
    cr.set_source_surface(a.surface, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_GOOD)
    cr.paint()
    cr.restore()


_PAINTERS = {"arrow": _paint_arrow, "line": _paint_line, "bezier": _paint_bezier, "box": _paint_box, "circle": _paint_circle,
             "text": _paint_text, "pen": _paint_pen, "marker": _paint_marker, "eraser": _paint_eraser_ghost, "step": _paint_step,
             "callout": _paint_callout, "fill": _paint_fill, "image": _paint_image, "cutout": _paint_cutout_ghost,
             "bucket": _paint_image}


# ---------------------------------------------------------------- redaction (pixel ops on the target)
def _clamped_region(a: Annotation, target: cairo.ImageSurface) -> tuple[int, int, int, int] | None:
    x, y, w, h = a.rect
    bx, by = max(0, int(x)), max(0, int(y))
    bw, bh = min(int(w), target.get_width() - bx), min(int(h), target.get_height() - by)
    if bw < 2 or bh < 2:
        return None
    return bx, by, bw, bh


def _draw_redaction(a: Annotation, cr: cairo.Context, target: cairo.ImageSurface) -> None:
    import numpy as np
    region = _clamped_region(a, target)
    if region is None:
        return
    bx, by, bw, bh = region
    target.flush()
    stride = target.get_stride()
    buf = np.ndarray((target.get_height(), stride // 4, 4), dtype=np.uint8, buffer=target.get_data())
    sub = buf[by:by + bh, bx:bx + bw, :]
    if a.kind == "pixelate":
        block = max(2, int(a.style.blur_block))
        for row in range(0, bh, block):
            for col in range(0, bw, block):
                cell = sub[row:row + block, col:col + block, :]
                cell[:, :, :3] = cell[:, :, :3].reshape(-1, 3).mean(axis=0).astype(np.uint8)
    else:
        from PIL import Image, ImageFilter
        img = Image.frombuffer("RGBA", (bw, bh), sub.tobytes(), "raw", "BGRa", 0, 1)
        img = img.filter(ImageFilter.GaussianBlur(max(0.5, a.style.blur_radius)))
        out = np.frombuffer(img.convert("RGBA").tobytes(), dtype=np.uint8).reshape(bh, bw, 4)
        sub[:, :, 0] = out[:, :, 2]; sub[:, :, 1] = out[:, :, 1]; sub[:, :, 2] = out[:, :, 0]
    target.mark_dirty_rectangle(bx, by, bw, bh)


def renumber_steps(annotations: Iterable[Annotation]) -> None:
    n = 1
    for a in annotations:
        if a.kind == "step":
            a.number = n
            n += 1
