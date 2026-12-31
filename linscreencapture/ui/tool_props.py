"""The header's tool-properties strip: one control set per tool, switching with ``ViewState.tool``.

Controls read from and write to ``Settings`` (per-tool width/shadow/intensity/opacity/fill, text and blur
options); with a layer selected, a change is also applied to that annotation through the editor.

Keyboard focus never stays in the strip: a spin button that kept focus would swallow tool letters and
Ctrl+Z, so controls do not take focus on click and the strip hands focus back to the canvas after a
tool switch or an Enter in a spin (see app/shortcuts.py for the key routing).
"""
from __future__ import annotations
from gi.repository import Gtk

from .widgets import compact_spin, labelled, segmented, scale_with_value, switch, rail_button
from ..app.view_state import ViewState
from ..services import icon_loader

TOOL_TITLES = {"select": "Select", "arrow": "Arrow", "line": "Line", "bezier": "Bézier", "box": "Box", "circle": "Circle", "text": "Text",
               "pen": "Pen", "marker": "Marker", "eraser": "Eraser", "blur": "Blur", "pixelate": "Pixelate", "bucket": "Bucket",
               "step": "Step number", "callout": "Callout", "crop": "Crop", "move": "Move", "hand": "Hand",
               "area_box": "Box area", "area_round": "Round area", "area_points": "Point chain", "image": "Image"}
# which control set each tool shows
GROUP = {"arrow": "shape", "line": "shape", "bezier": "shape", "box": "shape", "circle": "shape", "pen": "stroke", "marker": "stroke",
         "eraser": "eraser", "text": "text", "callout": "text", "step": "step", "bucket": "bucket", "blur": "redact",
         "pixelate": "redact", "crop": "crop", "select": "select", "move": "select", "hand": "hand",
         "area_box": "area", "area_round": "area", "area_points": "area", "image": "image"}
AREA_HINTS = {"area_box": "Drag a box · Shift keeps it square · then Ctrl+C copies the area · Enter crops to it · Delete clears it · Esc drops it",
              "area_round": "Drag an oval · Shift keeps it round · then Ctrl+C copies the area · Enter crops to it · Delete clears it · Esc drops it",
              "area_points": "Click points to chain them · click the first point (or double-click) to close · Backspace removes the last · Esc cancels"}
FONTS = ("Ubuntu", "Cantarell", "DejaVu Sans", "Liberation Sans", "Noto Sans")


class ColourChip(Gtk.Button):
    """A mini swatch of the current colour (``ViewState.colour``); a click opens the custom colour dialog."""

    def __init__(self, state: ViewState):
        super().__init__(action_name="win.custom-colour", valign=Gtk.Align.CENTER)
        self.add_css_class("colour-chip")
        self.state = state
        self.dot = Gtk.DrawingArea(content_width=18, content_height=18)
        self.dot.set_draw_func(self._draw)
        self.set_child(self.dot)
        state.connect("notify::colour", lambda *_: self._sync())
        self._sync()

    def _sync(self) -> None:
        self.set_tooltip_text(f"Fill colour {self.state.colour.upper()} · click to choose another")
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"Fill colour {self.state.colour.upper()}"])
        self.dot.queue_draw()

    def _draw(self, _area, cr, w: int, h: int) -> None:
        from ..model.annotations import parse_hex
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 6.2832)
        cr.set_source_rgb(*parse_hex(self.state.colour))
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.55)
        cr.set_line_width(1)
        cr.stroke()


def _hint(text: str) -> Gtk.Label:
    lbl = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    lbl.add_css_class("sublabel")
    return lbl


