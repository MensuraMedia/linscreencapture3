"""Centre stage: empty-state placeholder now, the document canvas from Phase 4."""
from __future__ import annotations
import cairo
from gi.repository import Gdk, GLib, Gtk, Graphene

from ..services import icon_loader
from ..app.view_state import ViewState
from ..model.captures_index import CapturesIndex
from .library_page import LibraryPage


def _kind(text: str) -> Gtk.Label:
    l = Gtk.Label(label=text)
    l.add_css_class("kind")
    return l


class Stage(Gtk.Overlay):
    def __init__(self, state: ViewState, captures: CapturesIndex, tags=None):
        super().__init__(hexpand=True, vexpand=True)
        self.state = state
        self.add_css_class("stage")
        self.pages = Gtk.Stack(hexpand=True, vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.pages.add_named(self._build_empty(), "empty")
        self.library = LibraryPage(captures, tags)
        self.pages.add_named(self.library, "library")
        # canvas page: the document, scaled by ViewState.zoom, centred in a scrolled viewport
        self.document = None
        self._composite = None
        self.on_change: list = []   # callbacks when the composite or document changes (navigator)
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.FILL, valign=Gtk.Align.FILL, hexpand=True, vexpand=True,
                                      focusable=True, can_focus=True)
        self.canvas.set_draw_func(self._draw_canvas)
        self.scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=self.canvas)
        self.pages.add_named(self.scroller, "canvas")
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._scroll)
        self.scroller.add_controller(scroll)
        self.on_click_outside = None          # set by the editor: a click on the empty stage drops the tool
        # middle-button drag pans the view wherever the pointer is (the scroller never moves, so plain deltas work)
        pan = Gtk.GestureDrag()
        pan.set_button(2)
        pan.connect("drag-begin", self._pan_begin)
        pan.connect("drag-update", self._pan_update)
        self.scroller.add_controller(pan)
        outside = Gtk.GestureClick()
        outside.set_button(1)
        outside.connect("released", self._stage_click)
        self.scroller.add_controller(outside)
        self.pages.set_visible_child_name("empty")
        self.set_child(self.pages)

        self.hud = Gtk.Label(label="—", halign=Gtk.Align.START, valign=Gtk.Align.END,
                             margin_start=16, margin_bottom=16)
        self.hud.add_css_class("hud")
        self.add_overlay(self.hud)
        # inline text editor for the Text and Callout tools, positioned over the canvas
        self.extra_draw = None
        self._text_fixed = Gtk.Fixed(can_target=False)
        self.add_overlay(self._text_fixed)
        self.text_entry = Gtk.Entry(visible=False, width_chars=18)
        self.text_entry.add_css_class("inline-text")
        self._text_fixed.put(self.text_entry, 0, 0)
        self._text_cb = (None, None)
        self.text_entry.connect("activate", self._text_activate)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._text_key)
        self.text_entry.add_controller(keys)
        state.connect("notify::zoom", self._update_hud)
        state.connect("notify::zoom", lambda *_: self._resize_canvas())
        state.connect("notify::library", self._library_changed)
        self._editor_page = "empty"

    def _build_empty(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        glyph = icon_loader.icon("camera", 48)
        glyph.add_css_class("empty-glyph")
        box.append(glyph)
        t = Gtk.Label(label="Press PrintScreen or click Capture")
        t.add_css_class("empty-title")
        box.append(t)
        s = Gtk.Label(label="Region · Window · Full screen · Delayed · Pin")
        s.add_css_class("empty-sub")
        box.append(s)
        keys = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, halign=Gtk.Align.CENTER, margin_top=6)
        for combo, what in (("Ctrl+N", "region"), ("Ctrl+Shift+N", "full screen"), ("Ctrl+V", "paste")):
            k = _kind(combo)
            if what != "region":
                k.set_margin_start(8)
            keys.append(k)
            w = Gtk.Label(label=what)
            w.add_css_class("empty-sub")
            keys.append(w)
        box.append(keys)
        return box

    def _update_hud(self, *_a) -> None:
        if self._composite is None:
            self.hud.set_label("—")
        else:
            self.hud.set_label(f"{round(self.state.zoom * 100):d}%")

    def _library_changed(self, *_a) -> None:
        if self.state.library:
            if self.pages.get_visible_child_name() != "library":
                self._editor_page = self.pages.get_visible_child_name()
            self.pages.set_visible_child_name("library")
            self.hud.set_visible(False)
        else:
            self.pages.set_visible_child_name(self._editor_page)
            self.hud.set_visible(True)

    # -- document ---------------------------------------------------------
    MARGIN = 40

    def set_document(self, doc) -> None:
        self.document = doc
        self._composite = doc.flatten() if doc is not None and not doc.empty else None
        self._editor_page = "canvas" if self._composite is not None else "empty"
        if not self.state.library:
            self.pages.set_visible_child_name(self._editor_page)
        self._resize_canvas()
        self._update_hud()
        self._notify()

    def refresh(self) -> None:
        """Re-composite after the document changed; resize the stage canvas whenever the page grew or shrank."""
        old_size = (self._composite.get_width(), self._composite.get_height()) if self._composite is not None else None
        if self.document is not None and not self.document.empty:
            self._composite = self.document.flatten()
        new_size = (self._composite.get_width(), self._composite.get_height()) if self._composite is not None else None
        if new_size != old_size:
            self._resize_canvas()
        else:
            self.canvas.queue_draw()
        self._notify()

    def _notify(self) -> None:
        for cb in list(self.on_change):
            cb()

    @property
    def composite(self):
        return self._composite

    def image_origin(self) -> tuple[float, float]:
        """Where the image's top-left sits inside the canvas widget (it is centred with a margin)."""
        if self._composite is None:
            return 0.0, 0.0
        z = self.state.zoom
        return ((self.canvas.get_width() - self._composite.get_width() * z) / 2,
                (self.canvas.get_height() - self._composite.get_height() * z) / 2)

    def fit_zoom(self) -> float:
        """Zoom that fits the document in the viewport (never above 1:1)."""
        if self._composite is None:
            return 1.0
        vw = max(1, self.scroller.get_width() - self.MARGIN)
        vh = max(1, self.scroller.get_height() - self.MARGIN)
        return max(0.1, min(1.0, vw / self._composite.get_width(), vh / self._composite.get_height()))

    def _resize_canvas(self) -> None:
        if self._composite is None:
            return
        z = self.state.zoom
        self.canvas.set_content_width(int(self._composite.get_width() * z) + self.MARGIN)
        self.canvas.set_content_height(int(self._composite.get_height() * z) + self.MARGIN)
        self.canvas.queue_draw()

    def _draw_canvas(self, _area, cr, w: int, h: int) -> None:
        if self._composite is None:
            return
        z = self.state.zoom
        iw, ih = self._composite.get_width() * z, self._composite.get_height() * z
        x, y = (w - iw) / 2, (h - ih) / 2
        cr.save()
        cr.rectangle(x, y, iw, ih)
        cr.clip()
        cr.set_source(self._checkerboard())        # shows through transparent pixels (clear PNGs, eraser)
        cr.paint()
        cr.translate(x, y)
        cr.scale(z, z)
        cr.set_source_surface(self._composite, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD if z < 1 else cairo.FILTER_NEAREST if z >= 4 else cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()
        if self.extra_draw is not None:
            self.extra_draw(cr, x, y, z)

    _checker = None

    @classmethod
    def _checkerboard(cls):
        """A muted 8 px checkerboard pattern (two greys close to the stage colour)."""
        if cls._checker is None:
            tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 16, 16)
            c = cairo.Context(tile)
            c.set_source_rgb(0x2c / 255, 0x30 / 255, 0x36 / 255); c.paint()
            c.set_source_rgb(0x3a / 255, 0x3f / 255, 0x47 / 255)
            c.rectangle(0, 0, 8, 8); c.rectangle(8, 8, 8, 8); c.fill()
            pat = cairo.SurfacePattern(tile)
            pat.set_extend(cairo.EXTEND_REPEAT)
            cls._checker = pat
        return cls._checker

    _stage_css = None

    def set_stage_colour(self, hx: str) -> None:
        """The workspace colour around the page ("" = the theme's ``@stage``)."""
        display = self.get_display()
        if Stage._stage_css is None:
            Stage._stage_css = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(display, Stage._stage_css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        Stage._stage_css.load_from_string(f".stage {{ background: {hx}; }}" if hx else "")
        self.stage_colour = hx

    # -- panning --------------------------------------------------------------
    def scroll_by(self, dx: float, dy: float, origin: tuple[float, float] | None = None) -> None:
        """Move the viewport by (dx, dy) px from ``origin`` (the adjustment values when a pan began)."""
        for adj, o, d in ((self.scroller.get_hadjustment(), origin[0] if origin else None, dx),
                          (self.scroller.get_vadjustment(), origin[1] if origin else None, dy)):
            base = adj.get_value() if o is None else o
            adj.set_value(max(adj.get_lower(), min(base + d, adj.get_upper() - adj.get_page_size())))

    def scroll_to_start(self) -> None:
        """Show the page's top-left corner once the canvas has its new size (after the next layout)."""
        def go():
            for adj in (self.scroller.get_hadjustment(), self.scroller.get_vadjustment()):
                adj.set_value(adj.get_lower())
            return False
        GLib.idle_add(go)

    def ensure_rect_visible(self, ix: float, iy: float, iw: float, ih: float, pad: float = 16.0) -> None:
        """Scroll minimally so image rect ``(ix, iy, iw, ih)`` is visible inside the stage viewport."""
        if self._composite is None:
            return
        ox, oy = self.image_origin()
        z = self.state.zoom
        x0, y0 = ox + ix * z - pad, oy + iy * z - pad
        x1, y1 = ox + (ix + iw) * z + pad, oy + (iy + ih) * z + pad
        for adj, lo, hi in ((self.scroller.get_hadjustment(), x0, x1),
                            (self.scroller.get_vadjustment(), y0, y1)):
            page = adj.get_page_size()
            if page <= 0:
                continue
            val = adj.get_value()
            if hi > val + page:
                val = hi - page
            if lo < val:
                val = lo
            adj.set_value(max(adj.get_lower(), min(val, adj.get_upper() - page)))

    def pan_origin(self) -> tuple[float, float]:
        return self.scroller.get_hadjustment().get_value(), self.scroller.get_vadjustment().get_value()

    def _pan_begin(self, _g, _x, _y) -> None:
        self._pan_from = self.pan_origin()
        self.canvas.set_cursor(Gdk.Cursor.new_from_name("grabbing"))

    def _pan_update(self, _g, dx: float, dy: float) -> None:
        self.scroll_by(-dx, -dy, getattr(self, "_pan_from", None))

    def point_in_image(self, cx: float, cy: float) -> bool:
        """Is canvas point (cx, cy) over the image (not the margin around it)?"""
        if self._composite is None:
            return False
        ox, oy = self.image_origin()
        z = self.state.zoom
        return ox <= cx <= ox + self._composite.get_width() * z and oy <= cy <= oy + self._composite.get_height() * z

    def _stage_click(self, _g, _n: int, x: float, y: float) -> None:
        """A click on the empty stage (outside the image) is reported to the editor to drop the tool."""
        if self._composite is None or self.on_click_outside is None:
            return
        ok, pt = self.scroller.compute_point(self.canvas, Graphene.Point().init(x, y))
        if ok and self.point_in_image(pt.x, pt.y):
            return
        self.on_click_outside()

    @staticmethod
    def _rounded(cr, x, y, w, h, r) -> None:
        import math
        r = min(r, w / 2, h / 2)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def _scroll(self, controller, _dx: float, dy: float) -> bool:
        if controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            self.state.zoom_step(-1 if dy > 0 else +1)
            return True
        return False

    # -- inline text entry ---------------------------------------------------
    def show_text_entry(self, ix: float, iy: float, initial: str, on_commit, on_cancel) -> None:
        """Open the entry at image point (ix, iy); Enter commits, Escape cancels."""
        ox, oy = self.image_origin()
        z = self.state.zoom
        ok, pt = self.canvas.compute_point(self, Graphene.Point().init(ox + ix * z, oy + iy * z))
        px, py = (pt.x, pt.y) if ok else (ox + ix * z, oy + iy * z)
        self._text_cb = (on_commit, on_cancel)
        self._text_fixed.set_can_target(True)
        self._text_fixed.move(self.text_entry, max(0, px), max(0, py - 4))
        self.text_entry.set_text(initial)
        self.text_entry.set_visible(True)
        self.text_entry.grab_focus()
        self.text_entry.set_position(-1)

    def cancel_text_entry(self) -> None:
        if self.text_entry.get_visible():
            _c, cancel = self._text_cb
            self._hide_text_entry()
            if cancel:
                cancel()

    def commit_text_entry(self) -> None:
        self._text_activate(self.text_entry)

    def _hide_text_entry(self) -> None:
        self.text_entry.set_visible(False)
        self._text_fixed.set_can_target(False)
        self._text_cb = (None, None)
        self.canvas.grab_focus()

    def _text_activate(self, entry: Gtk.Entry) -> None:
        commit, _cancel = self._text_cb
        text = entry.get_text()
        self._hide_text_entry()
        if commit:
            commit(text)

    def _text_key(self, _c, keyval, _code, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.cancel_text_entry()
            return True
        return False
