"""Editing assistant: plain-language (English / Hinglish) requests become editor actions.

Three layers:
1. Tools - every editing operation the assistant can perform (also used by the review's one-click fixes).
2. Built-in intent parser - understands the common requests with no AI model at all ("make it punchier",
   "15 seconds", "start with the kitchen", "bada text", "warmer", "export all").
3. Optional LOCAL model - for open-ended requests, an OpenAI-compatible server running on this PC (Ollama,
   LM Studio, llama.cpp). Only loopback addresses are accepted: nothing leaves the computer.
One request = one undo step. The fact guard still applies to any text the assistant writes."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from . import director, render, review, templates
from .timeline import Editor, Timeline, regenerate

SUGGESTIONS = ["Make it punchier", "Calmer and more elegant", "Make it 15 seconds", "Bigger text", "Warmer colours",
               "Fix everything the review found", "Smooth transitions", "Export all formats"]


class Session:
    """The open project as the assistant sees it."""

    def __init__(self, studio, pid: int, ed: Editor, on_change: Callable[[], None] = lambda: None):
        self.studio, self.pid, self.ed, self.on_change = studio, pid, ed, on_change

    @property
    def tl(self) -> Timeline:
        return self.ed.tl

    def params(self) -> Dict[str, Any]:
        p = self.studio.db.get("plan:%d" % self.pid) or {}
        p.setdefault("plan", self.tl.meta.get("plan") or "property_tour_30")
        p.setdefault("format", self.tl.meta.get("format") or "vertical")
        p.setdefault("pace", 1.0)
        return p

    def assets(self) -> Dict[int, Dict[str, Any]]:
        return {a["id"]: a for a in self.studio.lib.assets(self.pid)}

    def replace(self, new: Timeline) -> None:
        """Swap in a regenerated cut, keeping locked items, as a single undo step."""
        merged = regenerate(self.tl, new)
        self.ed._snap()
        self.ed.tl.__dict__.update(merged.__dict__)

    def items(self, kind: str = "", role: str = ""):
        for t in self.tl.tracks:
            for i in t.items:
                if (not kind or i.kind == kind) and (not role or i.role == role):
                    yield i


# --------------------------------------------------------------------------------------------- tools
def _regen(s: Session, **change) -> str:
    p = dict(s.params(), **change)
    new = director.build(s.studio, s.pid, p["plan"], p.get("format", "vertical"), float(p.get("pace", 1.0)),
                         p.get("seconds"), p.get("opener"))
    s.replace(new)
    return "Re-cut the draft (%s, pace %.2f%s)." % (p.get("format"), float(p.get("pace", 1)),
                                                    ", %d s" % p["seconds"] if p.get("seconds") else "")


def t_regenerate(s: Session) -> str:
    return _regen(s)


def t_pace(s: Session, direction: str = "punchier") -> str:
    p = s.params()
    k = 1.35 if direction == "punchier" else 1 / 1.35
    pace = max(0.6, min(2.0, float(p.get("pace", 1.0)) * k))
    return _regen(s, pace=round(pace, 3)) + (" Faster cuts, quicker transitions, more motion." if k > 1 else
                                              " Longer, steadier shots and softer transitions.")


def t_duration(s: Session, seconds: float) -> str:
    seconds = max(6, min(120, float(seconds)))
    return _regen(s, seconds=seconds)


def t_format(s: Session, fmt: str) -> str:
    return _regen(s, format=fmt) + " Crops and text were re-laid out for %s." % fmt


def _find_asset(s: Session, words: str) -> Optional[Dict[str, Any]]:
    w = words.lower().strip()
    best = None
    for a in s.assets().values():
        if a["status"] != "ok" or a["kind"] not in ("video", "image") or a["label"].startswith("SFX "):
            continue
        lab = a["label"].lower()
        if w == lab:
            return a
        if w and (w in lab or any(x in lab for x in w.split() if len(x) > 3)):
            best = best or a
    return best


def t_opener(s: Session, label: str) -> str:
    a = _find_asset(s, label)
    if not a:
        return "I couldn't find a clip called '%s'." % label
    return _regen(s, opener=a["id"]) + " '%s' now opens the video." % a["label"]


def t_text_size(s: Session, factor: float) -> str:
    n = 0
    s.ed._snap()
    for i in s.items("text"):
        i.style = dict(i.style, size=int(max(36, min(140, i.style.get("size", 64) * factor))))
        n += 1
    return "Text %s on %d layer(s)." % ("enlarged" if factor > 1 else "reduced", n)


def t_text_anim(s: Session, anim: str) -> str:
    s.ed._snap()
    for i in s.items("text"):
        i.style = dict(i.style, anim=anim)
    return "Text now animates: %s." % anim


def t_set_text(s: Session, role: str, text: str) -> str:
    facts = s.studio.lib.facts(s.pid)
    probs = templates.guard([text], facts)
    if probs:
        return "Not changed - " + "; ".join(probs) + ". Add it to the confirmed facts first."
    hit = [i for i in s.items("text") if i.role == role or role in (i.label or "").lower()]
    if not hit:
        return "There is no text for '%s'." % role
    s.ed.set(hit[0].id, text=text)
    return "Text for %s changed." % role


def t_colour(s: Session, warmth: float = 0.0, saturation: float = 0.0, contrast: float = 0.0) -> str:
    s.ed._snap()
    for i in s.items():
        if i.kind not in ("clip", "image"):
            continue
        c = dict(i.color or {})
        c["saturation"] = round(max(0.6, min(1.5, c.get("saturation", 1.0) + saturation)), 3)
        c["contrast"] = round(max(0.8, min(1.3, c.get("contrast", 1.0) + contrast)), 3)
        i.color = c
        g = dict((i.style or {}).get("grade") or {})
        g["warmth"] = round(max(-0.08, min(0.08, g.get("warmth", 0.0) + warmth)), 3)
        i.style = dict(i.style, grade=g)
    parts = [x for x, v in (("warmer" if warmth > 0 else "cooler", warmth), ("more colourful" if saturation > 0 else
             "more natural colour", saturation), ("more contrast" if contrast > 0 else "softer contrast", contrast)) if v]
    return "Colour: " + ", ".join(parts) + "."


def t_music(s: Session, delta: float) -> str:
    s.ed._snap()
    for i in s.items("audio"):
        if i.role != "sfx":
            i.volume = round(max(0.0, min(1.5, i.volume + delta)), 2)
    return "Music %s." % ("louder" if delta > 0 else "softer")


def t_sfx(s: Session, on: bool) -> str:
    s.ed._snap()
    n = 0
    for i in s.items("audio", "sfx"):
        i.muted = not on
        n += 1
    return ("Sound effects on (%d)." % n) if on else "Sound effects off."


def t_motion(s: Session, level: str) -> str:
    s.ed._snap()
    k = {"more": 1.6, "less": 0.5, "none": 0.0}[level]
    for i in s.items():
        m = (i.style or {}).get("motion")
        if m:
            z0, z1 = m.get("z0", 1.0), m.get("z1", 1.0)
            i.style = dict(i.style, motion={"z0": round(1 + (z0 - 1) * k, 3), "z1": round(1 + (z1 - 1) * k, 3)})
    return {"more": "More camera movement.", "less": "Gentler movement.", "none": "Static framing."}[level]


def t_transitions(s: Session, kind: str) -> str:
    s.ed._snap()
    names = {"smooth": ["smoothleft", "smoothup", "fade"], "fade": ["fade"], "cut": [], "slide": ["slideleft", "slideup"]}[kind]
    for n, i in enumerate(sorted((x for x in s.items() if x.kind in ("clip", "image", "card")), key=lambda x: x.start)):
        if n == 0:
            continue
        if not names:
            ov = (i.style or {}).get("transition", 0)
            if ov:
                i.start += ov
                i.length -= ov
            i.style = dict(i.style, transition=0)
        else:
            i.style = dict(i.style, transition_type=names[n % len(names)])
    return "Transitions: %s." % kind


def t_lock(s: Session, role: str, on: bool = True) -> str:
    n = 0
    for i in s.items():
        if i.role == role or role in (i.label or "").lower():
            i.locked = on
            n += 1
    s.ed.dirty = True
    return "%s %d item(s) for '%s'." % ("Locked" if on else "Unlocked", n, role)


def t_extend_text(s: Session, id: str, seconds: float) -> str:
    _, it = s.tl.find(id)
    want = int(seconds * float(s.tl.fps)) + 2
    room = s.tl.length - it.start
    s.ed.set(id, length=min(room, max(it.length, want)), start=max(0, it.start - max(0, want - room)))
    return "Text stays up longer."


def t_trim_opener(s: Session, seconds: float = 2.0) -> str:
    vids = sorted((i for i in s.items() if i.kind in ("clip", "image", "card")), key=lambda i: i.start)
    if not vids:
        return "No shots."
    o = vids[0]
    cut = o.length - int(seconds * float(s.tl.fps))
    if cut <= 0:
        return "The opener is already short."
    s.ed._snap()
    o.length -= cut
    for t in s.tl.tracks:
        for i in t.items:
            if i is not o and i.start >= o.start + 1:
                i.start = max(0, i.start - cut)
    return "Opener shortened to %.1f s; everything after it moved up." % seconds


def t_stabilize(s: Session, id: str = "") -> str:
    s.ed._snap()
    n = 0
    for i in s.items("clip"):
        if not id or i.id == id:
            i.style = dict(i.style, stabilize=True)
            n += 1
    return "Stabilization on for %d clip(s)." % n


def t_review(s: Session) -> str:
    r = review.review(s.tl, s.assets(), s.studio.lib.facts(s.pid))
    if not r["issues"]:
        return "Director review: %d/100 - nothing to fix." % r["score"]
    return "Director review: %d/100.\n" % r["score"] + "\n".join("• %s" % x["message"] for x in r["issues"][:8])


def t_apply_fixes(s: Session) -> str:
    done = []
    for _ in range(3):                                   # fixes can reveal new issues; three passes at most
        r = review.review(s.tl, s.assets(), s.studio.lib.facts(s.pid))
        todo = [x for x in r["issues"] if x.get("fix") and x["fix"]["tool"] in TOOLS and x["fix"]["tool"] != "open_text"]
        if not todo:
            break
        regen = [x for x in todo if x["fix"]["tool"] in ("regenerate", "pace", "set_opener")]
        for x in (regen[:1] if regen else todo):
            try:
                done.append(TOOLS[x["fix"]["tool"]][0](s, **x["fix"]["args"]))
            except Exception as exc:  # noqa: BLE001
                done.append("Could not apply '%s': %s" % (x["code"], exc))
    r = review.review(s.tl, s.assets(), s.studio.lib.facts(s.pid))
    return ("\n".join("• " + d for d in done) + "\n" if done else "") + "Director review now: %d/100." % r["score"]


def t_export(s: Session, preset: str = "vertical_1080") -> str:
    s.studio.save(s.pid, s.tl, "assistant export")
    s.ed.dirty = False
    presets = list(render.PRESETS)[:3] if preset == "all" else [preset]
    ids = [s.studio.enqueue_render(s.pid, p) for p in presets]
    return "Queued %d export(s): %s." % (len(ids), ", ".join(presets))


def t_undo(s: Session) -> str:
    return "Undone." if s.ed.undo() else "Nothing to undo."


TOOLS: Dict[str, Tuple[Callable[..., str], str]] = {
    "regenerate": (t_regenerate, "re-cut the draft from the footage (locked items stay)"),
    "pace": (t_pace, "direction: punchier|calmer"),
    "duration": (t_duration, "seconds: number"),
    "set_format": (t_format, "fmt: vertical|square|landscape"),
    "set_opener": (t_opener, "label: clip name to open with"),
    "text_size": (t_text_size, "factor: e.g. 1.15 bigger, 0.87 smaller"),
    "text_anim": (t_text_anim, "anim: rise|pop|words"),
    "set_text": (t_set_text, "role: scene role, text: new text (must use confirmed facts only)"),
    "colour": (t_colour, "warmth, saturation, contrast: small deltas like 0.02 / 0.08 / 0.05"),
    "music": (t_music, "delta: e.g. 0.15 or -0.15"),
    "sfx": (t_sfx, "on: true|false"),
    "motion": (t_motion, "level: more|less|none"),
    "transitions": (t_transitions, "kind: smooth|fade|cut|slide"),
    "lock": (t_lock, "role, on: true|false"),
    "extend_text": (t_extend_text, "id, seconds"),
    "trim_opener": (t_trim_opener, "seconds"),
    "stabilize": (t_stabilize, "id (optional)"),
    "review": (t_review, "score the cut and list problems"),
    "apply_fixes": (t_apply_fixes, "apply the review's fixes"),
    "export": (t_export, "preset: vertical_1080|square_1080|landscape_1080|all"),
    "undo": (t_undo, "undo the last change"),
}

# --------------------------------------------------------------------------------------------- built-in intents
MORE = r"(more|zyada|jyada|aur|thoda aur|extra)"
LESS = r"(less|kam|thoda kam|reduce)"
RULES: List[Tuple[str, Callable[[re.Match], Tuple[str, Dict[str, Any]]]]] = [
    (r"\b(undo|wapas|revert|pehle jaisa)\b", lambda m: ("undo", {})),
    (r"\b(fix (it|everything|all)|apply (the )?fixes|make it (better|pro|professional)|polish|sudhar|theek kar)",
     lambda m: ("apply_fixes", {})),
    (r"\b(review|score|check|kaisa hai|how is it)\b", lambda m: ("review", {})),
    (r"\b(re-?cut|regenerate|new (draft|version)|dobara|phir se)\b", lambda m: ("regenerate", {})),
    (r"(\d{1,3})\s*(s|sec|secs|second|seconds|second ka|sec ka)\b", lambda m: ("duration", {"seconds": int(m.group(1))})),
    (r"\b(punch|punchier|faster|energetic|snappier|dynamic|tez|jaldi|fast)\b", lambda m: ("pace", {"direction": "punchier"})),
    (r"\b(calm|calmer|slower|relaxed|elegant|dheere|dheema|aaram se|slow)\b", lambda m: ("pace", {"direction": "calmer"})),
    (r"\b(square|1:1|instagram post)\b", lambda m: ("set_format", {"fmt": "square"})),
    (r"\b(landscape|16:9|youtube|horizontal)\b", lambda m: ("set_format", {"fmt": "landscape"})),
    (r"\b(vertical|9:16|reels?|shorts|story)\b", lambda m: ("set_format", {"fmt": "vertical"})),
    (r"\b(?:start|open|begin|shuru)\w*\s+(?:it\s+|the video\s+)?(?:with|from|on|se|karo)?\s*(?:the\s+)?([a-z][\w ]{2,30}?)(?:\s+(?:shot|clip|scene))?(?:$|[.,!]| and )",
     lambda m: ("set_opener", {"label": m.group(1).strip()})),
    (r"((bigger|larger|bada|badaa|bade|increase)\s+(the\s+)?(text|font|title|letters)|(text|font|title)\s+(bigger|larger|bada|badaa))",
     lambda m: ("text_size", {"factor": 1.15})),
    (r"((smaller|chhota|chota|chote)\s+(the\s+)?(text|font|title)|(text|font|title)\s+(smaller|chhota|chota))",
     lambda m: ("text_size", {"factor": 0.87})),
    (r"\b(word by word|typewriter|ek ek word)\b", lambda m: ("text_anim", {"anim": "words"})),
    (r"\b(warm|warmer|garam|golden)\b", lambda m: ("colour", {"warmth": 0.02})),
    (r"\b(cool|cooler|thanda|bluish)\b", lambda m: ("colour", {"warmth": -0.02})),
    (MORE + r"\s+(colou?r|saturation|vibrant)|\bvibrant\b|\bcolourful\b|\bcolorful\b",
     lambda m: ("colour", {"saturation": 0.08})),
    (LESS + r"\s+(colou?r|saturation)|natural colou?rs?|\bmuted\b", lambda m: ("colour", {"saturation": -0.08})),
    (MORE + r"\s+contrast", lambda m: ("colour", {"contrast": 0.05})),
    (LESS + r"\s+contrast|softer look", lambda m: ("colour", {"contrast": -0.05})),
    (r"music\s+(louder|up|tez|zyada)|(louder|increase)\s+(the\s+)?music", lambda m: ("music", {"delta": 0.15})),
    (r"music\s+(quieter|softer|down|lower|kam|dheema)|(quieter|lower)\s+(the\s+)?music", lambda m: ("music", {"delta": -0.15})),
    (r"\b(no|remove|mute|band|without)\s+(the\s+)?(sfx|sound effects?|whoosh)", lambda m: ("sfx", {"on": False})),
    (r"\b(add|with|turn on)\s+(the\s+)?(sfx|sound effects?|whoosh)", lambda m: ("sfx", {"on": True})),
    (r"\b(no|stop)\s+(zoom|motion|movement)|\bstatic\b", lambda m: ("motion", {"level": "none"})),
    (LESS + r"\s+(zoom|motion|movement)", lambda m: ("motion", {"level": "less"})),
    (MORE + r"\s+(zoom|motion|movement)|\bcinematic\b", lambda m: ("motion", {"level": "more"})),
    (r"\b(hard cuts?|cuts only|no transitions?|simple cuts?)\b", lambda m: ("transitions", {"kind": "cut"})),
    (r"\bsmooth(er)? transitions?\b", lambda m: ("transitions", {"kind": "smooth"})),
    (r"\bslide transitions?\b", lambda m: ("transitions", {"kind": "slide"})),
    (r"\b(fade|dissolve) transitions?\b|\bonly fades\b", lambda m: ("transitions", {"kind": "fade"})),
    (r"\b(stabili[sz]e|steady|shaky)\b", lambda m: ("stabilize", {})),
    (r"\bunlock\s+(the\s+)?(\w+)", lambda m: ("lock", {"role": m.group(2), "on": False})),
    (r"(?<!un)\block\s+(the\s+)?(\w+)", lambda m: ("lock", {"role": m.group(2), "on": True})),
    (r"\bexport\s+(all|every)|all formats", lambda m: ("export", {"preset": "all"})),
    (r"\b(export|render|bana do|video banao)\b", lambda m: ("export", {"preset": "vertical_1080"})),
]


def parse(text: str) -> List[Tuple[str, Dict[str, Any]]]:
    """Every intent in the message, in order; 'and' / 'aur' / commas separate requests."""
    out: List[Tuple[str, Dict[str, Any]]] = []
    for part in re.split(r"\s*(?:,|;|\band\b|\baur\b|\bthen\b|\bphir\b)\s*", text.lower().strip()):
        if not part:
            continue
        for pat, fn in RULES:
            m = re.search(pat, part)
            if m:
                act = fn(m)
                if act not in out:
                    out.append(act)
                break
    return out


# --------------------------------------------------------------------------------------------- local model
def local_endpoint_ok(url: str) -> bool:
    try:
        return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


def summary(s: Session) -> str:
    fps = float(s.tl.fps)
    rows = []
    for i in sorted(s.items(), key=lambda x: x.start):
        if i.kind in ("clip", "image", "card", "text"):
            rows.append("%s %s role=%s %.1f-%.1fs%s%s" % (i.kind, i.label or "", i.role, i.start / fps,
                                                       (i.start + i.length) / fps, " text=%r" % i.text if i.text else "",
                                                       " locked" if i.locked else ""))
    return "\n".join(rows[:60])


def ask_model(s: Session, text: str, cfg: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """Plans tool calls with a LOCAL OpenAI-compatible model (Ollama / LM Studio / llama.cpp server)."""
    url = cfg.get("url", "")
    if not local_endpoint_ok(url):
        raise RuntimeError("the assistant model must run on this PC (127.0.0.1 / localhost)")
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from videoai.llm import ai
    from videoai.agent.jsonstream import JsonStream
    tools = "\n".join("- %s: %s" % (k, v[1]) for k, v in TOOLS.items())
    system = ("You edit a short video in a desktop editor by calling tools. Reply ONLY with JSON lines, one per tool "
              "call: {\"tool\": name, \"args\": {...}}. Tools:\n%s\nNever invent prices, numbers or claims in text." % tools)
    js = JsonStream()
    calls: List[Tuple[str, Dict[str, Any]]] = []

    def on(t):
        for o in js.feed(t):
            if o.get("tool") in TOOLS:
                calls.append((o["tool"], o.get("args") or {}))
    import threading
    ai.chat({"id": "custom", "url": url, "model": cfg.get("model", ""), "token": "local", "max_tokens": 400,
             "temperature": 0}, ai.Net({"proxy": "none", "timeout": 120}), system,
            [{"role": "user", "content": "Timeline:\n%s\n\nRequest: %s" % (summary(s), text)}], on, threading.Event())
    return calls


def handle(s: Session, text: str, model_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Runs a request. Returns {'actions': [...], 'messages': [...], 'used': 'rules'|'local model'|'none'}."""
    calls = parse(text)
    used = "rules"
    if not calls and model_cfg and model_cfg.get("url"):
        try:
            calls = ask_model(s, text, model_cfg)
            used = "local model"
        except Exception as exc:  # noqa: BLE001
            return {"actions": [], "messages": ["The local model is not reachable (%s)." % exc], "used": "none"}
    if not calls:
        return {"actions": [], "used": "none",
                "messages": ["I didn't catch that. Try: " + "; ".join(SUGGESTIONS[:5]) +
                             ". For free-form requests, connect a local model (Ollama / LM Studio) in Settings."]}
    before = len(s.ed.undo_stack)
    first = s.tl.to_json()
    msgs = []
    for name, args in calls:
        try:
            msgs.append(TOOLS[name][0](s, **args))
        except (PermissionError, ValueError, KeyError, TypeError) as exc:
            msgs.append("%s: %s" % (name, exc))
    if name != "undo" and len(s.ed.undo_stack) > before + 1:     # whole request = one undo step
        del s.ed.undo_stack[before:]
        s.ed.undo_stack.append(first)
    s.ed.dirty = True
    s.on_change()
    return {"actions": [c[0] for c in calls], "messages": msgs, "used": used}
