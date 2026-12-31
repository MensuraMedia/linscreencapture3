from gi.repository import Gtk, GLib

from tests.conftest import pump


def _walk(widget):
    yield widget
    c = widget.get_first_child()
    while c is not None:
        yield from _walk(c)
        c = c.get_next_sibling()


def _buttons(widget):
    return [w for w in _walk(widget) if isinstance(w, Gtk.Button) and "rail-btn" in w.get_css_classes()]


def test_window_geometry(window):
    assert window.get_width() == 1360 and window.get_height() == 840
    assert window.header.get_height() in (52, 53)  # 52 px + 1 px bottom border
    assert window.tool_rail.get_width() == 220
    assert window.panel_rail.get_width() == 220


def test_rail_buttons_are_30px_with_tooltip_and_action(window):
    btns = _buttons(window.tool_rail) + _buttons(window.panel_rail) + _buttons(window.header)
    assert len(btns) > 40
    for b in btns:
        if b.get_mapped():
            if b.get_action_name() == "app.capture" and b.get_width() > 30:
                assert b.get_height() == 30  # the full-width Capture button at the top of the left rail
            else:
                assert (b.get_width(), b.get_height()) in ((30, 30), (26, 26)), (b.get_tooltip_text(), b.get_width(), b.get_height())
        assert b.get_tooltip_text(), "button without tooltip"
        assert b.get_action_name() or isinstance(b, Gtk.ToggleButton), b.get_tooltip_text()
    img = next(w for w in _walk(btns[0]) if isinstance(w, Gtk.Image))
    assert img.get_pixel_size() == 18


def test_header_pieces(window):
    assert not hasattr(window.header, "chip") and not hasattr(window.header, "zoom") and not hasattr(window.header, "capture")
    assert not window.header.subtitle.get_visible() and window.header.title.get_label() == "LinScreenCapture"
    props = window.header.props
    assert props.get_mapped() and props.title.get_label() == "ARROW" and props.sets.get_visible_child_name() == "shape"
    window.state.tool = "text"
    pump(50)
    assert props.title.get_label() == "TEXT" and props.sets.get_visible_child_name() == "text"
    window.state.tool = "pixelate"
    pump(50)
    assert props.sets.get_visible_child_name() == "redact" and props.mode.get_first_child().get_active()
    window.state.tool = "arrow"


def test_capture_button_tops_the_left_rail_as_an_icon(window):
    cap = window.tool_rail.capture
    assert cap.get_action_name() == "app.capture" and (cap.get_width(), cap.get_height()) == (30, 30)
    assert "primary" in cap.get_css_classes()
    assert cap.get_parent().get_prev_sibling() is None  # first row of the open rail


def test_defaults_are_collapsed_and_breakpoint_restores_them(tmp_path, app):
    from linscreencapture.model.settings import Settings
    from linscreencapture.ui.studio_window import StudioWindow
    s = Settings(root=str(tmp_path), screenshot_path=str(tmp_path / "pics"))
    assert s.left_collapsed and s.right_collapsed
    app.register(None)
    win = StudioWindow(app, s)
    assert win.state.left_collapsed and win.state.right_collapsed
    win._bp_apply(); win._bp_unapply()
    assert win.state.left_collapsed and win.state.right_collapsed   # restored, not forced open
    win.state.left_collapsed = False
    win._bp_apply(); assert win.state.left_collapsed
    win._bp_unapply(); assert not win.state.left_collapsed and win.state.right_collapsed
    win.destroy()


def test_library_sits_top_right_in_the_right_rail_like_capture_on_the_left(window):
    for page in ("open", "collapsed"):
        assert not [b for b in _buttons(window.tool_rail.get_child_by_name(page)) if b.get_action_name() == "win.library"]
        lib = [b for b in _buttons(window.panel_rail.get_child_by_name(page)) if b.get_action_name() == "win.library"]
        assert len(lib) == 1 and isinstance(lib[0], Gtk.ToggleButton), page
    btn = window.panel_rail.library_btn
    row = btn.get_parent()
    assert btn.get_next_sibling() is None and row.get_first_child().get_action_name() == "win.toggle-right-rail"
    assert row.get_prev_sibling() is None                                   # the rail's top row, as Capture's on the left
    from gi.repository import Graphene
    cap = window.tool_rail.capture.compute_point(window, Graphene.Point().init(0, 0))[1]
    lib_pt = btn.compute_point(window, Graphene.Point().init(0, 0))[1]
    assert cap.y == lib_pt.y                                                # same height as Capture


def test_page_and_arrange_sit_above_the_navigator_and_navigator_tracks_the_view(window, tmp_path):
    from PIL import Image
    from linscreencapture.model.document import Document
    pr = window.panel_rail
    page = pr.get_child_by_name("open").get_child().get_child()  # scrolled window -> viewport -> box
    editor = pr.middle.get_child_by_name("editor")                # the editor groups (the Library panel swaps in)
    kids = []
    c = editor.get_first_child()
    while c is not None:
        kids.append(c); c = c.get_next_sibling()
    assert kids.index(pr.edit_buttons[0].get_parent()) < kids.index(pr.arrange_buttons[0].get_parent()) < kids.index(pr.navigator)
    assert [b.lsc_icon for b in pr.arrange_buttons] == ["layer-back", "layer-backward", "layer-forward", "layer-front"]
    assert not any(isinstance(w, Gtk.ListBox) for w in _walk(page))      # no layer list in the rail
    assert all(not (isinstance(k, Gtk.Label) and k.get_label() == "LAYERS") for k in kids)
    assert all(not (isinstance(k, Gtk.Label) and k.get_label() == "NAVIGATOR") for k in kids)
    Image.new("RGBA", (2000, 1200), (90, 60, 30, 255)).save(tmp_path / "big.png")
    window.load_document(Document.open(str(tmp_path / "big.png")))
    pump(200)
    window.activate_action("win.zoom-fit", None); pump(200)
    full = pr.navigator.visible_image_rect()
    assert full is not None and full[2] == 2000 and full[3] == 1200       # fit: everything visible
    window.state.zoom = 2.0
    pump(200)
    part = pr.navigator.visible_image_rect()
    assert part[2] < 2000 and part[3] < 1200                                 # zoomed: a sub-rectangle
    pr.navigator._go(pr.navigator.get_width() * 0.9, pr.navigator.get_height() * 0.9)
    pump(100)
    moved = pr.navigator.visible_image_rect()
    assert moved[0] > part[0] and moved[1] > part[1]                         # dragging scrolled the stage


def test_right_rail_holds_view_and_edit(window):
    pr = window.panel_rail
    assert pr.zoom.get_height() == 30 and pr.zoom.value.get_label() == "100%"
    window.activate_action("win.zoom-in", None)
    pump(50)
    assert pr.zoom.value.get_label() == "104%"            # 4 % steps (view_state.next_zoom)
    window.activate_action("win.zoom-fit", None)
    assert [b.get_action_name() for b in pr.edit_buttons] == ["win.copy", "win.flatten"]
    left_actions = [b.get_tooltip_text() for b in _buttons(window.tool_rail.get_child_by_name("open")) if b.get_action_name() in ("win.copy", "win.flatten")]
    assert left_actions == []


def test_rail_carets_are_single_chevrons(window):
    icons = {b.lsc_icon for b in _buttons(window.tool_rail) + _buttons(window.panel_rail) if "rail" in (b.get_action_name() or "")}
    assert icons == {"caret-left", "caret-right"}
    assert window.header.get_decoration_layout().endswith("close")
    assert "icon" not in window.header.get_decoration_layout()


def test_tool_action_checks_exactly_one_toggle(window):
    window.activate_action("win.tool", GLib.Variant("s", "box"))
    pump(50)
    assert window.state.tool == "box"
    checked = [b for b in _buttons(window.tool_rail.get_child_by_name("open"))
               if isinstance(b, Gtk.ToggleButton) and b.get_action_name() == "win.tool" and b.get_active()]
    assert len(checked) == 1 and checked[0].get_tooltip_text() == "Box\nB"      # caption, then the shortcut letter


def test_rails_collapse_and_expand(window):
    window.activate_action("win.toggle-left-rail", None)
    pump(50)
    assert window.state.left_collapsed and window.state.left_manual
    assert window.tool_rail.get_visible_child_name() == "collapsed"
    pump(400)  # crossfade + size interpolation
    assert window.tool_rail.get_width() == 56
    window.activate_action("win.toggle-right-rail", None)
    pump(50)
    assert window.panel_rail.get_visible_child_name() == "collapsed"


def test_collapsed_rail_always_shows_active_tool(window):
    window.state.tool = "marker"  # not in the collapsed subset
    pump(50)
    items = window.tool_rail.collapsed_tool_items()
    assert any(i.target == "marker" for i in items) and len(items) == 7


def test_breakpoint_respects_manual_choice(window):
    window.state.right_manual = True
    window.state.right_collapsed = False
    window._bp_apply()
    assert window.state.left_collapsed and not window.state.right_collapsed
    window._bp_unapply()
    assert not window.state.left_collapsed and not window.state.right_collapsed


def test_colour_sync(window):
    window.state.colour = "#0091ff"
    pump(50)
    pal = window.panel_rail.palette
    checked = [hx for hx, b in pal.swatches._buttons.items() if b.get_active()]
    assert checked == ["#0091ff"] and pal.current == "#0091ff"
    pal.swatches._buttons["#46a758"].set_active(True)
    assert window.state.colour == "#46a758"


