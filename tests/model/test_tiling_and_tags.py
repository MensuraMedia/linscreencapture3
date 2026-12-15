"""Library → Combine layout and the tag store (headless)."""
import pytest

from linscreencapture.app.tiling import (
    GAP, MARGIN, PRESET_KEYS, SORT_KEYS, columns_for, drop_index, layout, reorder, sort_items, tile,
)
from linscreencapture.services.tags import TagStore, clean


def _overlaps(a, b):
    (ax, ay, aw, ah), (bx, by, bw, bh) = a, b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _rects(sizes):
    w, h, places = tile(sizes)
    return w, h, [(x, y, sw, sh) for (x, y), (sw, sh) in zip(places, sizes)]


def test_two_images_sit_side_by_side_ten_px_apart():
    w, h, rects = _rects([(400, 300), (200, 300)])
    (ax, ay, aw, ah), (bx, by, _bw, _bh) = rects
    assert (ax, ay) == (MARGIN, MARGIN) and bx == ax + aw + GAP and by == ay
    assert (w, h) == (MARGIN * 2 + 400 + GAP + 200, MARGIN * 2 + 300)


def test_two_portraits_still_go_side_by_side():
    assert columns_for([(100, 900), (100, 900)]) == 2


def test_four_equal_images_make_a_two_by_two_grid():
    w, h, rects = _rects([(400, 300)] * 4)
    assert columns_for([(400, 300)] * 4) == 2
    assert (w, h) == (2 * MARGIN + 800 + GAP, 2 * MARGIN + 600 + GAP)
    assert rects[3][:2] == (MARGIN + 400 + GAP, MARGIN + 300 + GAP)


def test_three_landscape_shots_form_a_row_and_nine_a_square_grid():
    assert columns_for([(400, 300)] * 3) == 3
    assert columns_for([(400, 300)] * 9) == 3


def test_tiles_never_overlap_and_keep_gap_and_margin():
    sizes = [(640, 400), (300, 500), (800, 200), (120, 120), (500, 500), (333, 222), (90, 600)]
    w, h, rects = _rects(sizes)
    for i, a in enumerate(rects):
        x, y, rw, rh = a
        assert x >= MARGIN and y >= MARGIN and x + rw <= w - MARGIN and y + rh <= h - MARGIN
        for b in rects[i + 1:]:
            grown = (b[0] - GAP + 1, b[1] - GAP + 1, b[2] + 2 * GAP - 2, b[3] + 2 * GAP - 2)
            assert not _overlaps(a, grown), (a, b)        # at least GAP px between any two images


def test_smaller_images_are_centred_in_their_cell():
    _w, _h, rects = _rects([(400, 300), (200, 100)])
    assert rects[1][1] == MARGIN + (300 - 100) // 2


def test_one_and_none():
    assert tile([(50, 40)]) == (50 + 2 * MARGIN, 40 + 2 * MARGIN, [(MARGIN, MARGIN)])
    assert tile([]) == (2 * MARGIN, 2 * MARGIN, [])


def test_all_presets_keep_even_gaps_margins_and_never_overlap():
    sizes = [(640, 400), (300, 500), (800, 200), (200, 200), (500, 350)]
    for preset in PRESET_KEYS:
        for match_size in (False, True):
            w, h, rects = layout(sizes, preset=preset, gap=14, margin=14, match_size=match_size)
            assert len(rects) == len(sizes)
            for i, a in enumerate(rects):
                x, y, rw, rh = a
                assert rw >= 1 and rh >= 1
                assert x >= 14 and y >= 14 and x + rw <= w - 14 and y + rh <= h - 14
                for b in rects[i + 1:]:
                    grown = (b[0] - 13, b[1] - 13, b[2] + 26, b[3] + 26)
                    assert not _overlaps(a, grown), (preset, match_size, a, b)


def test_presets_row_column_and_match_size_align_flush():
    sizes = [(800, 600), (400, 200), (600, 400)]
    _w, _h, row_rects = layout(sizes, preset="row", gap=10, margin=10, match_size=True)
    assert len({y for _x, y, _w, _h in row_rects}) == 1
    assert len({h for _x, _y, _w, h in row_rects}) == 1
    assert row_rects[1][0] == row_rects[0][0] + row_rects[0][2] + 10
    assert row_rects[2][0] == row_rects[1][0] + row_rects[1][2] + 10

    _w, _h, col_rects = layout(sizes, preset="column", gap=10, margin=10, match_size=True)
    assert len({x for x, _y, _w, _h in col_rects}) == 1
    assert len({w for _x, _y, w, _h in col_rects}) == 1
    assert col_rects[1][1] == col_rects[0][1] + col_rects[0][3] + 10
    assert col_rects[2][1] == col_rects[1][1] + col_rects[1][3] + 10


