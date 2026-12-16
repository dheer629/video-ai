"""Pro editing: footage analysis, beat detection, director draft, review + fixes, assistant (rules + local-only)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from studio import analyze, assistant, director, fixtures, media, render, review  # noqa: E402
from studio.core import Studio  # noqa: E402
from studio.timeline import Editor  # noqa: E402

FIX = os.environ.get("VS_FIXTURE_DIR") or os.path.join(os.path.dirname(__file__), "..", ".fixture_cache")


@pytest.fixture(scope="module")
def fx():
    os.makedirs(FIX, exist_ok=True)
    return {"property": fixtures.make_property(FIX), "retail": fixtures.make_retail(FIX)}


@pytest.fixture
def st(tmp_path):
    s = Studio(str(tmp_path / "st"))
    s.db.put("export_dir", str(tmp_path / "exports"))
    return s


def test_best_window_avoids_blur_and_shake(tmp_path):
    p = str(tmp_path / "half_blurred.mp4")
    # first 3 s heavily blurred and shaking, last 3 s sharp and steady
    media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6",
               "-vf", "boxblur=enable='lt(t,3)':luma_radius=12:luma_power=3,"
                      "crop=600:330:'if(lt(t,3),15+14*sin(t*40),15)':'if(lt(t,3),15+12*cos(t*37),15)'",
               "-c:v", "libx264" if media.encoders().get("x264") else media.pick_encoder()[0], "-pix_fmt", "yuv420p", p])
    a = analyze.analyze(p)
    assert a["n"] >= 20
    start, score, why = analyze.best_window(a, 2.0, 6.0)
    assert start >= 2.9, (start, why)


def test_shake_is_measured(tmp_path):
    p = str(tmp_path / "shaky_then_steady.mp4")
    media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6",
               "-vf", "crop=560:300:'if(lt(t,3),40+30*sin(t*23)*cos(t*7),40)':'if(lt(t,3),30+25*cos(t*19),30)'",
               "-c:v", "libx264" if media.encoders().get("x264") else media.pick_encoder()[0], "-pix_fmt", "yuv420p", p])
    a = analyze.analyze(p)
    shaky, steady = a["jitter"][2:11], a["jitter"][14:22]
    assert sum(shaky) / len(shaky) > 3 * (sum(steady) / len(steady) + 0.05), (shaky, steady)
    assert analyze.best_window(a, 2.0, 6.0)[0] >= 2.9


def test_beat_detection_on_a_click_track(tmp_path):
    p = str(tmp_path / "click120.wav")
    media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
               "aevalsrc='0.9*sin(2*PI*1000*t)*lt(mod(t,0.5),0.03)':s=44100:d=12", p])
    b = analyze.beats(p)
    assert abs(b["bpm"] - 120) < 3, b["bpm"]
    assert analyze.snap(1.08, b["beats"]) in b["beats"]


def test_director_draft_is_edited_not_templated(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    tl = director.build(st, L["project"], "property_tour_30")
    shots = [i for i in tl.track("video").items if i.kind in ("clip", "image")]
    assert tl.length == 900 and tl.meta["guard"] == []
    assert all(i.style.get("transition_type") for i in shots[1:])
    assert any(i.style.get("motion") for i in shots)                     # push-ins / drifts
    assert any(len(i.crop.keys) > 1 for i in shots)                      # subject-following reframing
    assert all("gamma" in i.color for i in shots)                        # exposure evened out
    texts = [i for i in tl.track("overlay").items if i.kind == "text"]
    assert texts[0].style["anim"] == "words" and texts[0].text == "Start with the balcony."
    assert any(i.kind == "logo" for i in tl.track("overlay").items) and tl.meta.get("watermark")
    sfx = [i for i in tl.track("audio").items if i.role == "sfx"]
    assert sfx and any(i.label == "Music" for i in tl.track("audio").items)
    cta = [t for t in texts if t.role == "end_card"][0]
    assert cta.length / 30 >= 2.8                                         # long enough to read
    assert len(tl.meta["decisions"]) == len(shots)


def test_duration_and_pace_recut(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    t15 = director.build(st, L["project"], "property_tour_30", seconds=15)
    assert abs(t15.length - 450) <= 3
    roles = {i.role for i in t15.track("video").items}
    assert "balcony_reveal" in roles and "end_card" in roles and "balcony_2" not in roles
    fast = director.build(st, L["project"], "property_tour_30", pace=1.8)
    slow = director.build(st, L["project"], "property_tour_30", pace=0.6)
    tf = [i.style["transition"] for i in fast.track("video").items[1:]]
    ts = [i.style["transition"] for i in slow.track("video").items[1:]]
    assert max(tf) < min(ts)


def test_review_finds_problems_and_fix_all_improves(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    tl = director.build(st, L["project"], "property_tour_30")
    o = tl.track("video").items[0]
    o.length = 120                                           # a slow 4 s opener
    t = [i for i in tl.track("overlay").items if i.kind == "text"][1]
    t.length = 20                                            # text too short to read
    assets = {a["id"]: a for a in st.lib.assets(L["project"])}
    r = review.review(tl, assets, st.lib.facts(L["project"]))
    codes = {x["code"] for x in r["issues"]}
    assert {"hook_long", "text_fast"} <= codes
    ses = assistant.Session(st, L["project"], Editor(tl))
    out = assistant.t_apply_fixes(ses)
    r2 = review.review(ses.tl, assets, st.lib.facts(L["project"]))
    assert r2["score"] > r["score"], (out, r2)
    assert not {"hook_long", "text_fast"} & {x["code"] for x in r2["issues"]}


def test_assistant_understands_english_and_hinglish():
    p = assistant.parse
    assert p("make it punchier") == [("pace", {"direction": "punchier"})]
    assert p("thoda dheere karo") == [("pace", {"direction": "calmer"})]
    assert p("text bada karo aur warm colours") == [("text_size", {"factor": 1.15}), ("colour", {"warmth": 0.02})]
    assert p("make it 15 seconds") == [("duration", {"seconds": 15})]
    assert p("start with the kitchen") == [("set_opener", {"label": "kitchen"})]
    assert p("no sound effects, export all formats") == [("sfx", {"on": False}), ("export", {"preset": "all"})]
    assert p("youtube version") == [("set_format", {"fmt": "landscape"})]
    assert p("undo") == [("undo", {})]
    assert p("tell me a joke") == []


def test_assistant_request_is_one_undo_step_and_respects_facts(st, fx):
    L = fixtures.load_into(st.lib, fx["property"], "property")
    tl = director.build(st, L["project"], "property_tour_30")
    ed = Editor(tl)
    ses = assistant.Session(st, L["project"], ed)
    before = tl.to_json()
    r = assistant.handle(ses, "bigger text and warmer and more contrast")
    assert len(r["actions"]) == 3 and r["used"] == "rules"
    assert ses.tl.to_json() != before
    ed.undo()
    assert ses.tl.to_json() == before                          # three changes, one undo
    msg = assistant.t_set_text(ses, "exterior", "2-bedroom apartment • Pune • only ₹45 lakh")
    assert msg.startswith("Not changed")
    r = assistant.handle(ses, "start with the kitchen")
    assert ses.tl.track("video").items[0].label == "Kitchen", r
    assert not assistant.local_endpoint_ok("https://api.openai.com/v1")
    assert assistant.local_endpoint_ok("http://127.0.0.1:11434/v1")
    r = assistant.handle(ses, "write me a poem", {"url": "https://example.com/v1", "model": "x"})
    assert r["used"] == "none" and "not reachable" in r["messages"][0]


def test_local_model_plans_tool_calls(st, fx, mock_openai):
    srv = mock_openai(['{"tool":"colour","args":{"saturation":0.08}}\n{"tool":"text_anim","args":{"anim":"pop"}}'])
    L = fixtures.load_into(st.lib, fx["retail"], "retail")
    tl = director.build(st, L["project"], "product_promo_15")
    ses = assistant.Session(st, L["project"], Editor(tl))
    r = assistant.handle(ses, "give it a summer sale vibe", {"url": srv.url, "model": "local"})
    assert r["used"] == "local model" and r["actions"] == ["colour", "text_anim"]
    assert all(i.style.get("anim") == "pop" for i in ses.tl.track("overlay").items if i.kind == "text")


def test_pro_render_validates(st, fx, tmp_path):
    L = fixtures.load_into(st.lib, fx["retail"], "retail")
    tl = director.build(st, L["project"], "product_promo_15", fmt="square")
    assets = {a["id"]: a for a in st.lib.assets(L["project"])}
    r = render.render(tl, assets, str(tmp_path / "pro_square.mp4"), str(tmp_path / "w"), preset="square_1080")
    assert r["validation"]["ok"], r["validation"]["problems"]
    assert abs(r["validation"]["probe"]["duration"] - 15.0) < 0.1
    assert not [w for w in r["warnings"] if "no font" in w or "does not fit" in w]
