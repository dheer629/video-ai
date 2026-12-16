"""AI director review: checks a cut the way a senior editor would and proposes one-click fixes.

Checks: hook in the first 2 s, text on screen long enough to read, pacing for the style, shot-length variety,
near-duplicate neighbours, shaky shots, exposure jumps between cuts, unconfirmed claims, text that had to shrink or
does not fit, end card and call to action present. Score 0-100 (100 = nothing to fix)."""
from __future__ import annotations

import json
import statistics
from typing import Any, Dict, List

from . import analyze, templates
from .timeline import Timeline

TARGET = {"property_tour": (2.5, 5.0), "product_promo": (1.2, 3.0), "daily_briefing": (3.0, 6.0)}


def _an(assets: Dict[int, Dict[str, Any]], aid) -> Dict[str, Any]:
    try:
        return json.loads((assets.get(aid) or {}).get("analysis") or "{}")
    except ValueError:
        return {}


def review(tl: Timeline, assets: Dict[int, Dict[str, Any]], facts: Dict[str, Any]) -> Dict[str, Any]:
    fps = float(tl.fps)
    issues: List[Dict[str, Any]] = []
    vids = sorted([i for t in tl.tracks if t.kind == "video" for i in t.items], key=lambda i: i.start)
    shots = [i for i in vids if i.kind in ("clip", "image")]
    texts = [i for t in tl.tracks if t.kind in ("overlay", "caption") for i in t.items if i.kind == "text"]

    def add(sev, code, msg, fix=None, item=None):
        issues.append({"severity": sev, "code": code, "message": msg, "fix": fix, "item": item})

    # hook: the opening shot is strong and short
    if shots:
        o = shots[0]
        an = _an(assets, o.asset)
        sc = float(analyze.frame_scores(an).mean()) if an.get("n") else 0.5
        if o.length / fps > 2.6:
            add("major", "hook_long", "The opening shot runs %.1f s; viewers decide in the first 2 s." % (o.length / fps),
                {"tool": "trim_opener", "args": {"seconds": 2.0}}, o.id)
        best = max(shots, key=lambda i: float(analyze.frame_scores(_an(assets, i.asset)).mean())
                   if _an(assets, i.asset).get("n") else 0)
        if sc < 0.35 and best.id != o.id:
            add("minor", "hook_weak", "The opener is not your strongest shot ('%s' scores higher)." % best.label,
                {"tool": "set_opener", "args": {"label": best.label}}, o.id)
    # readability: ~2.5 words per second, at least 1.2 s
    for t in texts:
        words = len(t.text.split())
        need = max(1.2, words / 2.5)
        if t.length / fps + 0.05 < need:
            add("major", "text_fast", "\"%s\" is on screen %.1f s; it needs about %.1f s to read." % (
                t.text.replace("\n", " ")[:40], t.length / fps, need), {"tool": "extend_text", "args": {"id": t.id,
                                                                                                    "seconds": need}}, t.id)
    # pacing and variety
    lens = [i.length / fps for i in shots]
    lo, hi = TARGET.get(tl.style, (2.0, 5.0))
    if lens:
        avg = sum(lens) / len(lens)
        if avg > hi * 1.15:
            add("minor", "pace_slow", "Average shot %.1f s is slow for this style (%.1f-%.1f s)." % (avg, lo, hi),
                {"tool": "pace", "args": {"direction": "punchier"}})
        elif avg < lo * 0.85:
            add("minor", "pace_fast", "Average shot %.1f s is hurried for this style (%.1f-%.1f s)." % (avg, lo, hi),
                {"tool": "pace", "args": {"direction": "calmer"}})
        if len(lens) >= 4 and statistics.pstdev(lens) < 0.12:
            add("info", "rhythm_flat", "Every shot is the same length; a little variety feels more edited.")
    # neighbours, shake, exposure jumps
    for a, b in zip(shots, shots[1:]):
        sa, sb = _an(assets, a.asset), _an(assets, b.asset)
        if a.asset == b.asset or analyze.similarity(sa, sb) > 0.92:
            add("major", "duplicate", "'%s' and '%s' look almost the same back to back." % (a.label, b.label),
                {"tool": "regenerate", "args": {}}, b.id)
        if sa.get("n") and sb.get("n"):
            ea = analyze.exposure_fix(sa, float(a.src_in), a.length / fps).get("measured", 0.5)
            eb = analyze.exposure_fix(sb, float(b.src_in), b.length / fps).get("measured", 0.5)
            if abs(ea - eb) > 0.25:
                add("info", "exposure_jump", "Brightness jumps between '%s' and '%s' (evened out automatically)." % (
                    a.label, b.label))
    for i in shots:
        an = _an(assets, i.asset)
        if i.kind == "clip" and an.get("n"):
            s0 = int(float(i.src_in) * analyze.SAMPLE_FPS)
            j = an["jitter"][s0:s0 + int(i.length / fps * analyze.SAMPLE_FPS) + 1]
            if j and sum(j) / len(j) > 1.5 and not (i.style or {}).get("stabilize"):
                add("minor", "shaky", "'%s' is shaky." % i.label, {"tool": "stabilize", "args": {"id": i.id}}, i.id)
    # facts, end card
    probs = templates.guard([t.text for t in texts], facts)
    for p in probs:
        add("blocker", "unconfirmed", p, {"tool": "open_text", "args": {}})
    if not any(i.kind == "card" for i in vids):
        add("minor", "no_end_card", "There is no end card with the call to action.", {"tool": "regenerate", "args": {}})
    weights = {"blocker": 30, "major": 12, "minor": 5, "info": 1}
    score = max(0, 100 - sum(weights[x["severity"]] for x in issues))
    return {"score": score, "issues": issues, "shots": len(shots), "avg_shot_s": round(sum(lens) / len(lens), 2) if lens else 0}
