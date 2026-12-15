"""Combine organizer dialog: arrange selected Library images with layout presets or freeform drag-and-drop.

Opened from Library → Combine (``win.library-combine``) when two or more images are selected. Shows scaled thumbnails
of the selected images in a live interactive preview canvas:

* Choose a layout preset (Auto, Row, Column, 2 Cols, 3 Cols, Left Hero, Top Hero), gap spacing and optional proportional
  size matching so mixed-size captures align flush edge-to-edge.
* Drag any thumbnail freely onto another slot to reorder the images; dropping immediately snaps every thumbnail back
  into crisp, even alignment. Also supports Left / Right arrow nudging, Reverse and Reset.
* Clicking Combine (or Enter) confirms and loads the combined multi-layer document into the Studio editor.
"""
from __future__ import annotations
from dataclasses import dataclass
import math
import os

import cairo
from gi.repository import Adw, Gdk, Gtk
from PIL import Image

from ..app.tiling import GAP, PRESETS, SORT_MODES, drop_index, layout, reorder, sort_items
from ..model.document import MAX_PAGE, surface_from_pil

THUMB_MAX = 360
CANVAS_PAD = 28
DRAG_THRESHOLD = 5.0
_SORT_OPTIONS = (("custom", "Custom order"),) + SORT_MODES


@dataclass
class _CombineItem:
    path: str
    name: str
    width: int
    height: int
    mtime: float
    thumb: cairo.ImageSurface | None


