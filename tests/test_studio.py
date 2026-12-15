"""Video Studio S1: import, timeline, templates + fact guard, FFmpeg render + validation, queue + worker."""
import json
import os
import shutil
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from studio import fixtures, jobs, media, render, templates  # noqa: E402
from studio.core import Studio  # noqa: E402
from studio.timeline import Crop, Editor, Item, Timeline, regenerate  # noqa: E402

FIX = os.environ.get("VS_FIXTURE_DIR") or os.path.join(os.path.dirname(__file__), "..", ".fixture_cache")


@pytest.fixture(scope="session")
def fx():
    os.makedirs(FIX, exist_ok=True)
    return {"property": fixtures.make_property(FIX), "retail": fixtures.make_retail(FIX)}


@pytest.fixture
def st(tmp_path):
    s = Studio(str(tmp_path / "studio"))
    s.db.put("export_dir", str(tmp_path / "exports"))
    return s


def test_migrations_and_backup(tmp_path):
    s = Studio(str(tmp_path))
    assert s.db.migrate() == 1
    assert s.db.c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    s.db.backup(str(tmp_path / "copy.sqlite"))
    assert os.path.getsize(tmp_path / "copy.sqlite") > 0


def test_import_phone_media_matrix(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    by = {a["label"]: a for a in L["assets"]}
    assert all(a["status"] == "ok" for a in L["assets"]), [a["error"] for a in L["assets"]]
    k = by["Kitchen"]["probe"]
    assert k["rotation"] in (90, 270) and k["orientation"] == "portrait"        # stored sideways, displayed upright
    assert by["Bedroom 1"]["probe"]["vfr"] is True
    assert by["Entrance"]["probe"]["hdr"] is True
    assert by["Living room"]["probe"]["fps"] == "25"
    assert by["Bedroom 2"]["probe"]["has_audio"] is False and "शयनकक्ष" in by["Bedroom 2"]["path"]
    assert len(by["Balcony"]["hash"]) == 64


def test_corrupt_and_unsupported_files_get_readable_errors(st, tmp_path, fx):
    pid = st.lib.project("x", "property")
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(open(fx["property"]["files"][0]["path"], "rb").read()[:3000])
    txt = tmp_path / "notes.txt"
    txt.write_text("hi")
    a, b = st.lib.import_file(pid, str(bad)), st.lib.import_file(pid, str(txt))
    assert a["status"] == "error" and a["error"]
    assert b["status"] == "error" and "unsupported" in b["error"]


def test_relink_moved_and_changed_files_without_touching_originals(st, tmp_path, fx):
    pid = st.lib.project("x", "property")
    src = tmp_path / "clip.mp4"
    shutil.copy(fx["property"]["files"][0]["path"], src)
    a = st.lib.import_file(pid, str(src))
    assert st.lib.check(a["id"]) == "ok"
    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.move(str(src), moved / "clip.mp4")
    assert st.lib.check(a["id"]) == "missing"
    found = st.lib.find_moved(a["id"], [str(tmp_path)])
    st.lib.relink(a["id"], found)
    assert st.lib.check(a["id"]) == "ok"
    with open(found, "ab") as f:
        f.write(b"\0" * 10)
    assert st.lib.check(a["id"]) == "changed"
    with pytest.raises(media.MediaError):
        st.lib.relink(a["id"], found)


def test_timeline_edits_undo_locks_and_regeneration():
    tl = Timeline()
    ed = Editor(tl)
    a = ed.add("video", Item("a", "clip", 0, 90, asset=1, src_in="1/2"))
    ed.add("video", Item("b", "clip", 90, 60, asset=2))
    right = ed.split("a", 30)
    assert (tl.find("a")[1].length, right.start, right.length) == (30, 30, 60)
    assert right.src_in == "3/2"                     # 0.5 s + 30 frames at 30 fps
    ed.trim("b", head=10)
    assert tl.find("b")[1].start == 100 and tl.find("b")[1].src_in == "1/3"
    ed.undo()
    assert tl.find("b")[1].start == 90
    ed.redo()
    ed.set("b", locked=True, text="kept")
    with pytest.raises(PermissionError):
        ed.move("b", 0)
    new = Timeline()
    new.track("video").items = [Item("n1", "clip", 0, 200, asset=9)]
    merged = regenerate(tl, new)
    ids = [i.id for i in merged.track("video").items]
    assert "b" in ids and "n1" not in ids            # draft clip overlapping a locked one is dropped
    assert ed.snap_to(97) == 100


def test_fact_guard_and_clean_omission(fx):
    f = fixtures.PROPERTY_FACTS
    assert templates.guard(["2-bedroom apartment • Pune", "Book a viewing"], f) == []
    probs = templates.guard(["Only ₹45 lakh!", "RERA approved", "10 min from the station"], f)
    assert len(probs) >= 3
    assert templates.fill("{price}", templates.derived(f)) is None        # missing price: line omitted


def test_property_draft_matches_the_brief(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    tl = templates.draft("property_tour_30", L["facts"], st.lib.assets(L["project"]), fx["property"]["brand"],
                         music_asset=L["music"])
    assert tl.length == 900 and tl.meta["guard"] == []
    texts = [i.text for i in tl.track("overlay").items]
    assert texts[0] == "Start with the balcony." and "2-bedroom apartment • Pune" in texts
    assert "Separate kitchen" in texts and any(t.startswith("Book a viewing") for t in texts)
    assert not any("Bedroom" in t for t in texts)                      # room mapping not confirmed yet
    roles = [i.role for i in tl.track("video").items]
    assert roles[0] == "balcony_reveal" and roles[-1] == "end_card"
    nat = [i for i in tl.track("video").items if i.role == "balcony_2"][0]
    assert not nat.muted and nat.volume > 0                            # natural sound allowed there only


def test_retail_is_configuration_only(st, fx):
    L = fixtures.load_into(st.lib, fx["retail"], "retail")
    tl = templates.draft("product_promo_15", L["facts"], st.lib.assets(L["project"]), fx["retail"]["brand"])
    texts = [i.text for i in tl.track("overlay").items]
    assert tl.length == 450 and tl.meta["guard"] == []
    assert "10% off (until 31 Dec 2026)" in texts and "Holds 350 ml" in texts


def test_render_validate_and_preview_agreement(st, fx, tmp_path):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    assets = {a["id"]: a for a in st.lib.assets(L["project"])}
    tl = templates.draft("property_tour_30", L["facts"], list(assets.values()), fx["property"]["brand"],
                         music_asset=L["music"])
    before = {a["id"]: media.sha256(a["path"]) for a in assets.values()}
    out = str(tmp_path / "exp" / "pune.mp4")
    r = render.render(tl, assets, out, str(tmp_path / "w1"))
    v = r["validation"]
    assert v["ok"], v["problems"]
    assert abs(v["probe"]["duration"] - 30.0) < 0.07
    assert (v["probe"]["width"], v["probe"]["height"]) == (1080, 1920)
    assert abs(v["loudness"]["integrated_lufs"] + 14) <= 1.0 and v["loudness"]["true_peak_dbtp"] <= -0.9
    pv = render.render(tl, assets, str(tmp_path / "exp" / "pune_preview.mp4"), str(tmp_path / "w2"), preview=True)
    # same frames either side of the first cut and inside a text layer: preview == export (within tolerance)
    for fr in (45, 75, 400, 880):
        e = _pixels(out, fr)
        p = _pixels(pv["output"], fr)
        diff = sum(abs(x - y) for x, y in zip(e, p)) / len(e)
        assert diff < 12, (fr, diff)
    assert before == {a["id"]: media.sha256(a["path"]) for a in assets.values()}     # originals untouched
    assert not [f for f in os.listdir(tmp_path / "exp") if f.endswith(".partial.mp4")]


def _pixels(path, frame):
    r = media.run([media.tool("ffmpeg"), "-v", "error", "-i", path, "-vf",
                   "select=eq(n\\,%d),scale=27:48" % frame, "-fps_mode", "passthrough", "-frames:v", "1", "-f", "rawvideo",
                   "-pix_fmt", "gray", "-"])
    assert len(r.stdout) == 27 * 48
    return r.stdout


def test_queue_worker_cancel_retry_and_no_double_claim(st, fx):
    L = fixtures.load_into(st.lib, fx["retail"], "retail")
    tl = templates.draft("product_promo_15", L["facts"], st.lib.assets(L["project"]), fx["retail"]["brand"])
    st.save(L["project"], tl, "first cut")
    j1 = st.enqueue_render(L["project"], "square_1080")
    j2 = st.enqueue_render(L["project"], "landscape_1080")
    st.queue.cancel(j2)
    claims = []
    th = [threading.Thread(target=lambda: claims.append(st.queue.claim("w%d" % i))) for i in range(4)]
    [t.start() for t in th]
    [t.join() for t in th]
    got = [c for c in claims if c]
    assert len(got) == 1 and got[0]["id"] == j1        # four competing claims, one winner
    st.db.x("UPDATE jobs SET status='queued' WHERE id=?", (j1,))
    assert jobs.serve(st, once=True) == 1
    j = st.queue.get(j1)
    assert j["status"] == "done" and os.path.exists(j["output"]), j
    assert st.queue.get(j2)["status"] == "cancelled"
    st.queue.retry(j2)
    st.queue.pause(True)
    assert jobs.serve(st, once=True) == 0 and st.queue.get(j2)["status"] == "queued"
    st.queue.pause(False)
    r = st.db.one("SELECT * FROM renders WHERE job_id=?", (j1,))
    assert r and json.loads(r["validation"])["ok"]


def test_missing_source_fails_with_recovery_action(st, fx, tmp_path):
    pid = st.lib.project("x", "retail")
    src = tmp_path / "only.mp4"
    shutil.copy(fx["retail"]["files"][0]["path"], src)
    a = st.lib.import_file(pid, str(src))
    tl = Timeline()
    tl.track("video").items = [Item("c", "clip", 0, 60, asset=a["id"], hash=a["hash"])]
    st.save(pid, tl)
    os.remove(src)
    jid = st.enqueue_render(pid)
    jobs.serve(st, once=True)
    j = st.queue.get(jid)
    assert j["status"] == "failed" and "Relink" in j["recovery"]


def test_text_layers_have_glyphs_for_english_hindi_and_symbols(tmp_path):
    from studio import textcards
    samples = ["2-bedroom apartment • Pune", "दो बेडरूम अपार्टमेंट • पुणे", "₹ 10% off", "Book a viewing\u00a0+91"]
    for n, t in enumerate(samples):
        w = textcards.render_text(t, {"size": 64}, 1080, 1920, str(tmp_path / ("t%d.png" % n)))
        assert not [x for x in w if "no font" in x], w
    assert textcards.missing_glyphs("a\U0010FFFD") == ["\U0010FFFD"]     # a code point no font has is reported


def test_long_words_shrink_and_wrapping_never_drops_words(tmp_path):
    from studio import textcards
    w = textcards.render_text("Order online\nkumbharceramicshandmadepotterystudio.example", {"size": 72}, 1080, 1920,
                              str(tmp_path / "u.png"))
    assert any("reduced" in x for x in w) and not any("does not fit" in x for x in w), w
    w2 = textcards.render_text("Holds 350 ml", {"size": 72, "weight": 800}, 1080, 1920, str(tmp_path / "m.png"))
    assert not w2, w2


def test_template_text_styles_meet_aaa_contrast():
    from studio import textcards
    for name, st in templates.STYLES.items():
        assert textcards.contrast(st["text"]["fg"], st["text"]["bg"][:7]) >= 7.0, name