def test_library_page_toggles(window):
    window.activate_action("win.library", None)
    pump(100)
    assert window.state.library and window.stage.pages.get_visible_child_name() == "library"
    assert window.header.title.get_label() == "Library"
    lib_btn = window.panel_rail.library_btn
    assert isinstance(lib_btn, Gtk.ToggleButton) and lib_btn.get_active()
    window.activate_action("win.library", None)
    pump(100)
    assert not window.state.library and window.stage.pages.get_visible_child_name() == "empty"
    assert window.header.title.get_label() == "LinScreenCapture"


def test_settings_button_is_last_in_right_rail(window):
    btn = window.panel_rail.settings_btn
    assert btn.get_action_name() == "app.preferences" and btn.has_css_class("rail-btn") and btn.get_child().__class__ is Gtk.Image
    assert btn.get_tooltip_text() == "Settings\nCtrl+,"                       # an icon button, no text label
    assert btn.get_next_sibling() is None and btn.get_halign() == Gtk.Align.END
    row = btn.get_parent()
    assert row.get_next_sibling() is None and isinstance(row.get_prev_sibling().get_prev_sibling(), Gtk.Separator)


def _last_separator(page):
    box, seps = page.get_child().get_child(), []
    c = box.get_first_child()
    while c is not None:
        if isinstance(c, Gtk.Separator):
            seps.append(c)
        c = c.get_next_sibling()
    return seps[-1]


def test_both_rails_bottom_lines_are_level_open_and_collapsed(window):
    from gi.repository import Graphene
    for collapsed in (False, True):
        window.state.left_collapsed = window.state.right_collapsed = collapsed; pump(400)
        page = "collapsed" if collapsed else "open"
        ys = [_last_separator(rail.get_child_by_name(page)).compute_point(window, Graphene.Point().init(0, 0))[1].y
              for rail in (window.tool_rail, window.panel_rail)]
        assert ys[0] == ys[1], (page, ys)


def test_page_button_sits_beside_fit_and_the_stage_has_no_page_shadow(window, tmp_path):
    import cairo
    pr = window.panel_rail
    assert pr.page_btn.get_prev_sibling() is pr.zoom and pr.zoom.fit.get_next_sibling() is None
    assert pr.page_btn.get_action_name() == "win.page-settings"
    assert pr.page_btn.get_parent().measure(Gtk.Orientation.HORIZONTAL, -1)[0] <= 196    # fits the rail's content
    _load_blank(window, tmp_path, (200, 100))
    st = window.stage
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 200)
    st._draw_canvas(None, cairo.Context(surf), 300, 200)           # page at (50, 50)-(250, 150)
    surf.flush()
    assert surf.get_data()[(155) * surf.get_stride() + 150 * 4 + 3] == 0   # just below the page: nothing painted


def test_close_saves_settings(window):
    window.state.left_collapsed = True
    window._on_close()
    from linscreencapture.model.settings import Settings
    s = Settings.load(root=window.settings.root)
    assert s.left_collapsed is True and s.window_width == 1360



def test_document_shows_on_stage_and_in_layers(window, tmp_path):
    from PIL import Image
    from linscreencapture.model.document import Document
    Image.new("RGBA", (400, 300), (40, 120, 200, 255)).save(tmp_path / "cap.png")
    window.load_document(Document.open(str(tmp_path / "cap.png")))
    pump(150)
    assert window.stage.pages.get_visible_child_name() == "canvas"
    assert window.header.title.get_label() == "cap.png"
    assert window.header.subtitle.get_visible() and "400×300 · PNG · 1 layer · saved" in window.header.subtitle.get_label()
    assert window.lookup_action("page-settings").get_enabled()
    assert window.stage.hud.get_label().endswith("%")
    window.activate_action("win.zoom-fit", None)
    assert 0.1 <= window.state.zoom <= 1.0
    window.activate_action("win.discard", None)
    pump(50)
    assert window.stage.pages.get_visible_child_name() == "empty" and window.header.title.get_label() == "LinScreenCapture"
    assert not window.lookup_action("page-settings").get_enabled()       # no document: no Page dialog


def test_capture_actions_exist(app, window):
    for name in ("capture", "capture-region", "capture-window", "capture-screen", "capture-delayed"):
        assert app.lookup_action(name) is None  # the plain test app has no capture actions
    from linscreencapture.app.application import CAPTURE_ACTIONS, ACCELS
    assert set(CAPTURE_ACTIONS) == {"capture", "capture-region", "capture-region-plus", "capture-window", "capture-screen",
                                    "capture-delayed"}
    assert ACCELS["app.capture"] == ["<Control>n"]
    # no accelerator may be a bare letter or an editing chord: those are routed in the bubble phase
    for accels in ACCELS.values():
        for a in accels:
            assert "<Control>" in a or "<Shift>" in a, a
            assert a not in ("<Control>c", "<Control>v", "<Control>z", "<Control>d", "<Control>y"), a



def test_simple_selection_captures_on_release(gtk):
    import cairo
    from linscreencapture.ui.capture_overlay import OverlaySession
    from linscreencapture.services.selection import Selection
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 200)
    done = []
    s = OverlaySession(surf, "region", [], done.append, simple=True)
    ow = type("OW", (), {})()  # a stand-in for the window: only _drag_end's inputs are needed
    s.selection = Selection(10, 10, 110, 60)
    from linscreencapture.ui.capture_overlay import OverlayWindow
    OverlayWindow._drag_end(type("W", (), {"session": s, "_drag_mode": "new"})())
    assert done == [(10, 10, 100, 50)]
    s2 = OverlaySession(surf, "region", [], done.append, simple=False)
    s2.selection = Selection(10, 10, 110, 60)
    OverlayWindow._drag_end(type("W", (), {"session": s2, "_drag_mode": "new"})())
    assert len(done) == 1  # handles mode waits for Enter


def test_preferences_dialog_builds_and_saves(window):
    from linscreencapture.ui.preferences import PreferencesDialog
    changes = []
    dlg = PreferencesDialog(window.settings, on_change=lambda f, v: changes.append((f, v)))
    dlg.present(window)
    pump(200)
    dlg._set("numbering", "sequence" if window.settings.numbering == "timestamp" else "timestamp")
    assert changes and changes[0][0] == "numbering" and window.settings.path.is_file()
    assert f"numbering={window.settings.numbering}" in window.settings.path.read_text()
    dlg.close()
    pump(50)



class _Gesture:
    """Stand-in for a Gtk gesture: only the modifier state is read."""
    def __init__(self, shift=False, ctrl=False, start=(0.0, 0.0)):
        from gi.repository import Gdk
        self.state = (Gdk.ModifierType.SHIFT_MASK if shift else 0) | (Gdk.ModifierType.CONTROL_MASK if ctrl else 0)
        self.start = start

    def get_current_event_state(self):
        return self.state

    def get_start_point(self):
        return True, self.start[0], self.start[1]


def _drag(window, tool, x1, y1, x2, y2, shift=False, ctrl=False):
    """Drag in image pixels: the stage is at zoom 1 with the image origin known."""
    window.state.tool = tool
    ed = window.editor
    ox, oy = window.stage.image_origin()
    g = _Gesture(shift, ctrl)
    ed._drag_begin(g, ox + x1, oy + y1)
    ed._drag_update(g, x2 - x1, y2 - y1)
    ed._drag_end(g, x2 - x1, y2 - y1)


def _load_blank(window, tmp_path, size=(500, 400)):
    from PIL import Image
    from linscreencapture.model.document import Document
    Image.new("RGBA", size, (30, 40, 50, 255)).save(tmp_path / "blank.png")
    window.load_document(Document.open(str(tmp_path / "blank.png")))
    window.state.zoom = 1.0
    pump(200)


def test_drawing_tools_create_layers_with_undo(window, tmp_path):
    _load_blank(window, tmp_path)
    doc = window.document
    _drag(window, "arrow", 20, 20, 200, 120)
    _drag(window, "box", 40, 40, 140, 100, ctrl=True)
    _drag(window, "pixelate", 60, 60, 160, 160)
    pump(50)
    assert [l.annotation.kind for l in doc.layers] == ["arrow", "box", "pixelate"]
    assert doc.layers[1].annotation.rect == (40, 40, 100, 100)          # Ctrl made it square
    assert doc.layers[0].annotation.style.colour == window.state.colour
    assert window.editor.selected_id == doc.layers[-1].id                 # the new layer is selected
    assert [l.badge for l in doc.layers] == ["ARROW", "BOX", "PIXELATE"]                    # the label names the tool
    assert "4 layers · unsaved" in window.header.subtitle.get_label()
    assert window.lookup_action("undo").get_enabled()
    window.activate_action("win.undo", None); pump(30)
    window.activate_action("win.undo", None); pump(30)
    assert [l.annotation.kind for l in doc.layers] == ["arrow"]
    window.activate_action("win.redo", None); pump(30)
    assert [l.annotation.kind for l in doc.layers] == ["arrow", "box"]


def test_strokes_steps_text_and_callout(window, tmp_path):
    _load_blank(window, tmp_path)
    doc = window.document
    ed = window.editor
    window.state.tool = "pen"
    ox, oy = window.stage.image_origin()
    g = _Gesture()
    ed._drag_begin(g, ox + 10, oy + 10)
    for d in (5, 10, 20, 30):
        ed._drag_update(g, d, d)
    ed._drag_end(g, 30, 30)
    assert doc.layers[-1].annotation.kind == "pen" and len(doc.layers[-1].annotation.points) == 5
    window.state.tool = "step"
    ed._click(g, 1, ox + 50, oy + 50); ed._click(g, 1, ox + 90, oy + 50)
    assert [l.annotation.number for l in doc.layers if l.annotation.kind == "step"] == [1, 2]
    window.state.tool = "text"
    ed._click(g, 1, ox + 100, oy + 100)
    pump(50)
    assert window.stage.text_entry.get_visible()
    window.stage.text_entry.set_text("Login form")
    window.stage.commit_text_entry()
    assert doc.layers[-1].annotation.kind == "text" and doc.layers[-1].annotation.text == "Login form"
    _drag(window, "callout", 120, 120, 200, 200)
    assert window.stage.text_entry.get_visible()
    window.stage.text_entry.set_text("Click here")
    window.stage.commit_text_entry()
    a = doc.layers[-1].annotation
    assert a.kind == "callout" and a.text == "Click here" and (a.x2, a.y2) == (200, 200)
    window.state.tool = "text"
    ed._click(g, 1, ox + 10, oy + 10)
    window.stage.cancel_text_entry()
    assert doc.layers[-1].annotation.kind == "callout"      # cancelled entry adds nothing