def _load_item(path: str, name: str | None = None, mtime: float | None = None) -> _CombineItem:
    label = name or os.path.basename(path)
    ts = float(mtime) if mtime is not None else (os.path.getmtime(path) if os.path.exists(path) else 0.0)
    with Image.open(path) as img:
        w, h = img.size
        thumb_img = img.copy()
    thumb_img.thumbnail((THUMB_MAX, THUMB_MAX), Image.Resampling.LANCZOS)
    return _CombineItem(path=path, name=label, width=w, height=h, mtime=ts, thumb=surface_from_pil(thumb_img))


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class CombineDialog(Adw.Dialog):
    """Interactive thumbnail organizer and layout chooser for Library → Combine."""

    def __init__(self, window, entries: list):
        super().__init__(title=f"Combine · {len(entries)} images", content_width=920, content_height=620)
        self.window = window
        self._items: list[_CombineItem] = []
        for entry in entries:
            path = entry.path if hasattr(entry, "path") else str(entry)
            name = entry.name if hasattr(entry, "name") else os.path.basename(path)
            mtime = entry.mtime if hasattr(entry, "mtime") else None
            self._items.append(_load_item(path, name, mtime))
        self._initial_order: list[_CombineItem] = list(self._items)

        self._preset: str = "auto"
        self._sort_mode: str = "custom"
        self._syncing_sort: bool = False
        self._gap: int = GAP
        self._match_size: bool = False
        self._page_w: int = 0
        self._page_h: int = 0
        self._rects: list[tuple[int, int, int, int]] = []
        self._scale: float = 1.0
        self._ox: float = 0.0
        self._oy: float = 0.0

        self._selected: int | None = 0 if self._items else None
        self._hover: int | None = None
        self._drag_src: int | None = None
        self._drag_dst: int | None = None
        self._drag_start: tuple[float, float] = (0.0, 0.0)
        self._drag_pos: tuple[float, float] = (0.0, 0.0)
        self._drag_grab_off: tuple[float, float] = (0.0, 0.0)
        self._dragging: bool = False

        # -- header bar -------------------------------------------------------
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        self.combine_btn = Gtk.Button(label="Combine")
        self.combine_btn.add_css_class("suggested-action")
        self.combine_btn.connect("clicked", lambda *_: self.apply())
        header.pack_start(cancel)
        header.pack_end(self.combine_btn)

        # -- preset, sort & option toolbar (two clean rows) -------------------
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bar.add_css_class("combine-bar")

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        preset_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
        self.preset_buttons: dict[str, Gtk.ToggleButton] = {}
        first_btn = None
        for key, label, tip in PRESETS:
            b = Gtk.ToggleButton(label=label, active=(key == self._preset), tooltip_text=tip)
            b.add_css_class("seg")
            b.set_focus_on_click(False)
            if first_btn is None:
                first_btn = b
            else:
                b.set_group(first_btn)
            b.connect("toggled", self._on_preset_toggled, key)
            preset_box.append(b)
            self.preset_buttons[key] = b
        row1.append(preset_box)
        row1.append(Gtk.Box(hexpand=True))

        # Sort control (ascending / descending by capture time, name, or size)
        sort_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        sort_lbl = Gtk.Label(label="Sort")
        sort_lbl.add_css_class("sublabel")
        self.sort_dropdown = Gtk.DropDown.new_from_strings([label for _k, label in _SORT_OPTIONS])
        self.sort_dropdown.set_valign(Gtk.Align.CENTER)
        self.sort_dropdown.set_tooltip_text("Sort thumbnails by capture date (newest/oldest), name, or pixel size")
        self.sort_dropdown.connect("notify::selected", self._on_sort_changed)
        sort_box.append(sort_lbl)
        sort_box.append(self.sort_dropdown)
        row1.append(sort_box)
        bar.append(row1)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

        # Gap control
        gap_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        gap_lbl = Gtk.Label(label="Gap")
        gap_lbl.add_css_class("sublabel")
        self.gap_spin = Gtk.SpinButton.new_with_range(0, 100, 2)
        self.gap_spin.set_value(self._gap)
        self.gap_spin.set_width_chars(3)
        self.gap_spin.set_tooltip_text("Spacing between images and around the page border (px)")
        self.gap_spin.add_css_class("compact")
        self.gap_spin.connect("value-changed", self._on_gap_changed)
        gap_box.append(gap_lbl)
        gap_box.append(self.gap_spin)
        row2.append(gap_box)

        # Match size switch
        match_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        match_lbl = Gtk.Label(label="Match size")
        match_lbl.add_css_class("sublabel")
        self.match_switch = Gtk.Switch(
            active=False,
            valign=Gtk.Align.CENTER,
            tooltip_text="Scale images proportionally so rows, columns and edges line up flush",
        )
        self.match_switch.set_focus_on_click(False)
        self.match_switch.connect("notify::active", self._on_match_changed)
        match_box.append(match_lbl)
        match_box.append(self.match_switch)
        row2.append(match_box)

        row2.append(Gtk.Box(hexpand=True))

        # Order controls (move earlier / later / reverse / reset)
        order_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2, valign=Gtk.Align.CENTER)
        self.move_prev_btn = Gtk.Button(
            icon_name="lsc-caret-left-symbolic",
            tooltip_text="Move selected image earlier (Left arrow)",
        )
        self.move_prev_btn.add_css_class("rail-btn")
        self.move_prev_btn.add_css_class("small")
        self.move_prev_btn.set_focus_on_click(False)
        self.move_prev_btn.connect("clicked", lambda *_: self._nudge(-1))

        self.move_next_btn = Gtk.Button(
            icon_name="lsc-caret-right-symbolic",
            tooltip_text="Move selected image later (Right arrow)",
        )
        self.move_next_btn.add_css_class("rail-btn")
        self.move_next_btn.add_css_class("small")
        self.move_next_btn.set_focus_on_click(False)
        self.move_next_btn.connect("clicked", lambda *_: self._nudge(+1))

        self.reverse_btn = Gtk.Button(
            icon_name="lsc-arrows-horizontal-symbolic",
            tooltip_text="Reverse image order",
        )
        self.reverse_btn.add_css_class("rail-btn")
        self.reverse_btn.add_css_class("small")
        self.reverse_btn.set_focus_on_click(False)
        self.reverse_btn.connect("clicked", lambda *_: self.reverse_order())

        self.reset_btn = Gtk.Button(
            icon_name="lsc-arrow-counter-clockwise-symbolic",
            tooltip_text="Restore original order",
        )
        self.reset_btn.add_css_class("rail-btn")
        self.reset_btn.add_css_class("small")
        self.reset_btn.set_focus_on_click(False)
        self.reset_btn.connect("clicked", lambda *_: self.reset_order())

        for btn in (self.move_prev_btn, self.move_next_btn, self.reverse_btn, self.reset_btn):
            order_box.append(btn)
        row2.append(order_box)
        bar.append(row2)

        # -- interactive preview canvas ---------------------------------------
        self.canvas = Gtk.DrawingArea(hexpand=True, vexpand=True, focusable=True, can_focus=True)
        self.canvas.add_css_class("combine-canvas")
        self.canvas.set_draw_func(self._draw)

        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.canvas.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.canvas.add_controller(motion)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.canvas.add_controller(keys)

        # -- bottom status bar ------------------------------------------------
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.add_css_class("combine-footer")
        hint = Gtk.Label(
            label="Drag thumbnails freely to reorder · images snap into even alignment",
            xalign=0.0,
            hexpand=True,
        )
        hint.add_css_class("sublabel")
        self.status_label = Gtk.Label(label="", xalign=1.0)
        self.status_label.add_css_class("mono")
        self.status_label.add_css_class("sublabel")
        footer.append(hint)
        footer.append(self.status_label)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        body.append(bar)
        body.append(self.canvas)
        body.append(footer)

        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.combine_btn)

        self._recompute()

    # -- public state & helpers (used by UI and tests) ------------------------
    @property
    def preset(self) -> str:
        return self._preset

    def set_preset(self, preset: str) -> None:
        btn = self.preset_buttons.get(preset)
        if btn is not None:
            btn.set_active(True)
        else:
            self._preset = preset
            self._recompute()

    @property
    def gap(self) -> int:
        return self._gap

    @property
    def match_size(self) -> bool:
        return self._match_size

    @property
    def ordered_paths(self) -> list[str]:
        return [item.path for item in self._items]

    @property
    def layout_result(self) -> tuple[int, int, list[tuple[int, int, int, int]]]:
        return self._page_w, self._page_h, list(self._rects)

    @property
    def sort_mode(self) -> str:
        return self._sort_mode

    def _set_sort_dropdown(self, mode: str) -> None:
        keys = [k for k, _label in _SORT_OPTIONS]
        if mode in keys:
            self._syncing_sort = True
            try:
                self.sort_dropdown.set_selected(keys.index(mode))
            finally:
                self._syncing_sort = False
        self._sort_mode = mode

    def sort_by(self, mode: str) -> None:
        """Sort thumbnails by capture date (newest/oldest), name, or pixel size and snap cleanly."""
        if mode == "custom":
            self._set_sort_dropdown("custom")
            return
        selected_item = self._items[self._selected] if (self._selected is not None and self._selected < len(self._items)) else None
        self._items = sort_items(
            self._items,
            mode,
            key_mtime=lambda it: it.mtime,
            key_name=lambda it: it.name,
            key_area=lambda it: it.width * it.height,
        )
        if selected_item is not None and selected_item in self._items:
            self._selected = self._items.index(selected_item)
        self._set_sort_dropdown(mode)
        self._recompute()

    def move_item(self, src: int, dst: int) -> bool:
        """Reorder thumbnail ``src`` to slot ``dst`` and snap all thumbnails into even alignment."""
        n = len(self._items)
        if src < 0 or src >= n:
            return False
        dst = max(0, min(n - 1, dst))
        if src == dst:
            return False
        self._items = reorder(self._items, src, dst)
        self._selected = dst
        self._set_sort_dropdown("custom")
        self._recompute()
        return True

    def reverse_order(self) -> None:
        self._items.reverse()
        if self._selected is not None:
            self._selected = len(self._items) - 1 - self._selected
        self._set_sort_dropdown("custom")
        self._recompute()

    def reset_order(self) -> None:
        self._items = list(self._initial_order)
        self._selected = 0 if self._items else None
        self._set_sort_dropdown("custom")
        self._recompute()

    def _nudge(self, delta: int) -> None:
        if self._selected is None:
            return
        self.move_item(self._selected, self._selected + delta)

    # -- signal handlers ------------------------------------------------------
    def _on_preset_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if btn.get_active():
            self._preset = key
            self._recompute()

    def _on_sort_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._syncing_sort:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(_SORT_OPTIONS):
            mode = _SORT_OPTIONS[idx][0]
            if mode != "custom":
                self.sort_by(mode)

    def _on_gap_changed(self, spin: Gtk.SpinButton) -> None:
        self._gap = int(spin.get_value())
        self._recompute()

    def _on_match_changed(self, switch: Gtk.Switch, _pspec) -> None:
        self._match_size = bool(switch.get_active())
        self._recompute()

    def _on_key(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval == Gdk.KEY_Left:
            self._nudge(-1)
            return True
        if keyval == Gdk.KEY_Right:
            self._nudge(+1)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.combine_btn.get_sensitive():
                self.apply()
            return True
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    # -- layout & coordinate mapping ------------------------------------------
    def _recompute(self) -> None:
        sizes = [(it.width, it.height) for it in self._items]
        self._page_w, self._page_h, self._rects = layout(
            sizes,
            preset=self._preset,
            gap=self._gap,
            margin=self._gap,
            match_size=self._match_size,
        )
        over = self._page_w > MAX_PAGE or self._page_h > MAX_PAGE
        self.combine_btn.set_sensitive(bool(self._items) and not over)
        if over:
            self.status_label.set_label(
                f"{self._page_w:,} × {self._page_h:,} px · exceeds {MAX_PAGE:,} px limit"
            )
            self.status_label.add_css_class("combine-over")
        else:
            self.status_label.set_label(
                f"{self._page_w:,} × {self._page_h:,} px · {len(self._items)} images · gap {self._gap} px"
            )
            self.status_label.remove_css_class("combine-over")
        self._sync_order_buttons()
        self.canvas.queue_draw()

    def _sync_order_buttons(self) -> None:
        n = len(self._items)
        sel = self._selected
        self.move_prev_btn.set_sensitive(sel is not None and sel > 0)
        self.move_next_btn.set_sensitive(sel is not None and sel < n - 1)
        self.reset_btn.set_sensitive(self._items != self._initial_order)

    def _update_viewport(self, cw: float, ch: float) -> None:
        avail_w = max(1.0, cw - 2 * CANVAS_PAD)
        avail_h = max(1.0, ch - 2 * CANVAS_PAD)
        pw = max(1, self._page_w)
        ph = max(1, self._page_h)
        self._scale = min(avail_w / pw, avail_h / ph)
        self._ox = (cw - pw * self._scale) / 2.0
        self._oy = (ch - ph * self._scale) / 2.0

    def _to_page(self, x: float, y: float) -> tuple[float, float]:
        s = self._scale or 1.0
        return (x - self._ox) / s, (y - self._oy) / s

    def _hit_slot(self, x: float, y: float) -> int | None:
        px, py = self._to_page(x, y)
        for i, (rx, ry, rw, rh) in enumerate(self._rects):
            if rx <= px <= rx + rw and ry <= py <= ry + rh:
                return i
        return None

    # -- pointer & freeform drag ----------------------------------------------
    def _set_cursor(self, name: str | None) -> None:
        self.canvas.set_cursor(Gdk.Cursor.new_from_name(name) if name else None)

    def _on_motion(self, _ctrl, x: float, y: float) -> None:
        if self._dragging:
            return
        hit = self._hit_slot(x, y)
        if hit != self._hover:
            self._hover = hit
            self._set_cursor("grab" if hit is not None else None)
            self.canvas.queue_draw()

    def _on_leave(self, _ctrl) -> None:
        if not self._dragging and self._hover is not None:
            self._hover = None
            self._set_cursor(None)
            self.canvas.queue_draw()

    def _drag_begin(self, _gesture, x: float, y: float) -> None:
        self.canvas.grab_focus()
        if self.canvas.get_width() > 0 and self.canvas.get_height() > 0:
            self._update_viewport(self.canvas.get_width(), self.canvas.get_height())
        hit = self._hit_slot(x, y)
        self._drag_src = hit
        self._drag_dst = hit
        self._drag_start = (x, y)
        self._drag_pos = (x, y)
        self._dragging = False
        if hit is not None:
            self._selected = hit
            rx, ry, rw, rh = self._rects[hit]
            cx = self._ox + (rx + rw / 2.0) * self._scale
            cy = self._oy + (ry + rh / 2.0) * self._scale
            self._drag_grab_off = (cx - x, cy - y)
            self._sync_order_buttons()
            self.canvas.queue_draw()

    def _drag_update(self, _gesture, dx: float, dy: float) -> None:
        if self._drag_src is None:
            return
        if not self._dragging and math.hypot(dx, dy) >= DRAG_THRESHOLD:
            self._dragging = True
            self._set_cursor("grabbing")
        if not self._dragging:
            return
        x = self._drag_start[0] + dx
        y = self._drag_start[1] + dy
        self._drag_pos = (x, y)
        # Drop target uses the dragged thumbnail's centre so dropping feels natural regardless of grab point
        px, py = self._to_page(x + self._drag_grab_off[0], y + self._drag_grab_off[1])
        self._drag_dst = drop_index(self._rects, px, py)
        self.canvas.queue_draw()

    def _drag_end(self, _gesture, _dx: float, _dy: float) -> None:
        src, dst, was_dragging = self._drag_src, self._drag_dst, self._dragging
        end_pos = self._drag_pos
        self._drag_src = None
        self._drag_dst = None
        self._dragging = False
        if was_dragging and src is not None and dst is not None and src != dst:
            self.move_item(src, dst)
        else:
            self.canvas.queue_draw()
        self._hover = self._hit_slot(*end_pos)
        self._set_cursor("grab" if self._hover is not None else None)

    # -- rendering ------------------------------------------------------------
    def _draw_checkerboard(self, cr: cairo.Context, x: float, y: float, w: float, h: float) -> None:
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.clip()
        cr.set_source_rgb(0.145, 0.160, 0.184)
        cr.paint()
        tile_sz = 12
        cr.set_source_rgb(0.185, 0.205, 0.235)
        cols = int(math.ceil(w / tile_sz))
        rows = int(math.ceil(h / tile_sz))
        for r in range(rows):
            for c in range(cols):
                if (r + c) % 2 == 0:
                    cr.rectangle(x + c * tile_sz, y + r * tile_sz, tile_sz, tile_sz)
        cr.fill()
        cr.restore()

    def _draw_thumb(self, cr: cairo.Context, idx: int, x: float, y: float, w: float, h: float,
                    *, alpha: float = 1.0, badge_text: str | None = None,
                    highlight: str = "", floating: bool = False) -> None:
        item = self._items[idx]
        cr.save()
        if floating:
            # Soft drop shadow under the dragged thumbnail
            _rounded_rect(cr, x + 4, y + 8, w, h, 4)
            cr.set_source_rgba(0, 0, 0, 0.45)
            cr.fill()

        _rounded_rect(cr, x, y, w, h, 4)
        cr.save()
        cr.clip()
        if item.thumb is not None:
            tw, th = item.thumb.get_width(), item.thumb.get_height()
            if tw > 0 and th > 0:
                cr.save()
                cr.translate(x, y)
                cr.scale(w / tw, h / th)
                cr.set_source_surface(item.thumb, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint_with_alpha(alpha)
                cr.restore()
        else:
            cr.set_source_rgba(0.22, 0.25, 0.29, alpha)
            cr.paint()

        if highlight == "target":
            cr.set_source_rgba(0.298, 0.616, 1.0, 0.22)
            cr.paint()
        cr.restore()

        # Frame border
        _rounded_rect(cr, x + 0.5, y + 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0), 4)
        if highlight in ("target", "floating"):
            cr.set_source_rgba(0.298, 0.616, 1.0, 0.98)
            cr.set_line_width(2.5)
        elif highlight == "selected":
            cr.set_source_rgba(0.298, 0.616, 1.0, 0.85)
            cr.set_line_width(2.0)
        elif highlight == "hover":
            cr.set_source_rgba(0.92, 0.94, 0.96, 0.65)
            cr.set_line_width(1.5)
        else:
            cr.set_source_rgba(0.23, 0.25, 0.29, 0.9)
            cr.set_line_width(1.0)
        cr.stroke()

        # Order badge in top-left corner
        text = badge_text if badge_text is not None else str(idx + 1)
        if w >= 28 and h >= 24:
            cr.select_font_face("Ubuntu", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11)
            ext = cr.text_extents(text)
            bw = max(20.0, ext.width + 12.0)
            bh = 19.0
            bx, by = x + 6.0, y + 6.0
            _rounded_rect(cr, bx, by, bw, bh, 9.5)
            if highlight in ("target", "selected", "floating"):
                cr.set_source_rgba(0.298, 0.616, 1.0, 0.95)
                cr.fill()
                cr.set_source_rgba(0.043, 0.075, 0.125, 1.0)
            else:
                cr.set_source_rgba(0.09, 0.10, 0.12, 0.84)
                cr.fill()
                cr.set_source_rgba(0.925, 0.937, 0.953, 0.95)
            cr.move_to(bx + (bw - ext.width) / 2.0 - ext.x_bearing,
                       by + (bh - ext.height) / 2.0 - ext.y_bearing)
            cr.show_text(text)

        # Filename caption at bottom when there is enough room
        if w >= 92 and h >= 58:
            cr.select_font_face("Ubuntu", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(10)
            caption = item.name
            max_w = w - 20.0
            while len(caption) > 4 and cr.text_extents(caption).width > max_w:
                caption = caption[:-2] + "…"
            ext = cr.text_extents(caption)
            cw_pill = ext.width + 10.0
            ch_pill = 17.0
            cx = x + 6.0
            cy = y + h - ch_pill - 6.0
            _rounded_rect(cr, cx, cy, cw_pill, ch_pill, 4.0)
            cr.set_source_rgba(0.09, 0.10, 0.12, 0.78)
            cr.fill()
            cr.set_source_rgba(0.925, 0.937, 0.953, 0.92)
            cr.move_to(cx + 5.0 - ext.x_bearing, cy + (ch_pill - ext.height) / 2.0 - ext.y_bearing)
            cr.show_text(caption)
        cr.restore()

    def _draw(self, _area, cr: cairo.Context, width: int, height: int) -> None:
        cr.set_source_rgb(0.141, 0.141, 0.141)   # matches @stage (#242424)
        cr.paint()
        if not self._items or not self._rects:
            return
        self._update_viewport(width, height)
        s, ox, oy = self._scale, self._ox, self._oy
        pw, ph = self._page_w * s, self._page_h * s

        # Page backdrop + crisp border
        self._draw_checkerboard(cr, ox, oy, pw, ph)
        cr.set_source_rgb(0.227, 0.251, 0.282)
        cr.set_line_width(1.0)
        cr.rectangle(ox + 0.5, oy + 0.5, max(1.0, pw - 1.0), max(1.0, ph - 1.0))
        cr.stroke()

        for i, (rx, ry, rw, rh) in enumerate(self._rects):
            sx, sy, sw, sh = ox + rx * s, oy + ry * s, rw * s, rh * s
            if self._dragging and i == self._drag_src:
                # Ghosted source slot
                self._draw_thumb(cr, i, sx, sy, sw, sh, alpha=0.25)
                cr.save()
                _rounded_rect(cr, sx + 1, sy + 1, max(1.0, sw - 2), max(1.0, sh - 2), 4)
                cr.set_source_rgba(0.298, 0.616, 1.0, 0.75)
                cr.set_line_width(1.5)
                cr.set_dash([5.0, 4.0])
                cr.stroke()
                cr.restore()
                continue

            hi = ""
            badge = None
            if self._dragging and i == self._drag_dst and self._drag_dst != self._drag_src:
                hi = "target"
                badge = f"→ {i + 1}"
            elif i == self._selected:
                hi = "selected"
            elif i == self._hover:
                hi = "hover"
            self._draw_thumb(cr, i, sx, sy, sw, sh, highlight=hi, badge_text=badge)

        # Floating dragged thumbnail on top of everything
        if self._dragging and self._drag_src is not None:
            _rx, _ry, rw, rh = self._rects[self._drag_src]
            sw, sh = rw * s, rh * s
            fx = self._drag_pos[0] + self._drag_grab_off[0] - sw / 2.0
            fy = self._drag_pos[1] + self._drag_grab_off[1] - sh / 2.0
            self._draw_thumb(
                cr,
                self._drag_src,
                fx,
                fy,
                sw,
                sh,
                alpha=0.92,
                highlight="floating",
                badge_text=str((self._drag_dst if self._drag_dst is not None else self._drag_src) + 1),
                floating=True,
            )

    # -- confirm --------------------------------------------------------------
    def apply(self) -> bool:
        """Close the organizer and open the combined document in the editor."""
        if not self._items:
            self.close()
            return False
        paths = self.ordered_paths
        preset, gap, match_size = self._preset, self._gap, self._match_size
        self.close()
        self.window.confirm_discard(
            lambda: self.window.combine(paths, preset=preset, gap=gap, match_size=match_size)
        )
        return True
