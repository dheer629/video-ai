"""The 'director': turns confirmed facts + analysed footage into a professionally cut first draft.

What it does that a plain template does not:
- picks the best moment of every clip (sharp, steady, well exposed) and never puts two near-identical views together
- reframes for vertical/square around the subject, with slow push-ins and drifts (Ken Burns) instead of static frames
- evens out exposure between clips and applies a style grade (curves, warmth, vignette, grain)
- cuts on the music's beats, with transitions chosen by style, and a riser + whoosh sound design
- animates text (rise / pop / word-by-word), adds a brand lower-third bar, a logo watermark and an animated end card
Pacing and duration are parameters, so 'punchier', 'calmer' or '15 seconds' re-cut the draft; locked items survive."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from . import analyze, sfx, templates
from .timeline import Crop, Item, Timeline, nid

PRO = {
    "property_tour": {"motion": 0.05, "transitions": ["fade", "fade", "smoothleft", "fade"], "trans_frames": 12,
                      "grade": {"curves": "0/0 0.25/0.22 0.5/0.5 0.75/0.78 1/1", "warmth": 0.025, "vignette": 0.22,
                                "grain": 2, "saturation": 1.04, "contrast": 1.03},
                      "anim": "rise", "hook_anim": "words", "sfx": {"whoosh": 0.0, "riser": 0.35, "hit": 0.4},
                      "shot_s": (2.5, 5.0)},
    "product_promo": {"motion": 0.09, "transitions": ["smoothleft", "smoothup", "fade", "smoothright"], "trans_frames": 7,
                      "grade": {"curves": "0/0 0.2/0.15 0.5/0.52 0.8/0.86 1/1", "warmth": 0.01, "vignette": 0.15,
                                "grain": 0, "saturation": 1.12, "contrast": 1.07},
                      "anim": "pop", "hook_anim": "pop", "sfx": {"whoosh": 0.32, "riser": 0.35, "hit": 0.5},
                      "shot_s": (1.2, 3.0)},
    "daily_briefing": {"motion": 0.03, "transitions": ["fade"], "trans_frames": 8,
                       "grade": {"curves": "", "warmth": 0.0, "vignette": 0.0, "grain": 0, "saturation": 1.0,
                                 "contrast": 1.02},
                       "anim": "rise", "hook_anim": "rise", "sfx": {"whoosh": 0.0, "riser": 0.0, "hit": 0.0},
                       "shot_s": (3.0, 6.0)},
}
OPTIONAL = {"property_tour_30": ["balcony_2", "bedrooms", "exterior"], "product_promo_15": ["detail", "offer"],
            "travel_promo_20": ["scene_4", "scene_3"]}


def _an(a: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return json.loads(a.get("analysis") or "{}")
    except ValueError:
        return {}


def plan_durations(plan_name: str, seconds: Optional[float]) -> List[tuple]:
    """Scene list with seconds scaled to the requested total; optional scenes drop out when shots would get too
    short to read (< 1.6 s)."""
    plan = templates.PLANS[plan_name]
    scenes = list(plan["scenes"])
    total = float(seconds or plan["seconds"])
    drop = list(OPTIONAL.get(plan_name, []))
    while True:
        base = sum(s[1] for s in scenes)
        k = total / base
        if min(s[1] * k for s in scenes) >= 1.6 or not drop:
            break
        r = drop.pop(0)
        scenes = [s for s in scenes if s[0] != r]
    k = total / sum(s[1] for s in scenes)
    return [(r, s * k, t, au) for r, s, t, au in scenes]


def draft(plan_name: str, facts: Dict[str, Any], assets: List[Dict[str, Any]], brand: Dict[str, Any], fmt: str = "vertical",
          music_asset: Optional[Dict[str, Any]] = None, pace: float = 1.0, seconds: Optional[float] = None,
          sfx_assets: Optional[Dict[str, Dict[str, Any]]] = None, opener: Optional[int] = None) -> Timeline:
    plan = templates.PLANS[plan_name]
    style = plan["style"]
    pro = PRO[style]
    st = templates.STYLES[style]
    w, h = {"vertical": (1080, 1920), "square": (1080, 1080), "landscape": (1920, 1080)}[fmt]
    fps = 30
    tl = Timeline(fps, 1, w, h, style=style, meta={"plan": plan_name, "format": fmt, "pace": pace, "pro": True,
                                                   "seconds": seconds or plan["seconds"], "decisions": []})
    vt, ot, at = tl.track("video"), tl.track("overlay"), tl.track("audio")
    f = templates.derived(facts)
    usable = {a["id"]: a for a in assets if a["status"] == "ok" and a["kind"] in ("video", "image")}
    smap = dict(facts.get("scene_map") or {})
    if opener and opener in usable:
        first_role = plan["scenes"][0][0]
        for r, aid in list(smap.items()):
            if aid == opener:
                smap[r] = smap.get(first_role)
        smap[first_role] = opener
    unused = sorted((a for a in usable.values() if a["id"] not in smap.values()),
                    key=lambda a: -float(analyze.frame_scores(_an(a)).mean() if _an(a).get("n") else 0))
    beat_times = (_an(music_asset).get("beats") or []) if music_asset else []
    trans = max(4, int(round(pro["trans_frames"] / max(0.5, pace))))
    motion = pro["motion"] * min(1.6, max(0.5, pace))
    scenes = plan_durations(plan_name, seconds)
    target_total = sum(x[1] for x in scenes)
    pos, prev = 0, None
    texts, tcount = [], 0
    end_card_start = None
    for n, (role, secs, tmpl, audio) in enumerate(scenes):
        # scene boundary on a beat (within a quarter second) when music is present
        # the last scene always ends exactly at the requested duration
        end_t = analyze.snap((pos / fps) + secs, beat_times, 0.25) if role != scenes[-1][0] else target_total
        length = max(int(1.2 * fps), int(round(end_t * fps)) - pos)
        start = pos
        ov = trans if vt.items else 0
        if role == "end_card":
            end_card_start = start
            vt.items.append(Item(nid(), "card", start - ov, length + ov, label="End card", role=role,
                                 style={"bg": brand.get("color", "#1F2A44"), "transition": ov, "transition_type": "fade"}))
        else:
            a = usable.get(smap[role]) if role in smap else None
            if a is None and unused:
                # avoid a near-identical view right after the previous shot
                cands = [x for x in unused if not (prev and analyze.similarity(_an(prev), _an(x)) > 0.92)] or unused
                a = cands[0]
                unused.remove(a)
            if a is None:
                continue
            an = _an(a)
            dur = a["probe"].get("vduration") or a["probe"].get("duration") or secs
            need = (length + ov) / fps
            if a["kind"] == "video":
                s_in, score, why = analyze.best_window(an, need, dur)
            else:
                s_in, score, why = 0.0, 0.5, "photo"
            keys = analyze.subject_keys(an, s_in, need) if an.get("n") else []
            wide = a["probe"].get("orientation") == "landscape" and h > w
            mode = "contain" if (st["crop"] == "contain_wide" and wide and role in ("living", "exterior")) else "cover"
            ex = analyze.exposure_fix(an, s_in, need) if an.get("n") else {}
            # alternate push-in and pull-back, so consecutive shots don't all move the same way
            z0, z1 = (1.0, 1.0 + motion) if n % 2 == 0 else (1.0 + motion, 1.0 + motion * 0.3)
            col = dict(st["color"], saturation=pro["grade"]["saturation"], contrast=pro["grade"]["contrast"],
                       gamma=ex.get("gamma", 1.0))
            it = Item(nid(), "clip" if a["kind"] == "video" else "image", start - ov, length + ov, asset=a["id"],
                      hash=a["hash"], src_in=str(round(s_in, 3)), label=a.get("label") or role, role=role,
                      muted=(audio == "mute"), volume=0.9 if audio == "natural" else 0.0,
                      crop=Crop(mode=mode, keys=[{"t": k["t"], "x": k["x"], "y": k["y"]} for k in keys]),
                      color=col, illustrative=bool(a.get("illustrative")),
                      style={"transition": ov, "transition_type": pro["transitions"][n % len(pro["transitions"])],
                             "motion": {"z0": round(z0, 3), "z1": round(z1, 3)} if mode == "cover" else {},
                             "grade": pro["grade"]})
            vt.items.append(it)
            tl.meta["decisions"].append("%s: %s, %s at %.1f s (%s)" % (role, it.label, why, s_in, mode))
            prev = a
        if tmpl:
            txt = templates.fill(tmpl, f)
            if txt:
                texts.append(txt)
                tcount += 1
                lead = 6 if n else 3
                if role == "end_card":
                    lead = 2
                anim = pro["hook_anim"] if n == 0 else pro["anim"]
                tstyle = dict(st["text"], pos="center" if role == "end_card" else st["text"]["pos"], anim=anim,
                              bar=brand.get("accent", "") if role != "end_card" else "")
                if role == "end_card":
                    tstyle["pos"] = "center"
                # the call to action appears with the card (it must be readable for the whole end card)
                ot.items.append(Item(nid(), "text", start + lead - (ov if role == "end_card" else 0),
                                     length - lead + (ov if role == "end_card" else -6), text=txt, role=role,
                                     label="Text: " + role, style=tstyle))
        pos = start + length
    total = pos
    # end card: animated logo above the call to action
    if end_card_start is not None and brand.get("logo"):
        ot.items.append(Item(nid(), "logo", end_card_start + 2, total - end_card_start - 2, label="Logo", role="end_card",
                             style={"png": brand["logo"], "anim": "pop", "pos": "upper", "width": 0.55}))
    # attribution for reused footage/music (CC BY / BY-SA): a small credit line on the end card
    if end_card_start is not None and facts.get("credits_short"):
        ot.items.append(Item(nid(), "text", end_card_start, total - end_card_start, text=facts["credits_short"],
                             role="credits", label="Credits",
                             style={"size": 26, "fg": "#FFFFFF", "bg": "#00000000", "pos": "lower", "weight": 400}))
    # brand watermark during the story (not over the end card)
    if brand.get("logo"):
        tl.meta["watermark"] = {"png": brand["logo"], "until": end_card_start or total, "opacity": 0.9, "width": 0.24}
    # music + sound design
    if music_asset:
        at.items.append(Item(nid(), "audio", 0, total, asset=music_asset["id"], hash=music_asset["hash"], volume=0.7,
                             fade_in=10, fade_out=40, duck=True, label="Music"))
    if sfx_assets:
        cuts = [i.start for i in vt.items[1:]]
        lv = pro["sfx"]
        if lv["whoosh"] and "whoosh" in sfx_assets:
            for c in cuts[:-1]:
                at.items.append(Item(nid(), "audio", max(0, c - 8), 17, asset=sfx_assets["whoosh"]["id"],
                                     hash=sfx_assets["whoosh"]["hash"], volume=lv["whoosh"], label="SFX whoosh", role="sfx"))
        if end_card_start and lv["riser"] and "riser" in sfx_assets:
            at.items.append(Item(nid(), "audio", max(0, end_card_start - 40), 42, asset=sfx_assets["riser"]["id"],
                                 hash=sfx_assets["riser"]["hash"], volume=lv["riser"], label="SFX riser", role="sfx"))
        if end_card_start and lv["hit"] and "hit" in sfx_assets:
            at.items.append(Item(nid(), "audio", end_card_start + 2, 27, asset=sfx_assets["hit"]["id"],
                                 hash=sfx_assets["hit"]["hash"], volume=lv["hit"], label="SFX hit", role="sfx"))
    tl.meta["guard"] = templates.guard(texts, facts)
    tl.meta["omitted"] = [k for k in plan.get("report_missing", []) if not facts.get(k)]
    tl.meta["bpm"] = (_an(music_asset).get("bpm") if music_asset else None)
    return tl


def prepare(studio, pid: int) -> Dict[str, Any]:
    """Analyses every clip (cached) and registers the generated sound effects as project assets."""
    assets = studio.lib.assets(pid)
    for a in assets:
        if a["status"] == "ok" and a["kind"] in ("video", "audio") and not a.get("analysis"):
            analyze.analyze_asset(studio.lib, a["id"])
    have = {a["label"]: a for a in studio.lib.assets(pid)}
    out = {}
    for name, path in sfx.ensure(studio.cache).items():
        lab = "SFX %s (generated)" % name
        out[name] = have.get(lab) or studio.lib.import_file(pid, path, label=lab)
    return {"assets": studio.lib.assets(pid), "sfx": out}


def build(studio, pid: int, plan_name: str, fmt: str = "vertical", pace: float = 1.0,
          seconds: Optional[float] = None, opener: Optional[int] = None) -> Timeline:
    prep = prepare(studio, pid)
    facts = studio.lib.facts(pid)
    r = studio.db.one("SELECT brand_id FROM projects WHERE id=?", (pid,))
    brand = studio.lib.brand_data(r["brand_id"]) if r and r["brand_id"] else {}
    assets = [a for a in prep["assets"] if not a["label"].startswith("SFX ")]
    music = next((a for a in assets if a["kind"] == "audio" and a["status"] == "ok"), None)
    tl = draft(plan_name, facts, assets, brand, fmt, music, pace, seconds, prep["sfx"], opener)
    studio.db.put("plan:%d" % pid, {"plan": plan_name, "format": fmt, "pace": pace, "seconds": seconds, "opener": opener})
    return tl