def test_select_move_resize_delete_duplicate(window, tmp_path):
    _load_blank(window, tmp_path)
    doc, ed = window.document, window.editor
    _drag(window, "box", 100, 100, 200, 160)
    box = doc.layers[0]
    ed.select(None)
    _drag(window, "select", 150, 130, 170, 150)                   # click inside → select, drag → move
    assert ed.selected_id == box.id and box.annotation.rect == (120, 120, 100, 60)
    _drag(window, "select", 220, 180, 260, 220)                   # the se handle → resize
    assert box.annotation.rect == (120, 120, 140, 100)
    assert window.undo.undo_label == "Resize"
    window.activate_action("win.duplicate-layer", None); pump(30)
    assert len(doc.layers) == 2 and doc.layers[1].annotation.rect == (132, 132, 140, 100)
    window.activate_action("win.delete-layer", None); pump(30)
    assert len(doc.layers) == 1 and ed.selected_id is None
    window.state.colour = "#46a758"
    ed.select(box.id)
    window.state.colour = "#ffb224"
    assert box.annotation.style.colour == "#ffb224"               # palette recolours the selection


def test_strip_writes_settings_and_selected_layer(window, tmp_path):
    _load_blank(window, tmp_path)
    doc, ed, s = window.document, window.editor, window.settings
    window.state.tool = "arrow"
    pump(30)
    props = window.header.props
    props.width_spin.set_value(9)
    props.shadow.set_active(True)
    assert s.tools["arrow"].width == 9 and s.tools["arrow"].shadow is True
    assert "width_arrow=9" in s.path.read_text()
    _drag(window, "arrow", 10, 10, 100, 100)
    a = doc.layers[0].annotation
    assert a.style.width == 9 and a.style.shadow
    window.state.tool = "select"
    ed.select(doc.layers[0].id)
    window.state.tool = "arrow"   # strip shows arrow settings; selection cleared by tool change
    assert ed.selected_id is None
    window.state.tool = "select"; ed.select(doc.layers[0].id)
    props.width_spin.set_value(2)
    assert s.tools["arrow"].width == 2 and a.style.width == 2
    window.state.tool = "pixelate"
    pump(30)
    assert props.mode.get_first_child().get_active()
    props.mode.get_last_child().set_active(True)
    assert window.state.tool == "blur"



def test_shortcuts_never_interfere_with_typing(window, tmp_path):
    from gi.repository import Gdk
    from linscreencapture.app.shortcuts import TOOL_KEYS
    _load_blank(window, tmp_path)
    r, ed = window.shortcuts, window.editor
    window.state.tool = "text"
    ed._click(_Gesture(), 1, *[c + 50 for c in window.stage.image_origin()])
    pump(50)
    assert window.stage.text_entry.get_visible() and window.get_focus() is not None
    for key in TOOL_KEYS:                                   # typing a, b, c … must not switch tools
        assert r.handle(key, 0) is False
    assert r.handle(Gdk.KEY_Delete, 0) is False and r.handle(Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK) is False
    assert window.state.tool == "text"
    window.stage.cancel_text_entry()
    window.stage.canvas.grab_focus()
    pump(30)
    assert r.handle(Gdk.KEY_a, 0) is True and window.state.tool == "arrow"
    assert r.handle(Gdk.KEY_A, Gdk.ModifierType.SHIFT_MASK) is False   # Shift+letter is not a tool key
    # a focused spin button in the header strip keeps digits and Enter, but tool letters and
    # editing chords still work and hand the focus back to the canvas
    spin = window.header.props.width_spin
    spin.grab_focus()
    pump(30)
    assert r.handle(Gdk.KEY_5, 0) is False and r.handle(Gdk.KEY_Return, 0) is False
    assert r.handle(Gdk.KEY_b, 0) is True and window.state.tool == "box"
    pump(30)
    assert window.get_focus() is window.stage.canvas
    spin.grab_focus(); pump(30)
    assert r.handle(Gdk.KEY_Escape, 0) is True and window.get_focus() is window.stage.canvas
    window.state.tool = "arrow"
    window.stage.canvas.grab_focus(); pump(30)
    # editing chords route to window actions only when nothing editable has focus
    _drag(window, "box", 10, 10, 80, 60)
    assert len(window.document.layers) == 1 and ed.selected_id is not None
    assert r.handle(Gdk.KEY_d, Gdk.ModifierType.CONTROL_MASK) is True
    pump(30); assert len(window.document.layers) == 2
    assert r.handle(Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK) is True
    pump(30); assert len(window.document.layers) == 1
    assert r.handle(Gdk.KEY_Z, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK) is True
    pump(30); assert len(window.document.layers) == 2
    ed.select(window.document.layers[0].id)
    assert r.handle(Gdk.KEY_Escape, 0) is True and ed.selected_id is None   # Escape clears the selection
    assert r.handle(Gdk.KEY_Escape, 0) is False                            # nothing selected: not consumed
    ed.select(window.document.layers[0].id)
    assert r.handle(Gdk.KEY_Delete, 0) is True
    pump(30); assert len(window.document.layers) == 1
    # mid-drag, tool letters are swallowed rather than switching tools
    ed._mode = "draw"
    assert r.handle(Gdk.KEY_l, 0) is True and window.state.tool == "box"
    ed._mode = None
    # with the Library open, Delete targets the library and Escape closes it
    window.activate_action("win.library", None); pump(50)
    assert r.handle(Gdk.KEY_a, 0) is True and window.state.tool == "box"
    assert r.handle(Gdk.KEY_Escape, 0) is True
    pump(50); assert not window.state.library



def test_crop_flatten_save_and_image_ops(window, tmp_path):
    _load_blank(window, tmp_path, (300, 200))
    doc, ed = window.document, window.editor
    _drag(window, "box", 50, 50, 150, 120)
    _drag(window, "crop", 40, 40, 200, 160)
    assert ed.crop_rect == (40, 40, 160, 120)
    window.activate_action("win.crop-apply", None); pump(100)
    assert (doc.width, doc.height) == (160, 120) and doc.layers[0].annotation.rect == (10, 10, 100, 70)
    assert ed.crop_rect is None and window.undo.undo_label == "Crop"
    window.image_op("rotate", 90); pump(50)
    assert (doc.width, doc.height) == (120, 160)
    window.image_op("scale", 60, 80); pump(50)
    assert (doc.width, doc.height) == (60, 80)
    window.image_op("adjust", {"brightness": 40, "contrast": 0, "grayscale": True, "invert": False}); pump(50)
    assert window.undo.depth == 5 and doc.dirty
    window.flatten_now(); pump(50)
    assert doc.layers == [] and window.undo.undo_label == "Flatten"
    window.activate_action("win.undo", None); pump(50)
    assert len(doc.layers) == 1
    # save in place, then the subtitle reads saved
    window.activate_action("win.save", None); pump(100)
    assert not doc.dirty and "saved" in window.header.subtitle.get_label()
    from PIL import Image
    assert Image.open(doc.path).size == (60, 80)


def test_paste_and_eyedropper(window, tmp_path):
    from gi.repository import Gdk, GLib
    import cairo
    _load_blank(window, tmp_path, (200, 150))
    doc, ed = window.document, window.editor
    # a red 20x20 texture pasted as an image layer, centred and selected
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20)
    cr = cairo.Context(s); cr.set_source_rgb(1, 0, 0); cr.paint(); s.flush()
    tex = Gdk.MemoryTexture.new(20, 20, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(s.get_data())), s.get_stride())
    window.paste_texture(tex); pump(50)
    a = doc.layers[-1].annotation
    assert a.kind == "image" and a.rect == (90, 65, 20, 20) and ed.selected_id == doc.layers[-1].id
    assert window.state.tool == "select"
    # eyedropper samples the composite under the click
    window.activate_action("win.eyedropper", None)
    assert ed.eyedropper
    ox, oy = window.stage.image_origin()
    ed._click(_Gesture(), 1, ox + 100, oy + 75)
    assert window.state.colour == "#ff0000" and not ed.eyedropper
    ed._click(_Gesture(), 1, ox + 5, oy + 5)   # a plain click now, no sampling
    assert window.state.colour == "#ff0000"
    # pasting with no document makes a new one
    window.clear_document(); pump(30)
    window.paste_texture(tex); pump(50)
    assert window.document is not None and window.document.width == 20 and window.document.path is None


def test_discard_prompts_only_when_dirty(window, tmp_path):
    _load_blank(window, tmp_path)
    window.activate_action("win.discard", None); pump(100)
    assert window.document is None                  # saved document: cleared without a prompt
    _load_blank(window, tmp_path)
    _drag(window, "box", 10, 10, 60, 60)
    assert window.document.dirty
    window.activate_action("win.discard", None); pump(150)
    assert window.document is not None              # dirty: the prompt is up, nothing cleared yet
    for w in list(window.get_application().get_windows()) + [window]:
        pass
    # close any open Adw dialog by answering it through the API
    from gi.repository import Adw
    dlg = Adw.Dialog.get_visible_dialogs if hasattr(Adw.Dialog, "get_visible_dialogs") else None
    window.clear_document()


