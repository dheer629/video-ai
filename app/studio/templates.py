"""Draft generation from TYPED, CONFIRMED facts. Industry differences live in template data (property tour, product
promotion), not in code. The fact guard blocks invented prices, numbers, amenities, approvals or guarantees: every
number or currency in on-screen text must come from a confirmed fact, and missing fields are simply omitted."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .timeline import Crop, Item, Timeline, nid

STYLES = {
    "property_tour": {"color": {"saturation": 1.03, "contrast": 1.02, "brightness": 0.0}, "transition": 8,
                      "text": {"size": 74, "fg": "#FFFFFF", "bg": "#000000B8", "pos": "lower", "weight": 600},
                      "crop": "contain_wide"},
    "product_promo": {"color": {"saturation": 1.10, "contrast": 1.06, "brightness": 0.0}, "transition": 5,
                      "text": {"size": 72, "fg": "#FFFFFF", "bg": "#9C2F17E6", "pos": "lower", "weight": 800},
                      "crop": "cover"},
    "daily_briefing": {"color": {"saturation": 1.0, "contrast": 1.0, "brightness": 0.0}, "transition": 6,
                       "text": {"size": 58, "fg": "#FFFFFF", "bg": "#1F2A44DD", "pos": "lower", "weight": 600},
                       "crop": "cover"},
}

# Scene plans: (role, seconds, text template or None, audio)  - {placeholders} are filled only from confirmed facts;
# a line whose placeholders are missing is left out entirely.
PLANS = {
    "property_tour_30": {
        "style": "property_tour", "seconds": 30, "report_missing": ["price", "area", "travel_time", "returns"],
        "scenes": [("balcony_reveal", 2, "Start with the {feature_hook}.", "mute"),
                   ("exterior", 4, "{bedrooms}-bedroom apartment • {city}", "mute"),
                   ("living", 6, None, "mute"),
                   ("kitchen", 5, "{kitchen_label}", "mute"),
                   ("bedrooms", 6, "{bedroom_labels}", "mute"),
                   ("balcony_2", 4, None, "natural"),
                   ("end_card", 3, "{cta}\n{contact}", "mute")]},
    "travel_promo_20": {
        "style": "property_tour", "seconds": 20, "report_missing": ["price"],
        "scenes": [("hero", 3, "{headline}", "mute"),
                   ("scene_1", 4, "{line_1}", "mute"),
                   ("scene_2", 4, "{line_2}", "mute"),
                   ("scene_3", 4, "{line_3}", "mute"),
                   ("scene_4", 2, None, "mute"),
                   ("end_card", 3, "{cta}\n{contact}", "mute")]},
    "product_promo_15": {
        "style": "product_promo", "seconds": 15, "report_missing": ["price"],
        "scenes": [("hero", 2, "{product}", "mute"),
                   ("demo", 5, "{benefit_1}", "mute"),
                   ("detail", 4, "{benefit_2}", "mute"),
                   ("offer", 2, "{offer}", "mute"),
                   ("end_card", 2, "{cta}\n{contact}", "mute")]},
}

FORBIDDEN = re.compile(r"\b(guarantee[ds]?|assured returns?|approved|certified|best price|lowest price|ready to move|"
                       r"no\.? ?1|award[- ]winning|limited time only|returns? of)\b", re.I)
NUM = re.compile(r"(?:[₹$€£]\s?)?\d[\d,.]*\s?(?:%|ml|l|kg|g|sq\.? ?ft|sqft|m²|km|min|cr|lakh|k)?", re.I)


def fill(template: str, facts: Dict[str, Any]) -> Optional[str]:
    keys = re.findall(r"{(\w+)}", template)
    vals = {}
    for k in keys:
        v = facts.get(k)
        if v in (None, "", [], False):
            return None                        # omit the line cleanly
        vals[k] = v if not isinstance(v, list) else " • ".join(map(str, v))
    return template.format(**vals)


def derived(facts: Dict[str, Any]) -> Dict[str, Any]:
    """Text fields computed from confirmed facts only."""
    f = dict(facts)
    feats = [x.lower() for x in facts.get("features", [])]
    if "balcony" in feats:
        f["feature_hook"] = "balcony"
    if "separate kitchen" in feats:
        f["kitchen_label"] = "Separate kitchen"
    if facts.get("room_map_confirmed") and facts.get("bedroom_names"):
        f["bedroom_labels"] = " • ".join(facts["bedroom_names"])
    c = facts.get("contact") or {}
    f["cta"] = facts.get("cta") or c.get("cta")
    # a phone number or URL must never wrap mid-way: non-breaking spaces inside it
    f["contact"] = c.get("route").replace(" ", "\u00a0") if c.get("route") else None
    for n, ln in enumerate(facts.get("lines") or [], 1):
        f["line_%d" % n] = ln
    benefits = facts.get("benefits") or []
    for n, b in enumerate(benefits[:2], 1):
        f["benefit_%d" % n] = b
    o = facts.get("offer") or {}
    if o.get("text") and o.get("valid_until"):     # an offer without a validity date is not shown
        f["offer"] = "%s (until %s)" % (o["text"], o["valid_until"])
    return f


def guard(texts: List[str], facts: Dict[str, Any]) -> List[str]:
    """Problems with on-screen text: numbers/currency not backed by a confirmed fact, or claims nobody confirmed."""
    corpus = " ".join(_flatten(facts)).lower().replace(",", "")
    probs = []
    for t in texts:
        for m in NUM.finditer(t):
            tok = m.group(0).strip().lower().replace(",", "")
            digits = re.sub(r"[^\d.]", "", tok)
            if digits and digits.strip(".") and digits.strip(".") not in corpus:
                probs.append("'%s' in \"%s\" is not a confirmed fact" % (m.group(0).strip(), t))
        if re.search(r"[₹$€£]", t) and not (facts.get("price") or (facts.get("offer") or {}).get("text")):
            probs.append("currency in \"%s\" but no confirmed price" % t)
        cl = FORBIDDEN.search(t)
        if cl and cl.group(0).lower() not in corpus:
            probs.append("claim '%s' in \"%s\" was not confirmed" % (cl.group(0), t))
    return probs


def _flatten(x) -> List[str]:
    if isinstance(x, dict):
        return [s for v in x.values() for s in _flatten(v)]
    if isinstance(x, list):
        return [s for v in x for s in _flatten(v)]
    return [str(x)] if x not in (None, False) else []


def draft(plan_name: str, facts: Dict[str, Any], assets: List[Dict[str, Any]], brand: Dict[str, Any],
          fmt: str = "vertical", music_asset: Optional[Dict[str, Any]] = None) -> Timeline:
    """Builds the editable first cut. scene_map in facts maps roles to asset ids (owner-confirmed); unmapped roles use
    the next unused asset; roles with no footage are skipped (except end cards, which are generated)."""
    plan = PLANS[plan_name]
    st = STYLES[plan["style"]]
    w, h = {"vertical": (1080, 1920), "square": (1080, 1080), "landscape": (1920, 1080)}[fmt]
    tl = Timeline(30, 1, w, h, style=plan["style"], meta={"plan": plan_name, "format": fmt})
    vt, ot, at = tl.track("video"), tl.track("overlay"), tl.track("audio")
    f = derived(facts)
    by_id = {a["id"]: a for a in assets if a["status"] == "ok" and a["kind"] in ("video", "image")}
    smap = {k: v for k, v in (facts.get("scene_map") or {}).items()}
    unused = [a for a in by_id.values() if a["id"] not in smap.values()]
    pos = 0
    trans = st["transition"]
    texts = []
    for n, (role, secs, tmpl, audio) in enumerate(plan["scenes"]):
        length = int(secs * 30)
        start = pos
        ov = trans if vt.items else 0
        if role == "end_card":
            it = Item(nid(), "card", start - ov, length + ov, label="End card", role=role,
                      style={"bg": brand.get("color", "#1F2A44"), "transition": ov, "logo": brand.get("logo", "")})
            vt.items.append(it)
        else:
            a = by_id.get(smap[role]) if role in smap else (unused.pop(0) if unused else None)
            if a is None:
                continue
            dur = a["probe"].get("vduration") or a["probe"].get("duration") or secs
            need = (length + ov) / 30.0
            src_in = max(0.0, min(dur - need - 0.05, dur * 0.25)) if a["kind"] == "video" else 0.0
            wide = a["probe"].get("orientation") == "landscape" and h > w
            mode = "contain" if (st["crop"] == "contain_wide" and wide and role in ("living", "exterior")) else "cover"
            it = Item(nid(), "clip" if a["kind"] == "video" else "image", start - ov, length + ov, asset=a["id"],
                      hash=a["hash"], src_in=str(round(src_in, 3)), label=a.get("label") or role, role=role,
                      muted=(audio == "mute"), volume=1.0 if audio == "natural" else 0.0,
                      crop=Crop(mode=mode), color=dict(st["color"]), style={"transition": ov},
                      illustrative=bool(a.get("illustrative")))
            vt.items.append(it)
        if tmpl:
            txt = fill(tmpl, f)
            if txt:
                texts.append(txt)
                ot.items.append(Item(nid(), "text", start + (6 if n else 0), length - (12 if n else 6), text=txt,
                                     role=role, label="Text: " + role,
                                     style=dict(st["text"], pos="center" if role == "end_card" else st["text"]["pos"])))
        pos = start + length
    if music_asset:
        at.items.append(Item(nid(), "audio", 0, pos, asset=music_asset["id"], hash=music_asset["hash"], volume=0.6,
                             fade_in=15, fade_out=30, duck=True, label="Music"))
    tl.meta["guard"] = guard(texts, facts)
    tl.meta["omitted"] = [k for k in plan.get("report_missing", []) if not facts.get(k)]
    return tl
