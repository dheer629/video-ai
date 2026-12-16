"""Builds both demo projects and exports them through the real queue + worker code, then writes a report.
Used by CI and by Run_Demo.ps1:  python -I app\\studio_demo.py --out samples"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from studio import director, fixtures, jobs, media, templates  # noqa: E402
from studio.core import Studio  # noqa: E402


REAL = {
    "facts": {"type": "travel", "headline": "A weekend in the hills", "lines": ["Waterfalls", "Forest trails", "Quiet rivers"],
              "cta": "Plan your weekend", "contact": {"route": "sahyadritrails.example"}, "synthetic_brand": True},
    "brand": {"name": "Sahyadri Trails (demo)", "color": "#14352B", "accent": "#E9C46A"},
    "queries": {"hero": "waterfall aerial", "scene_1": "waterfall", "scene_2": "forest", "scene_3": "river",
                "scene_4": "mountains clouds"},
    "music": ["Kevin MacLeod", "cinematic music", "ambient music"],
}


def real_footage(st, out: str) -> list:
    """Searches Wikimedia Commons for CC/PD clips + music, edits a 'before' (plain template) and an 'after'
    (director) cut, and a side-by-side comparison. Credits are kept on screen and in credits.md."""
    from studio.sources import commons
    from studio import director, render, textcards
    dl = os.path.join(out, "_commons")
    used, credits, smap = set(), [], {}
    bid = st.lib.brand(REAL["brand"]["name"], dict(REAL["brand"]))
    pid = st.lib.project("Real footage demo", "travel", bid, REAL["facts"])
    for role, q in REAL["queries"].items():
        try:
            items = [x for x in commons.search(q) if x["url"] not in used]
        except Exception as exc:  # noqa: BLE001
            print("search failed for %r: %s" % (q, exc), flush=True)
            continue
        for it in items[:3]:
            try:
                path = commons.download(it, dl)
                a = st.lib.import_file(pid, path, label=role.replace("_", " ").title())
                if a["status"] == "ok" and a["probe"].get("duration", 0) >= 4:
                    used.add(it["url"]); credits.append(it); smap[role] = a["id"]
                    print("  %s <- %s (%s, %s)" % (role, it["title"], it["license"], it["author"]), flush=True)
                    break
            except Exception as exc:  # noqa: BLE001
                print("  skip %s: %s" % (it["title"], exc), flush=True)
    for q in REAL["music"]:
        try:
            ms = commons.search(q, kind="audio", min_s=20, max_s=400, max_mb=30)
        except Exception:  # noqa: BLE001
            ms = []
        if ms:
            try:
                path = commons.download(ms[0], dl)
                if st.lib.import_file(pid, path, label="Music")["status"] == "ok":
                    credits.append(ms[0])
                    break
            except Exception as exc:  # noqa: BLE001
                print("  music skip: %s" % exc, flush=True)
    if len(smap) < 3:
        print("REAL FOOTAGE: not enough reusable clips found (%d)" % len(smap))
        return []
    facts = dict(REAL["facts"], scene_map=smap, credits_short="Footage & music: Wikimedia Commons (CC) - credits in description")
    st.db.x("UPDATE projects SET facts=? WHERE id=?", (json.dumps(facts), pid))
    logo = os.path.join(dl, "logo.png")
    textcards.render_text("Sahyadri Trails", {"size": 110, "fg": "#14352B", "bg": "#E9C46AFF", "pos": "center"}, 900, 300,
                          logo, guide="none")
    st.lib.brand(REAL["brand"]["name"], dict(REAL["brand"], logo=logo))
    rows = []
    assets_all = st.lib.assets(pid)
    music = next((a for a in assets_all if a["kind"] == "audio" and a["status"] == "ok" and a["label"] == "Music"), None)
    before = templates.draft("travel_promo_20", facts, assets_all, dict(REAL["brand"], logo=logo), "vertical", music)
    after = director.build(st, pid, "travel_promo_20", "vertical")
    after_sq = director.build(st, pid, "travel_promo_20", "square")
    assets = {a["id"]: a for a in st.lib.assets(pid)}
    for name, tl, preset in (("real_before_plain_template", before, "vertical_1080"),
                             ("real_after_director", after, "vertical_1080"),
                             ("real_after_director_square", after_sq, "square_1080")):
        t0 = time.time()
        r = render.render(tl, assets, os.path.join(out, name + ".mp4"), os.path.join(st.cache, "work_" + name), preset=preset)
        rows.append({"video": name + ".mp4", "status": "done" if r["validation"]["ok"] else "invalid",
                     "render_s": round(time.time() - t0, 1), "lufs": r["validation"]["loudness"].get("integrated_lufs"),
                     "true_peak": r["validation"]["loudness"].get("true_peak_dbtp"), "valid": r["validation"]["ok"],
                     "error": "", "guard": tl.meta.get("guard"), "omitted": tl.meta.get("omitted"), "warnings": r["warnings"]})
        print(rows[-1], flush=True)
    from studio import review as rv
    for name, tl in (("before", before), ("after", after)):
        rr = rv.review(tl, assets, facts)
        rows[-1].setdefault("reviews", {})[name] = rr["score"]
        print("director review %s: %d/100" % (name, rr["score"]), flush=True)
    media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-i", os.path.join(out, "real_before_plain_template.mp4"),
               "-i", os.path.join(out, "real_after_director.mp4"), "-filter_complex",
               "[0:v]scale=540:960,drawtext=text='BEFORE  plain template':x=20:y=20:fontsize=30:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=8[a];"
               "[1:v]scale=540:960,drawtext=text='AFTER  director + review':x=20:y=20:fontsize=30:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=8[b];"
               "[a][b]hstack=inputs=2[v]", "-map", "[v]", "-map", "1:a", "-c:v", "libx264" if media.encoders().get("x264")
               else media.pick_encoder()[0], "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
               os.path.join(out, "real_before_vs_after.mp4")], 1800)
    with open(os.path.join(out, "credits.md"), "w", encoding="utf-8") as f:
        f.write("# Credits for the real-footage demo\n\nAll from Wikimedia Commons under the licences shown.\n\n")
        for c in credits:
            f.write("- [%s](%s) by %s, licence %s %s\n" % (c["title"], c["page"], c["author"], c["license"], c["license_url"]))
    return rows


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="samples")
    p.add_argument("--root", default="")
    p.add_argument("--real", action="store_true", help="also edit real Creative Commons footage from Wikimedia Commons")
    a = p.parse_args(argv)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    st = Studio(a.root or os.path.join(out, "_studio"))
    st.db.put("export_dir", out)
    t0 = time.time()
    fxp = fixtures.make_property(os.path.join(out, "_media"))
    fxr = fixtures.make_retail(os.path.join(out, "_media"))
    t_fix = time.time() - t0
    rows = []
    for fx, kind, plan, presets in ((fxp, "property", "property_tour_30", ["vertical_1080", "square_1080", "landscape_1080"]),
                                    (fxr, "retail", "product_promo_15", ["vertical_1080"])):
        L = fixtures.load_into(st.lib, fx, kind)
        for pr in presets:
            fmt = {"vertical_1080": "vertical", "square_1080": "square", "landscape_1080": "landscape"}[pr]
            tl = director.build(st, L["project"], plan, fmt)
            st.save(L["project"], tl, "demo %s" % fmt)
            jid = st.enqueue_render(L["project"], pr, output=os.path.join(out, "%s_%s.mp4" % (kind, pr)))
            jobs.serve(st, once=True)
            j = st.queue.get(jid)
            r = st.db.one("SELECT * FROM renders WHERE job_id=?", (jid,))
            val = json.loads(r["validation"]) if r else {}
            warns = json.loads(r["settings"]).get("warnings", []) if r else []
            rows.append({"video": os.path.basename(j["output"] or ""), "status": j["status"],
                         "render_s": round((j["finished"] or 0) - (j["started"] or 0), 1),
                         "lufs": val.get("integrated_lufs"), "true_peak": val.get("true_peak_dbtp"),
                         "valid": val.get("ok"), "error": j["error"], "guard": tl.meta.get("guard"),
                         "omitted": tl.meta.get("omitted"), "warnings": warns})
            print(rows[-1], flush=True)
    if a.real:
        rows += real_footage(st, out)
    enc = media.encoders()
    rep = ["# Video Studio demo exports", "", "FFmpeg: `%s`" % media.version(), "",
           "Working encoders: %s" % ", ".join(k for k, v in enc.items() if v), "",
           "Fixture generation: %.1f s" % t_fix, "",
           "| video | status | render s | LUFS | true peak dBTP | validated | omitted (not confirmed) |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        rep.append("| %s | %s | %s | %s | %s | %s | %s |" % (r["video"], r["status"], r["render_s"], r["lufs"],
                                                         r["true_peak"], r["valid"], ", ".join(r["omitted"] or [])))
    with open(os.path.join(out, "demo_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    print("\n".join(rep))
    glyph = [w for r in rows for w in r["warnings"] if "no font" in w]
    if glyph:
        print("TEXT WOULD SHOW AS EMPTY BOXES:", glyph)
    return 0 if all(r["status"] == "done" and r["valid"] for r in rows) and not glyph else 1


if __name__ == "__main__":
    sys.exit(main())