def test_undo_works_with_focus_in_a_header_spin(window, tmp_path):
    """Regression: after adjusting Width, Ctrl+Z used to be swallowed by the spin's text field."""
    from gi.repository import Gdk
    from linscreencapture.app.shortcuts import ShortcutRouter
    _load_blank(window, tmp_path)
    _drag(window, "box", 10, 10, 80, 60)
    assert len(window.document.layers) == 1
    window.header.props.width_spin.grab_focus(); pump(30)
    r = ShortcutRouter(window)
    assert r.handle(Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK) is True
    pump(30)
    assert len(window.document.layers) == 0 and window.get_focus() is window.stage.canvas


def test_click_on_empty_stage_drops_the_tool(window, tmp_path):
    _load_blank(window, tmp_path)
    _drag(window, "box", 10, 10, 80, 60)
    window.state.tool = "arrow"
    window.editor.select(window.document.layers[0].id)
    pump(30)                                     # lets the post-drag click suppression lapse
    window.editor.clicked_outside()
    assert window.state.tool == "select" and window.editor.selected_id is None
    assert not window.stage.point_in_image(-5, -5)


def test_paste_text_becomes_a_text_layer(window, tmp_path):
    _load_blank(window, tmp_path)
    window.paste_text("Pasted from a web page\r\nsecond line")
    pump(30)
    layer = window.document.layers[-1]
    assert layer.annotation.kind == "text" and layer.annotation.text == "Pasted from a web page\nsecond line"
    assert window.state.tool == "select" and window.editor.selected_id == layer.id
    x, y, w, h = layer.annotation.rect
    assert 0 <= x < window.document.width and 0 <= y < window.document.height


def test_copy_then_paste_duplicates_a_layer(window, tmp_path):
    _load_blank(window, tmp_path)
    _drag(window, "box", 10, 10, 80, 60)
    window.editor.select(window.document.layers[0].id)
    window.activate_action("win.copy", None); pump(50)
    assert window._layer_clip is not None
    window.activate_action("win.paste", None); pump(50)
    assert [l.annotation.kind for l in window.document.layers] == ["box", "box"]
    assert window.document.layers[1].annotation.x1 == window.document.layers[0].annotation.x1 + 12


def test_delayed_capture_is_a_toggle(window):
    act = window.lookup_action("capture-delayed")
    assert act is not None and act.get_state().get_boolean() is False
    window.activate_action("win.capture-delayed", None)
    assert act.get_state().get_boolean() is True
    window.activate_action("win.capture-delayed", None)
    assert act.get_state().get_boolean() is False
    modes = window.lookup_action("capture-mode")
    assert modes.get_state().get_string() == "region"        # the mode is untouched by the delay toggle


def test_opacity_control_writes_per_tool_setting(window, settings):
    props = window.header.props
    window.state.tool = "box"; pump(30)
    props.opacity_scales[0].set_value(0.5)
    assert settings.tools["box"].opacity == 0.5 and settings.tools["arrow"].opacity == 1.0
    assert settings.tool_style("box").opacity == 0.5 and settings.tool_style("marker").opacity == 0.4
    window.state.tool = "marker"; pump(30)
    assert all(abs(sc.get_value() - 0.4) < 1e-6 for sc in props.opacity_scales)


def test_clipboard_image_detection_accepts_texture_subclasses(window, tmp_path):
    """Local copies are offered as GdkMemoryTexture (a subclass), other apps as image/* MIME types."""
    from gi.repository import Gdk
    from linscreencapture.services.clipboard import texture_from_surface
    import cairo
    local = Gdk.ContentProvider.new_for_value(texture_from_surface(cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4)))
    assert window._holds_image(local.ref_formats()) is True
    assert window._holds_image(Gdk.ContentFormats.new(["image/png"])) is True
    assert window._holds_image(Gdk.ContentFormats.new(["text/plain"])) is False


# ---- review round 2 (2026-10-13): library controls, select all, tray, eraser, pan, tooltips -----------------
def test_tooltips_carry_the_shortcut_under_the_caption(window):
    tips = {b.get_tooltip_text() for b in _buttons(window.tool_rail) + _buttons(window.panel_rail)}
    assert "Arrow\nA" in tips and "Eraser (clears to transparent)\nE" in tips and "Hand · drag to pan the view\nH" in tips
    assert "Capture a new screenshot\nCtrl+N" in tips and "Library\nCtrl+L" in tips and "Save\nCtrl+S" in tips
    for b in _buttons(window.tool_rail):
        assert "\n" not in (b.get_tooltip_text() or "").split("\n", 1)[0]      # one caption line, key underneath


def test_select_all_then_copy_and_delete(window, tmp_path):
    _load_blank(window, tmp_path)
    _drag(window, "box", 10, 10, 80, 60)
    _drag(window, "arrow", 20, 20, 120, 90)
    window.state.tool = "pen"
    window.activate_action("win.select-all", None); pump(30)
    ed = window.editor
    assert ed.all_selected and ed.selected_id is None and window.state.tool == "select"
    window.activate_action("win.copy", None); pump(50)
    assert window._layer_clip is None and len(window.clips) == 1          # the whole image went to the tray
    assert window.clips.entries[0].width == window.document.width
    window.activate_action("win.delete-layer", None); pump(30)
    assert window.document.layers == [] and not ed.all_selected
    window.activate_action("win.undo", None); pump(30)
    assert [l.annotation.kind for l in window.document.layers] == ["box", "arrow"]
    ed.select(window.document.layers[0].id)
    assert not ed.all_selected                                               # a plain selection ends select-all


def test_clip_history_and_tray(window, tmp_path):
    import cairo
    from linscreencapture.services.clip_history import ClipHistory
    h = ClipHistory(limit=3, watch_clipboard=False)              # the history itself keeps up to ``limit``
    s1 = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 6)
    s2 = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 4)
    e1 = h.push(s1, "one"); h.push(s1, "one again")
    assert len(h) == 1 and h.entries[0] is e1 and e1.label == "one again"   # same pixels are not repeated
    e2 = h.push(s2, "two")
    for n in range(3):
        h.push(cairo.ImageSurface(cairo.FORMAT_ARGB32, 3 + n, 3), f"x{n}")
    assert len(h) == 3 and e2 not in h.entries and h.is_current(h.entries[0])
    h.remove(h.entries[0])
    assert len(h) == 2 and h._current is None
    # the window's tray follows the window's history
    tray = window.tool_rail.tray
    assert tray.get_height() == 116 and len(tray.slots) == 4 and not tray.slots[0].get_sensitive()   # 2 × 2 grid
    assert len(window.clips.entries) == 0 and window.clips.limit == 4
    _load_blank(window, tmp_path)
    window.activate_action("win.copy", None); pump(50)
    assert tray.slots[0].get_sensitive() and "current" in tray.slots[0].get_css_classes()
    assert tray.slots[0].get_tooltip_text().startswith("blank.png")
    tray.slots[0].popup(); pump(150)                       # each slot is a MenuButton with its own preview
    assert tray.preview is tray.previews[0] and tray.preview.get_visible()
    assert tray.preview.picture.get_paintable() is window.clips.entries[0].preview
    assert window.clips.entries[0].preview.get_width() <= 320 and window.clips.entries[0].preview.get_height() <= 200
    assert tray.preview.entry is window.clips.entries[0]
    tray.preview.activate_action("clip.delete", None); pump(50)
    assert len(window.clips) == 0 and not tray.slots[0].get_sensitive()
    assert window.tool_rail.tray_button.tray.slots[0].get_sensitive() is False     # collapsed rail shares the history


def test_eraser_clears_to_transparent_and_png_keeps_alpha(window, tmp_path):
    from PIL import Image
    _load_blank(window, tmp_path)
    doc = window.document
    window.state.tool = "eraser"
    ox, oy = window.stage.image_origin()
    g = _Gesture()
    ed = window.editor
    ed._drag_begin(g, ox + 20, oy + 40); ed._drag_update(g, 60, 0); ed._drag_end(g, 60, 0); pump(30)
    assert [l.annotation.kind for l in doc.layers] == ["eraser"]
    assert doc.layers[0].annotation.style.width == 24                      # the eraser's own default width
    flat = doc.flatten(); flat.flush()
    data = flat.get_data(); st = flat.get_stride()
    assert data[40 * st + 50 * 4 + 3] == 0                                 # under the stroke: transparent
    assert data[5 * st + 5 * 4 + 3] == 255                                 # away from it: untouched
    out = tmp_path / "erased.png"
    doc.save(str(out))
    with Image.open(out) as img:
        assert img.mode == "RGBA" and img.getpixel((50, 40))[3] == 0 and img.getpixel((5, 5))[3] == 255
    jpg = tmp_path / "erased.jpg"
    doc.save(str(jpg))
    with Image.open(jpg) as img:
        assert img.mode == "RGB" and img.getpixel((50, 40))[0] > 240       # transparent lands on white in JPEG
    assert doc.layers[-1].badge == "ERASER"


