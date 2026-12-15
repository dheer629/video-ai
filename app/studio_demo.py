"""Builds both demo projects and exports them through the real queue + worker code, then writes a report.
Used by CI and by Run_Demo.ps1:  python -I app\\studio_demo.py --out samples"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from studio import fixtures, jobs, media, templates  # noqa: E402
from studio.core import Studio  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="samples")
    p.add_argument("--root", default="")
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
            tl = templates.draft(plan, L["facts"], st.lib.assets(L["project"]), fx["brand"], fmt, L.get("music"))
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
