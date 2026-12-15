"""The editable timeline. Positions are INTEGER frames at a RATIONAL project frame rate; source positions are exact
rational seconds in the source's own timebase (variable-frame-rate safe). Preview and export compile from this one
structure. Versioned schema with migrations; undo/redo; scene locks preserved through regeneration."""
from __future__ import annotations

import copy
import json
import uuid
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import Any, Dict, List, Optional

SCHEMA = 1
TRACK_KINDS = ("video", "audio", "caption", "overlay")


def nid() -> str:
    return uuid.uuid4().hex[:8]


@dataclass
class Crop:
    mode: str = "cover"        # cover (fill, crop) | contain (fit, blurred surround) | manual
    x: float = 0.5             # centre of the crop window, 0..1 of the source (manual/cover offset)
    y: float = 0.5
    zoom: float = 1.0          # >1 crops tighter
    keys: List[Dict[str, float]] = field(default_factory=list)   # [{"f": frame, "x":, "y":, "zoom":}] smooth moves


@dataclass
class Item:
    id: str
    kind: str                  # clip | image | audio | text
    start: int                 # timeline frame
    length: int                # frames
    asset: Optional[int] = None
    hash: str = ""
    src_in: str = "0"          # exact source seconds as a fraction string, e.g. "1001/30000"
    speed: float = 1.0
    volume: float = 1.0
    fade_in: int = 0           # frames
    fade_out: int = 0
    muted: bool = False
    locked: bool = False
    rotate: int = 0            # extra rotation (0/90/180/270) on top of the file's own rotation
    crop: Crop = field(default_factory=Crop)
    label: str = ""
    role: str = ""             # scene role from the template, e.g. "balcony_reveal"
    text: str = ""
    style: Dict[str, Any] = field(default_factory=dict)
    duck: bool = False         # music: lower under speech/narration
    evidence: List[str] = field(default_factory=list)
    illustrative: bool = False  # stock/illustrative footage: visibly labelled
    color: Dict[str, float] = field(default_factory=lambda: {"saturation": 1.0, "contrast": 1.0, "brightness": 0.0})


@dataclass
class Track:
    id: str
    kind: str
    items: List[Item] = field(default_factory=list)
    muted: bool = False