def test_hand_space_and_middle_button_pan_the_view(window, tmp_path):
    from gi.repository import Gdk
    from linscreencapture.app.shortcuts import ShortcutRouter
    _load_blank(window, tmp_path, (2000, 1600))
    window.state.zoom = 2.0; pump(100)
    st = window.stage
    h, v = st.scroller.get_hadjustment(), st.scroller.get_vadjustment()
    h.set_value(300); v.set_value(300); pump(30)
    ed = window.editor
    window.state.tool = "hand"
    g = _Gesture(start=(500, 400))
    ed._drag_begin(g, 500, 400); ed._drag_update(g, 40, -25); pump(30)
    assert ed._mode == "pan" and abs(h.get_value() - 260) < 1 and abs(v.get_value() - 325) < 1
    ed._drag_end(g, 40, -25); pump(30)
    assert len(window.document.layers) == 0                                  # panning never draws
    window.state.tool = "box"
    r = ShortcutRouter(window)
    assert r.handle(Gdk.KEY_space, 0) is True and ed.space_pan             # Space is taken (never toggles a rail)
    ed._drag_begin(g, 500, 400); assert ed._mode == "pan"; ed._drag_end(g, 0, 0)
    r.released(Gdk.KEY_space); assert not ed.space_pan
    st._pan_begin(None, 0, 0); st._pan_update(None, -50, 10); pump(30)     # middle button on the scroller
    assert abs(h.get_value() - 310) < 1 and abs(v.get_value() - 315) < 1
    assert window.state.tool == "box"


def test_library_group_copy_duplicate_delete(window, tmp_path):
    from PIL import Image
    folder = tmp_path / "pics"; folder.mkdir(exist_ok=True)
    for n in range(3):
        Image.new("RGBA", (20 + n, 10), (200, 30, 30, 255)).save(folder / f"shot{n}.png")
    window.captures.scan(); pump(600)
    window.activate_action("win.library", None); pump(100)
    lib = window.stage.library
    assert isinstance(lib.selection, Gtk.MultiSelection) and lib.captures.store.get_n_items() == 3
    window.activate_action("win.library-select-all", None); pump(30)
    assert len(lib.selected_entries) == 3 and "3 of 3 selected" in lib.summary.get_label()
    window.activate_action("win.library-duplicate", None); pump(600)
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["shot0 copy.png", "shot0.png", "shot1 copy.png", "shot1.png", "shot2 copy.png", "shot2.png"]
    lib.selection.unselect_all(); lib.selection.select_item(0, True); pump(30)
    window.activate_action("win.library-copy", None); pump(50)
    assert len(window.clips) >= 1 and window.clips.entries[0].label == lib.selected.name
    from gi.repository import Gdk
    fmts = Gdk.Display.get_default().get_clipboard().get_formats()
    assert window._holds_image(fmts) and fmts.contain_mime_type("text/uri-list")
    lib.selection.select_all(); pump(30)
    window.activate_action("win.library-copy", None); pump(50)
    assert not window._holds_image(Gdk.Display.get_default().get_clipboard().get_formats())   # several: files only
    lib.activated_entry = lib.selection.get_item(1)
    window.activate_action("win.library-open", None); pump(200)
    assert window.document is not None and window.document.name == lib.selection.get_item(1).name
    assert not window.state.library


def test_x11_grab_is_fast_and_delay_defaults_off(window):
    import os, time
    from linscreencapture.backends.x11 import X11Backend, grab_root_libx11
    assert window.lookup_action("capture-delayed").get_state().get_boolean() is False
    assert window.lookup_action("capture-mode").get_state().get_string() == "region"
    if os.environ.get("XDG_SESSION_TYPE", "x11") == "x11" and os.environ.get("DISPLAY"):
        t0 = time.monotonic(); s = grab_root_libx11(); dt = time.monotonic() - t0
        assert s.get_width() > 0 and dt < 1.0, f"libX11 grab took {dt:.2f} s"


def test_duplicate_path_names(tmp_path):
    from linscreencapture.services.file_store import duplicate_path, duplicate_file
    f = tmp_path / "a.png"; f.write_bytes(b"x")
    assert duplicate_path(str(f)) == str(tmp_path / "a copy.png")
    duplicate_file(str(f))
    assert duplicate_path(str(f)) == str(tmp_path / "a copy 2.png")


def test_area_tools_mark_copy_clear_and_crop(window, tmp_path):
    from gi.repository import Gdk
    from linscreencapture.app.shortcuts import ShortcutRouter
    _load_blank(window, tmp_path, (300, 200))
    doc, ed = window.document, window.editor
    # Box area: drag, Ctrl+C copies just that region (and feeds the tray), Delete clears it to transparent
    _drag(window, "area_box", 20, 30, 120, 90)
    assert ed.area is not None and ed.area.shape == "box" and ed.area.rect == (20, 30, 100, 60)
    window.activate_action("win.copy", None); pump(50)
    assert window.clips.entries[0].width == 100 and window.clips.entries[0].height == 60
    window.activate_action("win.delete-layer", None); pump(30)
    assert ed.area is None and [l.annotation.kind for l in doc.layers] == ["cutout"]
    flat = doc.flatten(); flat.flush(); d = flat.get_data(); st = flat.get_stride()
    assert d[50 * st + 60 * 4 + 3] == 0 and d[10 * st + 10 * 4 + 3] == 255
    window.activate_action("win.undo", None); pump(30)
    assert doc.layers == []
    # Round area: Shift keeps it round; Escape drops it; switching tools drops it too
    _drag(window, "area_round", 10, 10, 90, 50, shift=True)
    assert ed.area.shape == "round" and ed.area.rect[2] == ed.area.rect[3] == 80
    r = ShortcutRouter(window)
    assert r.handle(Gdk.KEY_Escape, 0) is True and ed.area is None
    _drag(window, "area_round", 10, 10, 90, 50); window.state.tool = "box"; pump(30)
    assert ed.area is None
    # Point chain: clicks join points; Backspace drops one; a click on the first point closes; Enter crops
    window.state.tool = "area_points"; pump(30)
    ox, oy = window.stage.image_origin()
    for x, y in ((40, 20), (140, 20), (200, 200), (100, 120)):
        ed._click(None, 1, ox + x, oy + y)
    assert len(ed._chain) == 4
    assert r.handle(Gdk.KEY_BackSpace, 0) is True and len(ed._chain) == 3
    ed._click(None, 1, ox + 42, oy + 22)                       # within 9 px of the first point: closes
    assert ed.area is not None and ed.area.shape == "points" and len(ed.area.points) == 3 and ed._chain == []
    assert r.handle(Gdk.KEY_Return, 0) is True; pump(50)
    assert (doc.width, doc.height) == (160, 180) and doc.layers == [] and ed.area is None   # bbox of the triangle
    d = doc.base.get_data(); st = doc.base.get_stride()
    assert d[2 * st + 50 * 4 + 3] == 255 and d[170 * st + 2 * 4 + 3] == 0         # inside near the top edge · outside corner
    window.activate_action("win.undo", None); pump(30)
    assert (doc.width, doc.height) == (300, 200)


def test_selection_frame_is_optional(window, settings):
    assert settings.selection_frame is False                        # handles only, by default
    settings.selection_frame = True; settings.save()
    from linscreencapture.model.settings import Settings
    assert Settings.load(root=settings.root).selection_frame is True
    window.settings_changed("selection_frame", False)               # the dialog's live hook redraws the stage


def test_pasted_image_resizes_like_an_image_editor(window, tmp_path):
    from gi.repository import Gdk, GLib
    import cairo
    from linscreencapture.app import tools
    _load_blank(window, tmp_path, (400, 300))
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 40, 20)
    cairo.Context(s).paint(); s.flush()
    tex = Gdk.MemoryTexture.new(40, 20, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(s.get_data())), s.get_stride())
    window.paste_texture(tex); pump(50)
    doc, ed = window.document, window.editor
    a = doc.layers[-1].annotation
    assert a.rect == (180, 140, 40, 20)
    # corners keep proportions, Shift stretches freely, Ctrl resizes about the centre, edges stretch one side
    assert tools.handle_changes(a, "se", 260, 150) == {"x1": 180, "y1": 140, "x2": 260, "y2": 180}
    assert tools.handle_changes(a, "se", 260, 150, shift=True) == {"x1": 180, "y1": 140, "x2": 260, "y2": 150}
    assert tools.handle_changes(a, "nw", 160, 0) == {"x1": -100, "y1": 0, "x2": 220, "y2": 160}   # height x8, width follows
    assert tools.handle_changes(a, "e", 240, 999) == {"x1": 180, "y1": 140, "x2": 240, "y2": 160}
    assert tools.handle_changes(a, "se", 240, 150, ctrl=True) == {"x1": 160, "y1": 130, "x2": 240, "y2": 170}
    ch = tools.handle_changes(a, "se", 0, 0)                   # never inside out: stops at the minimum
    assert ch["x1"] == 180 and ch["x2"] - ch["x1"] >= tools.MIN_IMAGE_PX
    # the header strip shows the image controls, and W / H / % / 100 % / Fit / arrows resize and move it
    props = window.header.props
    assert props.sets.get_visible_child_name() == "image"
    assert (props.img_w.get_value(), props.img_h.get_value(), props.img_scale.get_value()) == (40, 20, 100)
    props.img_w.set_value(80); pump(20)
    assert a.rect == (180, 140, 80, 40) and props.img_scale.get_value() == 200
    props.img_lock.set_active(False)
    props.img_h.set_value(10); pump(20)
    assert a.rect == (180, 140, 80, 10)
    props._image_scale(100); pump(20)
    assert a.rect == (180, 140, 40, 20)
    assert ed.fit_selected()
    x, y, w, h = a.rect                                        # fitted with its drop shadow inside the page
    bx, by, bw, bh = a.bounding_box()
    assert (doc.width, doc.height) == (400, 300) and w / h == 2 and w > 300
    assert bx >= 0 and by >= 0 and bx + bw <= 400 and by + bh <= 300
    window.undo.undo(); pump(20)
    assert a.rect == (180, 140, 40, 20)
    assert ed.nudge_selected(-10, 1) and a.rect == (170, 141, 40, 20)