def test_hero_presets_align_featured_image_flush_with_stack():
    sizes = [(800, 600), (400, 200), (500, 300)]
    _w, _h, hl = layout(sizes, preset="hero-left", gap=12, margin=12, match_size=True)
    assert hl[0][1] == hl[1][1]                                         # top edges align
    assert hl[0][1] + hl[0][3] == hl[-1][1] + hl[-1][3]                 # bottom edges align
    assert hl[1][0] == hl[2][0] == hl[0][0] + hl[0][2] + 12             # right stack aligns cleanly

    _w, _h, ht = layout(sizes, preset="hero-top", gap=12, margin=12, match_size=True)
    assert ht[0][0] == ht[1][0]                                         # left edges align
    assert ht[0][0] + ht[0][2] == ht[-1][0] + ht[-1][2]                 # right edges align
    assert ht[1][1] == ht[2][1] == ht[0][1] + ht[0][3] + 12             # bottom row aligns cleanly


def test_unknown_preset_raises_and_reorder_drop_index():
    with pytest.raises(ValueError):
        layout([(100, 100), (100, 100)], preset="bogus")
    assert reorder(["a", "b", "c", "d"], 0, 2) == ["b", "c", "a", "d"]
    assert reorder(["a", "b", "c", "d"], 3, 1) == ["a", "d", "b", "c"]
    assert reorder(["a", "b", "c"], 1, 1) == ["a", "b", "c"]
    rects = [(10, 10, 100, 80), (120, 10, 100, 80), (10, 100, 100, 80)]
    assert drop_index(rects, 150, 40) == 1                              # direct hit
    assert drop_index(rects, 20, 180) == 2                              # nearest centre


def test_sort_items_by_capture_time_name_and_size():
    items = [
        {"name": "b.png", "mtime": 100.0, "area": 300},
        {"name": "a.png", "mtime": 300.0, "area": 100},
        {"name": "c.png", "mtime": 200.0, "area": 200},
    ]
    kw = dict(key_mtime=lambda x: x["mtime"], key_name=lambda x: x["name"], key_area=lambda x: x["area"])
    assert [x["name"] for x in sort_items(items, "newest", **kw)] == ["a.png", "c.png", "b.png"]
    assert [x["name"] for x in sort_items(items, "oldest", **kw)] == ["b.png", "c.png", "a.png"]
    assert [x["name"] for x in sort_items(items, "name-asc", **kw)] == ["a.png", "b.png", "c.png"]
    assert [x["name"] for x in sort_items(items, "name-desc", **kw)] == ["c.png", "b.png", "a.png"]
    assert [x["name"] for x in sort_items(items, "largest", **kw)] == ["b.png", "c.png", "a.png"]
    assert [x["name"] for x in sort_items(items, "smallest", **kw)] == ["a.png", "c.png", "b.png"]
    assert set(SORT_KEYS) == {"newest", "oldest", "name-asc", "name-desc", "largest", "smallest"}
    with pytest.raises(ValueError):
        sort_items(items, "bogus", **kw)


# ---------------------------------------------------------------- tags
def test_tags_add_remove_query_and_persist(tmp_path):
    a, b = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    s = TagStore.load(str(tmp_path))
    assert s.add([a, b], " #Bug report ") and not s.add([a], "bug REPORT")     # trimmed; case-insensitive duplicate
    s.add([a], "ui")
    assert s.get(a) == ["Bug report", "ui"] and s.get(b) == ["Bug report"]
    assert s.matches(a, "repo") and not s.matches(b, "ui") and not s.matches(a, " ")
    assert s.all_tags() == ["Bug report", "ui"]
    s.remove([a, b], "bug report")
    again = TagStore.load(str(tmp_path))
    assert again.get(a) == ["ui"] and again.get(b) == []


def test_tags_follow_rename_copy_and_forget(tmp_path):
    a, b, c = (str(tmp_path / n) for n in ("a.png", "b.png", "c.png"))
    s = TagStore.load(str(tmp_path))
    s.add([a], "x")
    s.rename(a, b)
    assert s.get(a) == [] and s.get(b) == ["x"]
    s.copy(b, c)
    assert s.get(c) == ["x"]
    s.forget(b)
    assert TagStore.load(str(tmp_path)).get(b) == [] and TagStore.load(str(tmp_path)).get(c) == ["x"]


def test_a_broken_tags_file_starts_empty(tmp_path):
    p = tmp_path / "linscreencapture" / "tags.json"
    p.parent.mkdir(parents=True)
    p.write_text("{not json")
    assert TagStore.load(str(tmp_path)).all_tags() == []
    assert clean("  #a   b ") == "a b"