class ToolProps(Gtk.Box):
    def __init__(self, state: ViewState):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=14, valign=Gtk.Align.CENTER)
        self.add_css_class("tool-props")
        self.state = state
        self.title = Gtk.Label(xalign=0.0, valign=Gtk.Align.CENTER)
        self.title.add_css_class("group-label")
        self.title.set_size_request(72, -1)
        self.append(self.title)
        self.sets = Gtk.Stack(hhomogeneous=False, vhomogeneous=True,
                              transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.sets.set_valign(Gtk.Align.CENTER)
        self.sets.add_named(self._shape(), "shape")
        self.sets.add_named(self._stroke(), "stroke")
        self.sets.add_named(self._text(), "text")
        self.sets.add_named(self._step(), "step")
        self.sets.add_named(self._bucket(), "bucket")
        self.sets.add_named(self._redact(), "redact")
        self.sets.add_named(self._crop(), "crop")
        self.sets.add_named(self._row(_hint("Click to select · drag to move · Delete removes · Ctrl+D duplicates · Ctrl+A selects all")), "select")
        self.sets.add_named(self._eraser(), "eraser")
        self.sets.add_named(self._row(_hint("Drag to pan the view · also: hold Space, or drag with the middle button")), "hand")
        self.area_hint = _hint("")
        self.sets.add_named(self._row(self.area_hint), "area")
        self.sets.add_named(self._image(), "image")
        self.append(self.sets)
        self.settings = None
        self.editor = None
        self._loading = False
        state.connect("notify::tool", self._sync)
        self._sync()
        self._wire()
        self._keep_focus_off()

    # -- focus hygiene --------------------------------------------------------
    def _keep_focus_off(self) -> None:
        """Switches, toggles and scales never take focus; spins release it on Enter."""
        def walk(w):
            c = w.get_first_child()
            while c is not None:
                if isinstance(c, (Gtk.Switch, Gtk.ToggleButton, Gtk.Scale, Gtk.Button)) and not isinstance(c, Gtk.SpinButton):
                    c.set_focus_on_click(False)
                if isinstance(c, Gtk.SpinButton):
                    c.connect("activate", lambda *_: self.release_focus())
                walk(c)
                c = c.get_next_sibling()
        walk(self)

    def release_focus(self) -> None:
        """Move keyboard focus from the strip back to the stage canvas (if it is in the strip)."""
        root = self.get_root()
        if root is None:
            return
        focus = root.get_focus()
        if focus is not None and focus.is_ancestor(self):
            stage = getattr(root, "stage", None)
            if stage is not None:
                stage.canvas.grab_focus()

    # -- settings binding ---------------------------------------------------
    def bind(self, settings, editor=None) -> None:
        self.settings = settings
        self.editor = editor
        if editor is not None:
            editor.on_selection.append(lambda _id: self._sync())
        self._sync()

    def _selected_annotation(self):
        if self.editor is None or self.state.tool not in ("select", "move"):
            return None
        layer = self.editor.selected_layer()
        return layer.annotation if layer is not None else None

    def effective_tool(self) -> str:
        """The tool whose properties the strip shows: the selected layer's kind under Select/Move."""
        a = self._selected_annotation()
        return a.kind if a is not None else self.state.tool

    def _wire(self) -> None:
        self.width_spin.connect("value-changed", lambda w: self._put("width", w.get_value()))
        self.shadow.connect("notify::active", lambda w, _p: self._put("shadow", w.get_active()))
        self.intensity.connect("value-changed", lambda w: self._put("shadow_intensity", w.get_value()))
        self.tolerance.connect("value-changed", lambda w: self._put_setting("bucket_tolerance", int(w.get_value())))
        self.contiguous.connect("notify::active", lambda w, _p: self._put_setting("bucket_contiguous", w.get_active()))
        self.stroke_width.connect("value-changed", lambda w: self._put("width", w.get_value()))
        self.eraser_width.connect("value-changed", lambda w: self._put("width", w.get_value()))
        self.stroke_shadow.connect("notify::active", lambda w, _p: self._put("shadow", w.get_active()))
        for sc in self.opacity_scales:
            sc.connect("value-changed", lambda w: self._put("opacity", round(w.get_value(), 2)))
        self.font.connect("notify::selected", lambda w, _p: (self._put_global("text_font_family", FONTS[w.get_selected()], "font_family"), self.release_focus()))
        self.size.connect("value-changed", lambda w: self._put_global("text_font_size", w.get_value(), "font_size"))
        self.bold.connect("toggled", lambda w: self._put_global("text_bold", w.get_active(), "bold"))
        self.italic.connect("toggled", lambda w: self._put_global("text_italic", w.get_active(), "italic"))
        self.text_shadow.connect("notify::active", lambda w, _p: self._put("shadow", w.get_active()))
        self.step_shadow.connect("notify::active", lambda w, _p: self._put("shadow", w.get_active()))
        self.img_shadow.connect("notify::active", lambda w, _p: self._put("shadow", w.get_active()))
        self.img_intensity.connect("value-changed", lambda w: self._put("shadow_intensity", w.get_value()))
        self.step_size.connect("value-changed", lambda w: self._put_global("step_size", w.get_value(), "font_size"))
        self.block.connect("value-changed", lambda w: self._put_global("blur_block", int(w.get_value()), "blur_block"))
        self.mode.get_first_child().connect("toggled", lambda b: b.get_active() and self._set_tool("pixelate"))
        self.mode.get_last_child().connect("toggled", lambda b: b.get_active() and self._set_tool("blur"))

    def _targets(self) -> tuple[str, ...]:
        from ..model.settings import TOOLS
        if self.settings is not None and self.settings.universal and self.effective_tool() in TOOLS:
            return TOOLS                                 # a pasted image never follows the universal style
        return (self.effective_tool(),)

    def _put(self, field: str, value) -> None:
        """Per-tool field (width, shadow, shadow_intensity, opacity, fill) → settings, then the selected layer."""
        if self._loading or self.settings is None:
            return
        targets = (self.effective_tool(),) if field == "opacity" else self._targets()   # opacity is never universal
        for t in targets:
            ts = self.settings.tools.get(t)
            if ts is not None:
                setattr(ts, field, value)
        self._save()
        if self.editor is not None:
            self.editor.apply_style({field: value})

    def _put_setting(self, key: str, value) -> None:
        """A tool option that is not part of a layer's style (the bucket's tolerance and contiguous)."""
        if self._loading or self.settings is None:
            return
        setattr(self.settings, key, value)
        self._save()

    def _put_global(self, key: str, value, style_field: str) -> None:
        if self._loading or self.settings is None:
            return
        setattr(self.settings, key, value)
        self._save()
        if self.editor is not None:
            self.editor.apply_style({style_field: value})

    def _set_tool(self, tool: str) -> None:
        if not self._loading and self.state.tool != tool:
            self.state.tool = tool

    def _save(self) -> None:
        try:
            self.settings.save()
        except Exception as exc:  # noqa: BLE001
            print(f"settings not saved: {exc}")

    def _load(self, tool: str) -> None:
        s = self.settings
        if s is None:
            return
        a = self._selected_annotation()
        self._loading = True
        try:
            if a is not None:   # a selected layer: show its own values
                st = a.style
                width, shadow, inten, fill, opacity = st.width, st.shadow, st.shadow_intensity, st.fill, st.opacity
                family, size, bold, italic = st.font_family, st.font_size, st.bold, st.italic
                step, block = st.font_size, st.blur_block
            else:
                ts = s.tools.get(tool) or s.tools["arrow"]
                width, shadow, inten, fill, opacity = ts.width, ts.shadow, ts.shadow_intensity, ts.fill, ts.opacity
                family, size, bold, italic = s.text_font_family, s.text_font_size, s.text_bold, s.text_italic
                step, block = s.step_size, s.blur_block
            for sc in self.opacity_scales:
                sc.set_value(opacity)
            self.width_spin.set_value(width)
            self.shadow.set_active(shadow)
            self.intensity.set_value(inten)
            self.tolerance.set_value(s.bucket_tolerance)
            self.contiguous.set_active(s.bucket_contiguous)
            self.stroke_width.set_value(width)
            self.eraser_width.set_value(width)
            self.stroke_shadow.set_active(shadow)
            self.font.set_selected(FONTS.index(family) if family in FONTS else 0)
            self.size.set_value(size)
            self.bold.set_active(bold)
            self.italic.set_active(italic)
            self.text_shadow.set_active(shadow)
            self.step_shadow.set_active(shadow)
            self.img_shadow.set_active(shadow)
            self.img_intensity.set_value(inten)
            self.step_size.set_value(step)
            self.block.set_value(block)
            if a is not None and a.kind == "image":
                self._load_image(a)
        finally:
            self._loading = False

    def reload(self) -> None:
        """Show the current values again (after an undo or redo changed the selected layer)."""
        self._load(self.effective_tool())

    @staticmethod
    def _row(*widgets: Gtk.Widget) -> Gtk.Box:
        b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14, valign=Gtk.Align.CENTER)
        for w in widgets:
            b.append(w)
        return b

    def _opacity(self) -> Gtk.Box:
        """A 0.05–1 opacity slider; one per control set, all kept in step by ``_load``."""
        if not hasattr(self, "opacity_scales"):
            self.opacity_scales: list[Gtk.Scale] = []
        scale, boxed = scale_with_value(0.05, 1, 1.0, digits=2, width=70, tooltip="Opacity")
        self.opacity_scales.append(scale)
        return labelled("Opacity", boxed)

    def _shape(self) -> Gtk.Box:
        self.width_spin = compact_spin(1, 20, 4, tooltip="Line width")
        self.shadow = switch(True, "Shadow")
        self.intensity, inten = scale_with_value(0, 1, 0.6, digits=2, width=70, tooltip="Shadow intensity")
        # a box's or circle's fill is set in the right rail, under the colour swatches (``panel_rail.ShapeFill``)
        return self._row(labelled("Width", self.width_spin), labelled("Shadow", self.shadow),
                         labelled("Intensity", inten), self._opacity())

    def _stroke(self) -> Gtk.Box:
        self.stroke_width = compact_spin(1, 20, 4, tooltip="Stroke width")
        self.stroke_shadow = switch(False, "Shadow")
        return self._row(labelled("Width", self.stroke_width), labelled("Shadow", self.stroke_shadow),
                         self._opacity(), _hint("Marker paints at 4× width"))

    def _eraser(self) -> Gtk.Box:
        self.eraser_width = compact_spin(2, 80, 24, tooltip="Eraser width")
        return self._row(labelled("Width", self.eraser_width), self._opacity(), _hint("Erased pixels become transparent · save as PNG to keep them"))

    def _text(self) -> Gtk.Box:
        self.font = Gtk.DropDown.new_from_strings(list(FONTS))
        self.font.set_valign(Gtk.Align.CENTER)
        self.font.set_tooltip_text("Font family")
        self.size = compact_spin(6, 96, 18, tooltip="Font size")
        self.bold = Gtk.ToggleButton(label="B", active=True, valign=Gtk.Align.CENTER)
        self.bold.add_css_class("tbtn"); self.bold.set_tooltip_text("Bold")
        self.italic = Gtk.ToggleButton(label="I", valign=Gtk.Align.CENTER)
        self.italic.add_css_class("tbtn"); self.italic.set_tooltip_text("Italic")
        self.text_shadow = switch(True, "Text shadow")
        style = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        style.append(self.bold); style.append(self.italic)
        return self._row(self.font, labelled("Size", self.size), style, labelled("Shadow", self.text_shadow), self._opacity())

    def _step(self) -> Gtk.Box:
        self.step_size = compact_spin(8, 48, 14, tooltip="Badge size")
        self.step_shadow = switch(False, "Shadow")
        return self._row(labelled("Size", self.step_size), labelled("Shadow", self.step_shadow), self._opacity(),
                         _hint("Each click places the next number"))

    def _bucket(self) -> Gtk.Box:
        """Paint bucket: the fill colour as a mini swatch (click: choose a colour), the eyedropper, tolerance,
        contiguous and opacity."""
        self.bucket_swatch = ColourChip(self.state)
        eyedropper = rail_button("eyedropper", "Eyedropper · pick the fill colour from the picture", "win.eyedropper",
                                 classes=("small",), size=16)
        pick = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
        pick.append(self.bucket_swatch)
        pick.append(eyedropper)
        self.tolerance, tol = scale_with_value(0, 255, 32, width=90, tooltip="Tolerance: how different a pixel may be "
                                                                              "from the clicked one and still fill")
        self.contiguous = switch(True, "Contiguous: only the connected area (off: every matching pixel)")
        return self._row(labelled("Colour", pick), labelled("Tolerance", tol), labelled("Contiguous", self.contiguous),
                         self._opacity(), _hint("Click the picture to fill"))

    def _crop(self) -> Gtk.Box:
        apply = Gtk.Button(label="Apply crop", valign=Gtk.Align.CENTER)
        apply.add_css_class("primary-pill")
        apply.set_action_name("win.crop-apply")
        cancel = Gtk.Button(label="Cancel", valign=Gtk.Align.CENTER)
        cancel.add_css_class("text-btn")
        cancel.set_action_name("win.crop-cancel")
        return self._row(_hint("Drag to crop · Enter applies · Esc cancels"), apply, cancel)

    def _redact(self) -> Gtk.Box:
        self.mode = segmented(("Pixelate", "Blur"), tooltip="Redaction")
        self.block, blk = scale_with_value(2, 32, 12, width=90, tooltip="Block size")
        return self._row(labelled("Mode", self.mode), labelled("Block", blk))

    def _image(self) -> Gtk.Box:
        """A selected image layer (a paste): exact size, proportions lock, scale %, 100 % and Fit."""
        self.img_w = compact_spin(1, 20000, 100, tooltip="Width (px)")
        self.img_h = compact_spin(1, 20000, 100, tooltip="Height (px)")
        self.img_lock = Gtk.ToggleButton(icon_name="changes-prevent-symbolic", active=True, valign=Gtk.Align.CENTER,
                                         tooltip_text="Keep proportions")
        self.img_lock.add_css_class("flat")
        self.img_scale = compact_spin(1, 2000, 100, tooltip="Scale (% of the pasted image's own size)")
        actual = Gtk.Button(label="100 %", valign=Gtk.Align.CENTER, tooltip_text="Original size (1:1 pixels)")
        actual.add_css_class("text-btn")
        actual.connect("clicked", lambda *_: self._image_scale(100))
        fit = Gtk.Button(label="Fit", valign=Gtk.Align.CENTER, tooltip_text="Fit inside the image and centre it")
        fit.add_css_class("text-btn")
        fit.connect("clicked", lambda *_: (self.editor and self.editor.fit_selected(), self.release_focus()))
        self.img_w.connect("value-changed", lambda w: self._image_size("w", w.get_value()))
        self.img_h.connect("value-changed", lambda w: self._image_size("h", w.get_value()))
        self.img_scale.connect("value-changed", lambda w: self._image_scale(w.get_value()))
        self.img_rotate = self._rotate_button()
        self.img_shadow = switch(True, "Drop shadow (kept when flattened)")
        self.img_intensity, img_inten = scale_with_value(0, 1, 0.45, digits=2, width=70, tooltip="Shadow intensity")
        return self._row(labelled("W", self.img_w), self.img_lock, labelled("H", self.img_h),
                         labelled("Scale %", self.img_scale), actual, fit,
                         self.img_rotate, labelled("Shadow", self.img_shadow), labelled("Intensity", img_inten),
                         self._image_hint())

    def _rotate_button(self) -> Gtk.MenuButton:
        """The angle as a compact button ("↻ 0°"); its popover: an angle spin, 90° left / right and Reset."""
        btn = Gtk.MenuButton(valign=Gtk.Align.CENTER, tooltip_text="Rotate · or drag the round handle above the image")
        btn.add_css_class("text-btn")
        face = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        face.append(icon_loader.icon("arrow-clockwise", 14))
        self.img_angle_label = Gtk.Label(label="0°")
        face.append(self.img_angle_label)
        btn.set_child(face)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_top=6, margin_bottom=6,
                      margin_start=8, margin_end=8)
        self.img_angle = compact_spin(-180, 180, 0, tooltip="Angle (degrees clockwise)")
        self.img_angle.set_wrap(True)
        self.img_angle.connect("value-changed", lambda w: self._image_angle(w.get_value()))
        self.img_angle.connect("activate", lambda *_: btn.popdown())
        box.append(labelled("Angle", self.img_angle))
        for icon, tip, action in (("arrow-counter-clockwise", "Rotate 90° left", "win.layer-rotate-left"),
                                  ("arrow-clockwise", "Rotate 90° right", "win.layer-rotate-right")):
            box.append(rail_button(icon, tip, action, classes=("small",), size=16))
        reset = Gtk.Button(label="0°", valign=Gtk.Align.CENTER, tooltip_text="Upright again")
        reset.add_css_class("text-btn")
        reset.connect("clicked", lambda *_: self.editor and self.editor.set_layer_angle(0))
        box.append(reset)
        pop = Gtk.Popover(child=box)
        pop.connect("closed", lambda *_: self.release_focus())
        btn.set_popover(pop)
        return btn

    @staticmethod
    def _image_hint() -> Gtk.Widget:
        lbl = icon_loader.icon("info", 16)
        lbl.set_valign(Gtk.Align.CENTER)
        lbl.add_css_class("sublabel")
        lbl.set_tooltip_text("Drag a corner handle to resize in proportion · Shift stretches freely · Ctrl resizes "
                             "about the centre · edge handles stretch one side · drag the round handle above the "
                             "image to rotate it (Shift: 15° steps) · drag inside to move · arrow keys "
                             "nudge 1 px (Shift: 10 px)")
        return lbl

    def _image_size(self, which: str, value: float) -> None:
        if self._loading or self.editor is None:
            return
        a = self._selected_annotation()
        if a is None:
            return
        _x, _y, w, h = a.rect
        if which == "w":
            nw, nh = value, (h * value / w if self.img_lock.get_active() and w else h)
        else:
            nw, nh = (w * value / h if self.img_lock.get_active() and h else w), value
        self.editor.set_layer_size(nw, nh)

    def _image_scale(self, percent: float) -> None:
        if self._loading or self.editor is None:
            return
        size = self.editor.natural_size()
        if size is not None:
            self.editor.set_layer_size(size[0] * percent / 100, size[1] * percent / 100)
            self.release_focus()

    def _image_angle(self, degrees: float) -> None:
        if not self._loading and self.editor is not None:
            self.editor.set_layer_angle(degrees)

    def _load_image(self, a) -> None:
        self.img_angle.set_value(a.angle)
        self.img_angle_label.set_label(f"{a.angle:g}°")
        _x, _y, w, h = a.rect
        self.img_w.set_value(round(w))
        self.img_h.set_value(round(h))
        s = a.surface
        self.img_scale.set_value(round(100 * w / s.get_width()) if s is not None and s.get_width() else 100)

    def _sync(self, *_a) -> None:
        tool = self.effective_tool()
        selected = self._selected_annotation() is not None
        self.release_focus()     # a tool switch must not leave focus in a control of the old set
        self.title.set_label(TOOL_TITLES.get(tool, tool).upper() + (" · SELECTED" if selected else ""))
        self.sets.set_visible_child_name(GROUP.get(tool, "select"))
        if tool in AREA_HINTS:
            self.area_hint.set_label(AREA_HINTS[tool])
        self._load(tool)
        if GROUP.get(tool) == "redact" and hasattr(self, "mode") and not selected:
            self._loading = True
            try:
                btn = self.mode.get_first_child() if tool == "pixelate" else self.mode.get_last_child()
                btn.set_active(True)
            finally:
                self._loading = False
