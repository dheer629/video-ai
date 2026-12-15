"""Benchmark: real Windows tasks, each with a setup and an objective success check. Results (time, first-action
latency, model time, turns, tokens, success) go to a JSON file and a Markdown table, so speed and accuracy are
measured, not claimed. Run: video-ai.exe --bench   (or --bench --only 2,5)."""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List

DESK = os.path.join(os.path.expanduser("~"), "Desktop")


def _desk() -> str:
    od = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
    return DESK if os.path.isdir(DESK) or not os.path.isdir(od) else od


def tasks() -> List[Dict[str, Any]]:
    d = _desk()
    f = lambda n: os.path.join(d, n)  # noqa: E731
    return [
        {"id": 1, "task": "Open Notepad, type 'video-ai bench one' and save it as %s" % f("vai_bench_1.txt"),
         "check": ("file", f("vai_bench_1.txt"), "video-ai bench one"), "clean": [f("vai_bench_1.txt")]},
        {"id": 2, "task": "Open Calculator, calculate 1234 times 5678 and copy the result to the clipboard",
         "check": ("clip", "7006652")},
        {"id": 3, "task": "Create a folder named vai_bench_3 on my Desktop", "check": ("dir", f("vai_bench_3")),
         "clean": [f("vai_bench_3")]},
        {"id": 4, "task": "Open Microsoft Edge and go to example.com", "check": ("title", r"Example Domain")},
        {"id": 5, "task": "Open %s in Notepad, replace 'one' with 'five' and save it" % f("vai_bench_5.txt"),
         "setup": ("write", f("vai_bench_5.txt"), "video-ai bench one"),
         "check": ("file", f("vai_bench_5.txt"), "video-ai bench five"), "clean": [f("vai_bench_5.txt")]},
        {"id": 6, "task": "Open Paint", "check": ("proc", "mspaint.exe")},
        {"id": 7, "task": "Rename %s to vai_bench_7b.txt" % f("vai_bench_7.txt"),
         "setup": ("write", f("vai_bench_7.txt"), "x"), "check": ("exists", f("vai_bench_7b.txt")),
         "clean": [f("vai_bench_7.txt"), f("vai_bench_7b.txt")]},
        {"id": 8, "task": "Which 3 processes use the most memory right now? Answer with their names.",
         "check": ("answer", r"\w+")},
        {"id": 9, "task": "Write today's date in Notepad and save it as %s" % f("vai_bench_9.txt"),
         "check": ("file", f("vai_bench_9.txt"), datetime.date.today().strftime("%Y")), "clean": [f("vai_bench_9.txt")]},
        {"id": 10, "task": "Open Windows Settings at the Display page", "check": ("title", r"Settings")},
        {"id": 11, "task": "Open Microsoft Edge, go to https://en.wikipedia.org/wiki/Pune and tell me the first "
                           "sentence of the article", "check": ("answer", r"(?i)pune")},
        {"id": 12, "task": "Open Microsoft Edge, go to https://example.com and tell me the page heading",
         "check": ("answer", r"(?i)example domain")},
    ]