@dataclass
class Timeline:
    fps_num: int = 30
    fps_den: int = 1
    width: int = 1080
    height: int = 1920
    tracks: List[Track] = field(default_factory=list)
    schema: int = SCHEMA
    style: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ basics
    @property
    def fps(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    def secs(self, frames: int) -> Fraction:
        return Fraction(frames) / self.fps

    def frames(self, seconds: float) -> int:
        return int(round(Fraction(seconds).limit_denominator(1000000) * self.fps))

    @property
    def length(self) -> int:
        return max((i.start + i.length for t in self.tracks for i in t.items), default=0)

    def track(self, kind: str, n: int = 0) -> Track:
        ts = [t for t in self.tracks if t.kind == kind]
        while len(ts) <= n:
            t = Track(nid(), kind)
            self.tracks.append(t)
            ts.append(t)
        return ts[n]

    def find(self, item_id: str):
        for t in self.tracks:
            for i in t.items:
                if i.id == item_id:
                    return t, i
        raise KeyError(item_id)

    # ------------------------------------------------------------------ serialisation
    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(s: str) -> "Timeline":
        d = migrate(json.loads(s))
        tracks = []
        for t in d.pop("tracks", []):
            items = []
            for i in t.pop("items", []):
                crop = Crop(**i.pop("crop", {}))
                items.append(Item(crop=crop, **i))
            tracks.append(Track(items=items, **t))
        return Timeline(tracks=tracks, **d)


def migrate(d: Dict[str, Any]) -> Dict[str, Any]:
    """Upgrades older saved timelines. v1 is the first; future steps go here (never edit saved history in place)."""
    v = d.get("schema", 1)
    if v > SCHEMA:
        raise ValueError("this project was saved by a newer Video Studio (schema %d)" % v)
    d["schema"] = SCHEMA
    return d


class Editor:
    """Edit operations with undo/redo. Every drag in the UI maps to one of these with numeric arguments, so each has
    a keyboard / numeric alternative."""

    def __init__(self, tl: Timeline, max_undo: int = 200):
        self.tl = tl
        self.undo_stack: List[str] = []
        self.redo_stack: List[str] = []
        self.max_undo = max_undo
        self.dirty = False

    def _snap(self):
        self.undo_stack.append(self.tl.to_json())
        del self.undo_stack[:-self.max_undo]
        self.redo_stack.clear()
        self.dirty = True

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.redo_stack.append(self.tl.to_json())
        self.tl.__dict__.update(Timeline.from_json(self.undo_stack.pop()).__dict__)
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.undo_stack.append(self.tl.to_json())
        self.tl.__dict__.update(Timeline.from_json(self.redo_stack.pop()).__dict__)
        return True

    def _unlocked(self, i: Item):
        if i.locked:
            raise PermissionError("'%s' is locked - unlock it first" % (i.label or i.id))

    # ------------------------------------------------------------------ operations
    def add(self, kind: str, item: Item, track_n: int = 0) -> Item:
        self._snap()
        self.tl.track(kind, track_n).items.append(item)
        self._sort()
        return item

    def trim(self, item_id: str, head: int = 0, tail: int = 0) -> Item:
        """head>0 removes frames at the start (source in-point moves too); tail>0 removes at the end. Negative extends."""
        _, i = self.tl.find(item_id)
        self._unlocked(i)
        if i.length - head - tail < 1:
            raise ValueError("a clip needs at least one frame")
        self._snap()
        if head:
            i.src_in = str(Fraction(i.src_in) + self.tl.secs(head) * Fraction(i.speed).limit_denominator(1000))
            i.start += head
        i.length -= head + tail
        return i

    def split(self, item_id: str, at_frame: int) -> Item:
        t, i = self.tl.find(item_id)
        self._unlocked(i)
        if not i.start < at_frame < i.start + i.length:
            raise ValueError("split point must be inside the clip")
        self._snap()
        right = copy.deepcopy(i)
        right.id = nid()
        cut = at_frame - i.start
        right.start, right.length = at_frame, i.length - cut
        right.src_in = str(Fraction(i.src_in) + self.tl.secs(cut) * Fraction(i.speed).limit_denominator(1000))
        right.fade_in, i.fade_out = 0, 0
        i.length = cut
        t.items.insert(t.items.index(i) + 1, right)
        return right

    def move(self, item_id: str, start: int) -> Item:
        _, i = self.tl.find(item_id)
        self._unlocked(i)
        self._snap()
        i.start = max(0, int(start))
        self._sort()
        return i

    def set(self, item_id: str, **props) -> Item:
        _, i = self.tl.find(item_id)
        if i.locked and set(props) - {"locked"}:
            raise PermissionError("'%s' is locked - unlock it first" % (i.label or i.id))
        self._snap()
        for k, v in props.items():
            if k == "crop":
                i.crop = v if isinstance(v, Crop) else Crop(**v)
            elif not hasattr(i, k):
                raise AttributeError(k)
            else:
                setattr(i, k, v)
        return i

    def delete(self, item_id: str, ripple: bool = False) -> None:
        t, i = self.tl.find(item_id)
        self._unlocked(i)
        self._snap()
        t.items.remove(i)
        if ripple:
            for x in t.items:
                if x.start > i.start:
                    x.start -= i.length

    def duplicate(self, item_id: str) -> Item:
        t, i = self.tl.find(item_id)
        self._snap()
        d = copy.deepcopy(i)
        d.id, d.locked = nid(), False
        d.start = max(x.start + x.length for x in t.items)
        t.items.append(d)
        return d

    def reorder(self, track_kind: str, order: List[str]) -> None:
        """Re-sequence a track's items back to back in the given order (keeps transition overlaps)."""
        t = self.tl.track(track_kind)
        by = {i.id: i for i in t.items}
        for iid in order:
            self._unlocked(by[iid])
        self._snap()
        pos = 0
        for iid in order:
            i = by[iid]
            ov = i.style.get("transition", 0)
            i.start = max(0, pos - ov)
            pos = i.start + i.length
        self._sort()

    def replace(self, item_id: str, asset_id: int, asset_hash: str, src_in: str = "0") -> Item:
        _, i = self.tl.find(item_id)
        self._unlocked(i)
        self._snap()
        i.asset, i.hash, i.src_in = asset_id, asset_hash, src_in
        return i

    def snap_to(self, frame: int, tolerance: int = 5) -> int:
        """Nearest clip edge within tolerance (snapping)."""
        edges = {0}
        for t in self.tl.tracks:
            for i in t.items:
                edges.update((i.start, i.start + i.length))
        best = min(edges, key=lambda e: abs(e - frame))
        return best if abs(best - frame) <= tolerance else frame

    def _sort(self):
        for t in self.tl.tracks:
            t.items.sort(key=lambda i: (i.start, i.id))


def regenerate(old: Timeline, new: Timeline) -> Timeline:
    """Applies a regenerated draft while keeping what the owner did by hand: locked items stay exactly as they are
    (same id, position, crop, text), and the new draft fills the rest of the track without overlapping them."""
    out = copy.deepcopy(new)
    for ot in old.tracks:
        locked = [i for i in ot.items if i.locked]
        if not locked:
            continue
        nt = out.track(ot.kind)
        nt.items = [i for i in nt.items if not any(i.start < l.start + l.length and l.start < i.start + i.length
                                                   for l in locked)] + copy.deepcopy(locked)
        nt.items.sort(key=lambda i: i.start)
    return out