def test_drawing_preview_is_full_colour_like_the_committed_layer(window, tmp_path):
    """The arrow being dragged out is not faded (it was capped at 60 % opacity until release)."""
    import cairo
    _load_blank(window, tmp_path)
    ed = window.editor
    window.state.tool = "line"
    ox, oy = window.stage.image_origin()
    g = _Gesture()
    ed._drag_begin(g, ox + 20, oy + 100)
    ed._drag_update(g, 300, 0)                       # still dragging: only the preview exists
    assert ed.preview is not None and not window.document.layers

    def alpha_at(paint):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 400)
        paint(cairo.Context(surf))
        surf.flush()
        stride = surf.get_stride()
        return surf.get_data()[100 * stride + 170 * 4 + 3]      # middle of the line, alpha byte

    ed.preview.style.shadow = False
    previewed = alpha_at(lambda cr: ed._draw_overlay(cr, 0, 0, 1.0))
    ed._drag_end(g, 300, 0)
    layer = window.document.layers[-1].annotation
    layer.style.shadow = False
    from linscreencapture.model.annotations import draw
    committed = alpha_at(lambda cr: draw(layer, cr, None))
    assert previewed == committed == 255


def _texture(w, h, rgba=(0, 0.6, 0, 1)):
    from gi.repository import Gdk, GLib
    import cairo
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(s); cr.set_source_rgba(*rgba); cr.paint(); s.flush()
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(s.get_data())), s.get_stride())


def test_a_paste_bigger_than_the_page_grows_it_at_full_size(window, tmp_path):
    from linscreencapture.model.document import EXPAND_PADDING
    _load_blank(window, tmp_path, (400, 300))
    window.paste_texture(_texture(600, 200)); pump(50)
    doc = window.document
    a = doc.layers[-1].annotation
    assert a.style.shadow                                       # a pasted image has a drop shadow by default
    x, y, w, h = a.rect
    bx, by, bw, bh = a.bounding_box()
    assert (w, h) == (600, 200)                                 # 1:1, not shrunk to the page
    assert doc.width == round(bw) + 2 * EXPAND_PADDING and doc.height == 300
    assert bx == EXPAND_PADDING and bx + bw == doc.width - EXPAND_PADDING
    window.undo.undo(); pump(20)
    assert (doc.width, doc.height) == (400, 300) and not doc.layers   # one Ctrl+Z: paste and growth together


def test_moving_an_image_past_the_edge_grows_the_page_and_shifts_every_layer(window, tmp_path):
    from linscreencapture.model.document import EXPAND_PADDING
    _load_blank(window, tmp_path, (400, 300))
    _drag(window, "arrow", 20, 20, 120, 60)
    arrow = window.document.layers[-1].annotation
    window.paste_texture(_texture(100, 50)); pump(50)
    doc, ed = window.document, window.editor
    img = doc.layers[-1].annotation
    assert (doc.width, doc.height) == (400, 300)                # fits: no growth
    ed.nudge_selected(-200, 0); pump(20)                         # past the left edge
    bx = img.bounding_box()[0]
    assert bx == EXPAND_PADDING and doc.width > 400
    grown = doc.width - 400
    assert (arrow.x1, arrow.y1) == (20 + grown, 20)              # the arrow kept its place on the old page
    window.undo.undo(); pump(20)
    assert doc.width == 400 and (arrow.x1, arrow.y1) == (20, 20) and img.rect[0] == 150


def test_shadow_switch_on_step_and_image_strips(window, tmp_path):
    _load_blank(window, tmp_path, (400, 300))
    props = window.header.props
    window.state.tool = "step"; pump(20)
    assert props.sets.get_visible_child_name() == "step" and props.step_shadow is not None
    props.step_shadow.set_active(True); pump(20)
    assert window.settings.tools["step"].shadow and window.editor.style_for("step").shadow
    window.paste_texture(_texture(60, 40)); pump(50)
    img = window.document.layers[-1].annotation
    assert props.sets.get_visible_child_name() == "image" and props.img_shadow.get_active()
    props.img_shadow.set_active(False); pump(20)
    assert not img.style.shadow and not window.settings.tools["image"].shadow
    window.undo.undo(); pump(20)
    assert img.style.shadow


def test_rotating_a_pasted_image_from_the_strip_and_the_canvas_handle(window, tmp_path):
    from linscreencapture.app import tools
    _load_blank(window, tmp_path, (400, 300))
    window.paste_texture(_texture(100, 40)); pump(50)
    doc, ed, props = window.document, window.editor, window.header.props
    img = doc.layers[-1].annotation
    window.activate_action("win.layer-rotate-right", None); pump(20)
    assert img.angle == 90 and props.img_angle.get_value() == 90
    props.img_angle.set_value(-30); pump(20)
    assert img.angle == -30
    window.activate_action("win.undo", None); pump(20)
    assert img.angle == 90 and props.img_angle.get_value() == 90
    # the round handle above the picture: drag it a quarter turn back (Shift snaps to 15°)
    ox, oy = window.stage.image_origin()
    hx, hy = tools.handles_for(img, window.state.zoom)["rotate"]
    cx, cy = img.rect[0] + img.rect[2] / 2, img.rect[1] + img.rect[3] / 2
    g = _Gesture(shift=True)
    window.state.tool = "select"
    ed._drag_begin(g, ox + hx, oy + hy)
    assert ed._mode == "handle:rotate"
    ed._drag_update(g, cx - hx, (cy - 50) - hy)            # straight above the centre → 0°
    ed._drag_end(g, cx - hx, (cy - 50) - hy); pump(20)
    assert img.angle == 0 and window.undo.undo_label == "Rotate"


def _page_dialog(window):
    window.activate_action("win.page-settings", None); pump(150)
    return window.page_dialog


def test_page_dialog_sets_size_anchor_and_fill_as_one_undo_step(window, tmp_path):
    from gi.repository import Gdk
    _load_blank(window, tmp_path, (400, 300))
    _drag(window, "arrow", 20, 20, 120, 60)
    arrow = window.document.layers[-1].annotation
    doc = window.document
    dlg = _page_dialog(window)
    assert (dlg.width.get_value(), dlg.height.get_value()) == (400, 300) and dlg.anchor == (0.5, 0.5)
    assert not dlg.fill.get_active()
    dlg.width.set_value(500); dlg.height.set_value(340)
    dlg.set_anchor(0)                                           # the picture stays top-left
    c = Gdk.RGBA(); c.parse("#336699")
    dlg.fill_colour.set_rgba(c); pump(20)                       # choosing a colour turns the fill on
    assert dlg.fill.get_active()
    assert (doc.width, doc.background) == (400, None)           # nothing changes before Apply
    dlg.apply(); pump(50)
    assert (doc.width, doc.height, doc.background) == (500, 340, "#336699")
    assert arrow.x1 == 20                                        # anchored top-left: layers did not move
    assert window.settings.page_fill == "#336699" and window.undo.undo_label == "Page settings"
    window.activate_action("win.undo", None); pump(20)
    assert (doc.width, doc.height, doc.background) == (400, 300, None)   # one step undid both


def test_page_dialog_keeps_proportions_and_centres_by_default(window, tmp_path):
    _load_blank(window, tmp_path, (400, 200))
    _drag(window, "arrow", 20, 20, 120, 60)
    arrow = window.document.layers[-1].annotation
    dlg = _page_dialog(window)
    dlg.keep.set_active(True)
    dlg.width.set_value(600)
    assert dlg.height.get_value() == 300
    dlg.apply(); pump(50)
    assert (window.document.width, window.document.height) == (600, 300) and arrow.x1 == 120


def test_page_dialog_stage_colour_and_reset(window, tmp_path):
    from gi.repository import Gdk
    _load_blank(window, tmp_path, (200, 100))
    dlg = _page_dialog(window)
    c = Gdk.RGBA(); c.parse("#102030")
    dlg.stage_colour.set_rgba(c); dlg.apply(); pump(50)
    assert window.settings.stage_colour == "#102030" and window.stage.stage_colour == "#102030"
    assert not window.undo.can_undo                              # a setting, not an edit of the image
    dlg = _page_dialog(window)
    dlg._reset_stage(); dlg.apply(); pump(50)
    assert window.settings.stage_colour == "" and window.stage.stage_colour == ""


def test_page_settings_needs_a_document(window):
    assert not window.lookup_action("page-settings").get_enabled()
    assert window.panel_rail.page_btn.get_action_name() == "win.page-settings"


def test_selection_handles_are_round(window, tmp_path):
    import cairo
    _load_blank(window, tmp_path, (400, 300))
    _drag(window, "box", 100, 100, 200, 160)
    window.state.tool = "select"
    window.editor.select(window.document.layers[-1].id); pump(20)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
    window.editor._draw_overlay(cairo.Context(surf), 0, 0, 1.0)
    surf.flush()
    def alpha(x, y):
        return surf.get_data()[y * surf.get_stride() + x * 4 + 3]
    assert alpha(100, 100) > 0                             # the nw handle's centre
    assert alpha(104, 104) == 0                            # its square corner would be painted; a round one is not


def test_a_selected_image_strip_never_widens_the_window(window, tmp_path):
    _load_blank(window, tmp_path, (400, 300))
    window.paste_texture(_texture(60, 40)); pump(50)
    window.editor.set_layer_angle(-20); pump(300)
    props = window.header.props
    assert props.sets.get_visible_child_name() == "image" and props.img_angle_label.get_label() == "-20°"
    assert window.get_width() == 1360                       # the strip scrolls in the header instead
    assert window.header.measure(Gtk.Orientation.HORIZONTAL, -1)[0] < 1000