class Recorder:
    """Screen recording of one task with FFmpeg gdigrab (Windows). Stopped with 'q' so the MP4 is finalized."""

    def __init__(self, path: str):
        self.path, self.p = path, None

    def __enter__(self):
        import shutil
        exe = shutil.which("ffmpeg")
        if sys.platform != "win32" or not exe:
            return self
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.p = subprocess.Popen([exe, "-y", "-loglevel", "error", "-f", "gdigrab", "-framerate", "10", "-i", "desktop",
                                   "-vf", "scale=1280:-2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                                   "-movflags", "+faststart", self.path], stdin=subprocess.PIPE,
                                  creationflags=0x08000000)
        time.sleep(0.8)
        return self

    def __exit__(self, *a):
        if self.p:
            try:
                self.p.communicate(b"q", timeout=20)
            except Exception:  # noqa: BLE001
                self.p.kill()


def _clean(paths):
    import shutil
    for p in paths or []:
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            pass


def _check(core, chk, res) -> bool:
    k = chk[0]
    if k == "file":
        try:
            return chk[2].lower() in open(chk[1], encoding="utf-8-sig", errors="replace").read().lower()
        except OSError:
            return False
    if k == "exists":
        return os.path.exists(chk[1])
    if k == "dir":
        return os.path.isdir(chk[1])
    if k == "clip":
        return chk[1] in core.desktop.clipboard().replace(",", "").replace(" ", "")
    if k == "title":
        return any(re.search(chk[1], w["title"]) for w in core.desktop.windows())
    if k == "proc":
        return any(w["process"].lower() == chk[1] for w in core.desktop.windows())
    if k == "answer":
        return res.get("status") == "done" and bool(re.search(chk[1], res.get("answer", "")))
    return False


def run(core, only: str = "", out_dir: str = "bench_results", repeat: int = 1, record: str = "",
        budget: float = 0.0, max_turns: int = 0) -> int:
    sel = {int(x) for x in only.split(",") if x.strip()} if only else None
    rows = []
    for t in tasks():
        if sel and t["id"] not in sel:
            continue
        for rep in range(repeat):
            _clean(t.get("clean"))
            if t.get("setup") and t["setup"][0] == "write":
                with open(t["setup"][1], "w", encoding="utf-8") as f:
                    f.write(t["setup"][2])
            core.settings["confirm"] = "never"            # benchmark tasks are harmless and unattended
            if budget:
                core.settings["budget_usd"] = budget
            if max_turns:
                core.settings["max_turns"] = max_turns
            print("[%d] %s" % (t["id"], t["task"]), flush=True)
            video = os.path.join(record, "task%02d_run%d.mp4" % (t["id"], rep + 1)) if record else ""
            with Recorder(video) if video else _Null():
                jid = core.run(t["task"])
                res = core.wait(jid, 300)
            time.sleep(0.5)
            ok = _check(core, t["check"], res)
            u = res.get("usage") or {}
            row = {"id": t["id"], "rep": rep + 1, "task": t["task"], "ok": ok, "status": res.get("status"),
                   "s": round(res.get("ms", 0) / 1000, 2), "first_action_ms": res.get("first_action_ms"),
                   "llm_s": round(res.get("llm_ms", 0) / 1000, 2), "turns": res.get("turns"),
                   "tokens": sum(v for k, v in u.items() if "token" in k and "total" not in k and isinstance(v, (int, float))),
                   "replayed": res.get("replayed"), "answer": (res.get("answer") or "")[:200],
                   "cost_usd": res.get("cost_usd", 0), "model": res.get("model", ""),
                   "video": os.path.basename(video) if video and os.path.exists(video) else ""}
            rows.append(row)
            print("    %s in %.1f s (first action %s ms, %s turns)" % ("PASS" if ok else "FAIL", row["s"],
                                                                      row["first_action_ms"], row["turns"]), flush=True)
            _clean(t.get("clean"))
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    meta = {"model": rows[0]["model"] if rows else "", "provider": core.settings["provider"], "when": stamp,
            "total_cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 5)}
    with open(os.path.join(out_dir, "bench_%s.json" % stamp), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f, indent=1)
    passed = sum(r["ok"] for r in rows)
    avg = sum(r["s"] for r in rows) / max(1, len(rows))
    md = ["# video-ai benchmark %s" % stamp, "", "Model: `%s` (%s)" % (meta["model"], meta["provider"]), "",
          "**%d/%d passed, average %.1f s per task, total cost $%.4f**" % (passed, len(rows), avg, meta["total_cost_usd"]), "",
          "| # | task | result | time s | first action ms | model s | turns | tokens | cost $ | video |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append("| %d | %s | %s | %.1f | %s | %.1f | %s | %s | %.5f | %s |" % (
            r["id"], r["task"][:70], "✅" if r["ok"] else "❌ " + str(r["status"]), r["s"], r["first_action_ms"], r["llm_s"],
            r["turns"], r["tokens"], r["cost_usd"] or 0, r["video"]))
    with open(os.path.join(out_dir, "bench_%s.md" % stamp), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))
    return 0 if passed == len(rows) else 1


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