def test_arrange_buttons_restack_the_selected_layer_with_undo(window, tmp_path):
    _load_blank(window, tmp_path, (400, 300))
    for x in (20, 40, 60):
        _drag(window, "box", x, x, x + 100, x + 80)
    doc, ed = window.document, window.editor
    a, b, c = doc.layers
    ed.select(a.id); pump(20)                                     # the bottom layer
    enabled = lambda w: window.lookup_action(f"layer-{w}").get_enabled()
    assert enabled("front") and enabled("forward") and not enabled("backward") and not enabled("back")
    window.activate_action("win.layer-forward", None); pump(20)
    assert doc.layers == [b, a, c] and ed.selected_id == a.id
    window.activate_action("win.layer-front", None); pump(20)
    assert doc.layers == [b, c, a] and not enabled("front") and enabled("back")
    assert window.undo.undo_label == "Bring to front"
    window.activate_action("win.undo", None); pump(20)
    assert doc.layers == [b, a, c]
    ed.select(None); pump(20)
    assert not any(enabled(w) for w in ("front", "forward", "backward", "back"))
    assert [btn.get_action_name() for btn in window.panel_rail.arrange_buttons] == [
        "win.layer-back", "win.layer-backward", "win.layer-forward", "win.layer-front"]      # low to high


def test_ctrl_page_keys_and_ctrl_click_pick_and_restack(window, tmp_path):
    from gi.repository import Gdk
    _load_blank(window, tmp_path, (400, 300))
    _drag(window, "box", 50, 50, 150, 150)
    _drag(window, "box", 60, 60, 160, 160)                       # on top of the first
    doc, ed, r = window.document, window.editor, window.shortcuts
    low, top = doc.layers
    window.state.tool = "select"
    ox, oy = window.stage.image_origin()
    ed._drag_begin(_Gesture(), ox + 100, oy + 100); ed._drag_end(_Gesture(), 0, 0)
    assert ed.selected_id == top.id                              # a plain click: the topmost
    ed._drag_begin(_Gesture(ctrl=True), ox + 100, oy + 100); ed._drag_end(_Gesture(ctrl=True), 0, 0)
    assert ed.selected_id == low.id                              # Ctrl+click: the one beneath
    assert r.handle(Gdk.KEY_Page_Up, Gdk.ModifierType.CONTROL_MASK) is True; pump(20)
    assert doc.layers == [top, low]
    assert r.handle(Gdk.KEY_Page_Down, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK) is True; pump(20)
    assert doc.layers == [low, top]


def _library_with(window, tmp_path, sizes):
    from PIL import Image
    folder = tmp_path / "pics"; folder.mkdir(exist_ok=True)
    for n, size in enumerate(sizes):
        Image.new("RGBA", size, (40 * n, 120, 200, 255)).save(folder / f"shot{n}.png")
    window.captures.scan(); pump(600)
    window.activate_action("win.library", None); pump(150)
    return window.stage.library, folder


def test_library_panel_replaces_the_editor_groups_and_follows_the_selection(window, tmp_path):
    lib, _folder = _library_with(window, tmp_path, [(40, 30), (50, 30), (60, 30)])
    pr, panel = window.panel_rail, window.panel_rail.library_panel
    assert pr.middle.get_visible_child_name() == "library" and pr.middle_collapsed.get_visible_child_name() == "library"
    by = {b.get_action_name(): b for b in panel.buttons}
    assert set(by) >= {"win.library-open", "win.library-combine", "win.library-copy", "win.library-duplicate",
                       "win.library-rename", "win.library-show", "win.library-delete", "win.library-select-all"}
    assert not by["win.library-open"].get_sensitive() and panel.info_name.get_label() == "Nothing selected"
    lib.selection.select_item(0, True); pump(30)
    assert by["win.library-rename"].get_sensitive() and not by["win.library-combine"].get_sensitive()
    assert "40 × 30 px" in panel.info_detail.get_label() or "60 × 30 px" in panel.info_detail.get_label()
    lib.select_all(); pump(30)
    assert by["win.library-combine"].get_sensitive() and not by["win.library-rename"].get_sensitive()
    assert panel.info_name.get_label() == "3 images selected"
    window.activate_action("win.library", None); pump(100)
    assert pr.middle.get_visible_child_name() == "editor"


def test_tags_from_the_panel_show_on_cells_filter_and_follow_renames(window, tmp_path):
    lib, folder = _library_with(window, tmp_path, [(40, 30), (50, 30)])
    panel = window.panel_rail.library_panel
    lib.selection.select_item(0, True); pump(30)
    first = lib.selected
    assert panel.add_tag("#Bug report") and window.tags.get(first.path) == ["Bug report"]
    assert [c.get_child().get_label() for c in _walk(panel.chips) if isinstance(c, Gtk.FlowBoxChild)] == ["Bug report  ×"]
    cell = next(c for c in lib._cells if c.entry is first)
    assert cell.tag_label.get_visible() and cell.tag_label.get_label() == "#Bug report"
    lib.search.set_text("bug"); lib._refilter(); pump(50)
    assert lib.filtered.get_n_items() == 1 and lib.filtered.get_item(0) is first
    lib.search.set_text(""); lib._refilter(); pump(50)
    new = window.rename_file(first.path, "renamed"); pump(600)
    assert new == str(folder / "renamed.png") and window.tags.get(new) == ["Bug report"] and window.tags.get(first.path) == []
    other = next(lib.filtered.get_item(n) for n in range(lib.filtered.get_n_items()) if lib.filtered.get_item(n).path != new)
    assert window.rename_file(new, other.name[:-4]) is None                # a name in use is refused
    lib.selection.unselect_all(); pump(10)
    i = next(n for n in range(lib.filtered.get_n_items()) if lib.filtered.get_item(n).path == new)
    lib.selection.select_item(i, True); pump(30)
    assert panel.remove_tag("bug report") and window.tags.get(new) == []


def test_combine_tiles_the_selection_side_by_side_as_layers(window, tmp_path):
    from linscreencapture.app.tiling import GAP, MARGIN
    lib, _folder = _library_with(window, tmp_path, [(120, 80), (100, 80)])
    lib.select_all(); pump(30)
    window.activate_action("win.library-combine", None); pump(150)
    dlg = window.combine_dialog
    assert window.document is None and len(dlg.ordered_paths) == 2           # organizer opens before combining
    dlg.apply(); pump(150)
    doc = window.document
    assert not window.state.library and len(doc.layers) == 2 and all(l.annotation.kind == "image" for l in doc.layers)
    (ax, ay, aw, ah), (bx, by, bw, bh) = (l.annotation.rect for l in doc.layers)
    assert ay == by == MARGIN and min(ax, bx) == MARGIN and abs(bx - ax) == (aw if ax < bx else bw) + GAP
    assert (doc.width, doc.height) == (2 * MARGIN + 220 + GAP, 2 * MARGIN + 80)
    assert not any(l.annotation.style.shadow for l in doc.layers) and doc.dirty
    assert window.header.title.get_label() == "Combined · 2 images"
    # the hidden Library panel must not widen the rail (it pushed the Library button and navigator off the edge)
    assert window.panel_rail.middle.measure(Gtk.Orientation.HORIZONTAL, -1)[1] <= 196


def test_combine_dialog_presets_freeform_drag_and_even_alignment(window, tmp_path):
    lib, _folder = _library_with(window, tmp_path, [(120, 80), (160, 100), (100, 140)])
    lib.select_all(); pump(30)
    window.activate_action("win.library-combine", None); pump(150)
    dlg = window.combine_dialog
    orig = list(dlg.ordered_paths)
    assert len(orig) == 3 and dlg.preset == "auto"

    # Switch preset to vertical column with custom gap and uniform edge alignment
    dlg.set_preset("column")
    dlg.gap_spin.set_value(20)
    dlg.match_switch.set_active(True); pump(50)
    assert dlg.preset == "column" and dlg.gap == 20 and dlg.match_size is True

    # Simulate freeform drag of thumbnail 0 onto thumbnail 2 on the live preview canvas
    cw, ch = dlg.canvas.get_width() or 600, dlg.canvas.get_height() or 420
    dlg._update_viewport(cw, ch)
    _pw, _ph, rects = dlg.layout_result
    sx = dlg._ox + (rects[0][0] + rects[0][2] / 2) * dlg._scale
    sy = dlg._oy + (rects[0][1] + rects[0][3] / 2) * dlg._scale
    tx = dlg._ox + (rects[2][0] + rects[2][2] / 2) * dlg._scale
    ty = dlg._oy + (rects[2][1] + rects[2][3] / 2) * dlg._scale
    dlg._drag_begin(None, sx, sy)
    dlg._drag_update(None, tx - sx, ty - sy)
    dlg._drag_end(None, tx - sx, ty - sy); pump(50)
    assert dlg.ordered_paths == [orig[1], orig[2], orig[0]]

    # Apply and verify the resulting editor layers align evenly in a column with 20 px gaps
    dlg.apply(); pump(150)
    doc = window.document
    assert len(doc.layers) == 3
    layer_rects = [l.annotation.rect for l in doc.layers]
    assert len({round(r[0]) for r in layer_rects}) == 1                     # all left edges align evenly
    assert len({round(r[2]) for r in layer_rects}) == 1                     # uniform widths when match_size is on
    assert round(layer_rects[1][1] - (layer_rects[0][1] + layer_rects[0][3])) == 20
    assert round(layer_rects[2][1] - (layer_rects[1][1] + layer_rects[1][3])) == 20


def test_library_and_combine_sorting_ascending_and_descending(window, tmp_path):
    import os
    lib, _folder = _library_with(window, tmp_path, [(100, 100), (200, 200), (150, 150)])
    # _library_with creates shot0 (oldest), shot1 (middle), shot2 (newest)
    newest_names = [lib.filtered.get_item(i).name for i in range(lib.filtered.get_n_items())]
    assert newest_names == ["shot2.png", "shot1.png", "shot0.png"]

    lib.set_sort_mode("oldest"); pump(30)
    assert [lib.filtered.get_item(i).name for i in range(lib.filtered.get_n_items())] == [
        "shot0.png", "shot1.png", "shot2.png"
    ]
    lib.set_sort_mode("name-desc"); pump(30)
    assert [lib.filtered.get_item(i).name for i in range(lib.filtered.get_n_items())] == [
        "shot2.png", "shot1.png", "shot0.png"
    ]

    lib.select_all(); pump(30)
    window.activate_action("win.library-combine", None); pump(150)
    dlg = window.combine_dialog
    dlg.sort_by("oldest"); pump(30)
    assert [os.path.basename(p) for p in dlg.ordered_paths] == ["shot0.png", "shot1.png", "shot2.png"]
    dlg.sort_by("newest"); pump(30)
    assert [os.path.basename(p) for p in dlg.ordered_paths] == ["shot2.png", "shot1.png", "shot0.png"]
    dlg.sort_by("largest"); pump(30)
    assert [os.path.basename(p) for p in dlg.ordered_paths] == ["shot1.png", "shot2.png", "shot0.png"]
    dlg.close(); pump(30)


def test_stage_canvas_expands_automatically_when_image_placed_off_frame(window, tmp_path):
    from PIL import Image
    from gi.repository import Gdk, GLib
    import io
    _load_blank(window, tmp_path, (300, 200))
    orig_cw = window.stage.canvas.get_content_width()
    orig_ch = window.stage.canvas.get_content_height()

    # Paste a small image layer, then move it far off the right & bottom edges of the frame
    buf = io.BytesIO()
    Image.new("RGBA", (120, 90), (200, 60, 60, 255)).save(buf, "PNG")
    window.paste_texture(Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue()))); pump(50)
    layer = window.document.layers[-1]
    window.editor.select(layer.id)
    window.editor.nudge_selected(400, 250); pump(50)

    assert window.document.width > 300 and window.document.height > 200
    assert window.stage.canvas.get_content_width() > orig_cw
    assert window.stage.canvas.get_content_height() > orig_ch

    # Undo shrinks both the document and the stage canvas back cleanly
    window.activate_action("win.undo", None); pump(50)
    assert (window.document.width, window.document.height) == (300, 200)
    assert (window.stage.canvas.get_content_width(), window.stage.canvas.get_content_height()) == (orig_cw, orig_ch)


def test_bezier_tool_draws_sculpts_handles_and_undoes(window, tmp_path):
    from gi.repository import Gdk
    from linscreencapture.app.tools import handles_for
    _load_blank(window, tmp_path, (400, 300))
    assert window.shortcuts.handle(Gdk.KEY_q, 0) is True
    assert window.state.tool == "bezier"

    _drag(window, "bezier", 40, 150, 300, 150)
    assert len(window.document.layers) == 1
    layer = window.document.layers[0]
    a = layer.annotation
    assert a.kind == "bezier" and len(a.points) == 2
    assert window.editor.selected_id == layer.id

    # Reshape cp1 handle directly while still in the bezier tool
    ox, oy = window.stage.image_origin()
    z = window.state.zoom
    cp1 = handles_for(a, z)["cp1"]
    g = _Gesture()
    window.editor._drag_begin(g, ox + cp1[0] * z, oy + cp1[1] * z)
    assert window.editor._mode == "handle:cp1"
    window.editor._drag_update(g, 0, -60 * z)
    window.editor._drag_end(g, 0, -60 * z); pump(30)
    assert a.points[0][1] < cp1[1] - 40

    window.activate_action("win.undo", None); pump(30)
    assert abs(a.points[0][1] - cp1[1]) < 1.0


def test_combine_needs_two_and_the_context_menu_selects_the_clicked_cell(window, tmp_path):
    lib, _folder = _library_with(window, tmp_path, [(40, 30), (50, 30), (60, 30)])
    lib.selection.select_item(0, True); pump(30)
    window.activate_action("win.library-combine", None); pump(50)
    assert window.document is None                                         # one image: nothing combined
    lib.context_menu(2, 10, 10); pump(100)
    assert lib.menu.get_visible() and [e.name for e in lib.selected_entries] == [lib.selection.get_item(2).name]
    labels = [lib.menu.get_menu_model().get_item_link(s, "section").get_item_attribute_value(i, "label", None).get_string()
              for s in range(lib.menu.get_menu_model().get_n_items())
              for i in range(lib.menu.get_menu_model().get_item_link(s, "section").get_n_items())]
    assert "Combine on one page" in labels and "Rename…" in labels and "Add a tag…" in labels
    lib.menu.popdown(); lib.grid.grab_focus(); pump(50)
    from gi.repository import Gdk
    assert window.shortcuts.handle(Gdk.KEY_F2, 0) is True; pump(100)     # F2 opens the rename dialog


def test_paint_bucket_fills_the_clicked_area_as_an_undoable_layer(window, tmp_path):
    from PIL import Image
    from linscreencapture.model.document import Document
    im = Image.new("RGBA", (200, 100), (255, 255, 255, 255))
    for y in range(100):
        im.putpixel((100, y), (0, 0, 0, 255))                       # a wall down the middle
    im.save(tmp_path / "wall.png")
    window.load_document(Document.open(str(tmp_path / "wall.png"))); window.state.zoom = 1.0; pump(200)
    window.state.tool = "bucket"; window.state.colour = "#ff0000"; pump(20)
    props = window.header.props
    assert props.sets.get_visible_child_name() == "bucket" and props.bucket_swatch.get_action_name() == "win.custom-colour"
    assert "#FF0000" in props.bucket_swatch.get_tooltip_text()
    ox, oy = window.stage.image_origin()
    window.editor._click(None, 1, ox + 30, oy + 50); pump(50)
    doc = window.document
    a = doc.layers[-1].annotation
    assert a.kind == "bucket" and doc.layers[-1].badge == "BUCKET" and a.rect == (0, 0, 100, 100)
    comp = window.stage.composite; comp.flush()
    px = lambda x, y: tuple(comp.get_data()[y * comp.get_stride() + x * 4: y * comp.get_stride() + x * 4 + 3])
    assert px(30, 50) == (0, 0, 255) and px(150, 50) == (255, 255, 255)   # BGR: red on the left only
    assert window.undo.undo_label == "Bucket fill"
    window.activate_action("win.undo", None); pump(20)
    assert not doc.layers
    props.contiguous.set_active(False); props.tolerance.set_value(5); pump(10)
    assert window.settings.bucket_contiguous is False and window.settings.bucket_tolerance == 5


def test_shape_fill_buttons_fill_the_selected_shape_and_set_the_default(window, tmp_path):
    _load_blank(window, tmp_path, (300, 200))
    _drag(window, "box", 20, 20, 120, 80)
    box = window.document.layers[-1].annotation
    out, filled = window.panel_rail.shape_fill_buttons
    assert out.get_action_target_value().get_string() == "outline" and filled.get_action_target_value().get_string() == "filled"
    assert not box.style.fill and out.get_active()
    window.state.tool = "select"; window.editor.select(window.document.layers[-1].id); pump(20)
    window.activate_action("win.shape-fill", GLib.Variant("s", "filled")); pump(20)
    assert box.style.fill and filled.get_active() and window.settings.tools["circle"].fill
    window.activate_action("win.undo", None); pump(20)
    assert not box.style.fill and out.get_active()                 # the button shows the shape again after undo
    window.editor.select(None); pump(20)
    _drag(window, "circle", 150, 50, 250, 150)
    assert window.document.layers[-1].annotation.style.fill        # new shapes follow the default (still Filled)
    assert "fill_row" not in vars(window.header.props)             # the header strip has no Fill switch any more


def test_an_opened_image_shows_at_100_percent_from_its_top_left(window, tmp_path):
    from PIL import Image
    from linscreencapture.model.document import Document
    window.state.zoom = 0.3
    Image.new("RGBA", (2560, 1440), (90, 60, 30, 255)).save(tmp_path / "shot.png")
    window.load_document(Document.open(str(tmp_path / "shot.png"))); pump(300)
    assert window.state.zoom == 1.0                                  # not fitted (it came out tiny after a capture)
    h, v = window.stage.scroller.get_hadjustment(), window.stage.scroller.get_vadjustment()
    assert h.get_value() == h.get_lower() and v.get_value() == v.get_lower()


def test_the_eyedropper_shows_an_eyedropper_pointer(window, tmp_path):
    from linscreencapture.services.icon_loader import eyedropper_cursor
    _load_blank(window, tmp_path, (200, 100))
    cur = eyedropper_cursor()
    assert cur.get_texture() is not None and cur.get_texture().get_width() == 28    # a picture, not a named cursor
    assert (cur.get_hotspot_x(), cur.get_hotspot_y()) == (6, 22)                  # the tip, bottom left
    window.activate_action("win.eyedropper", None); pump(20)
    assert window.stage.canvas.get_cursor() is cur
    ox, oy = window.stage.image_origin()
    window.editor._motion(None, ox + 20, oy + 20)
    assert window.stage.canvas.get_cursor() is cur                  # moving does not swap it for the tool's pointer
    window.editor._click(None, 1, ox + 20, oy + 20); pump(20)
    assert not window.editor.eyedropper and window.stage.canvas.get_cursor() is not cur
