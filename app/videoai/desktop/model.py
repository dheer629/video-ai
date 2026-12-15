"""What the agent sees: a compact text view of the target window's controls, each with a short numeric id the model
can act on. Shared by the real Windows backend and the simulated desktop used in tests."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# control types worth showing even without a name (they do something)
ACTIONABLE = {"Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem", "RadioButton", "Slider",
              "Spinner", "TabItem", "TreeItem", "SplitButton", "DataItem", "Document", "HeaderItem"}
# containers that add nothing when they have no name: their children are shown one level up
TRANSPARENT = {"Pane", "Group", "Custom", "Window", "Image"}
HIDDEN = {"Separator", "Thumb", "ScrollBar", "ToolTip"}


@dataclass
class Elem:
    id: int
    role: str
    name: str = ""
    aid: str = ""
    cls: str = ""
    value: Optional[str] = None
    rect: Tuple[int, int, int, int] = (0, 0, 0, 0)       # left, top, right, bottom (physical screen pixels)
    enabled: bool = True
    focused: bool = False
    offscreen: bool = False
    patterns: set = field(default_factory=set)            # invoke value toggle expand select scroll
    toggled: Optional[bool] = None
    expanded: Optional[bool] = None
    selected: Optional[bool] = None
    readonly: bool = False
    children: List["Elem"] = field(default_factory=list)
    ref: Any = None                                       # backend object (UIA element)
    depth: int = 0

    @property
    def center(self) -> Tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    def has_area(self) -> bool:
        l, t, r, b = self.rect
        return r - l > 1 and b - t > 1

    def descriptor(self) -> Dict[str, str]:
        """Stable identity across snapshots (ids are per snapshot): used to replay cached skills."""
        return {"role": self.role, "name": self.name, "aid": self.aid}


def _flags(e: Elem) -> str:
    f = []
    if not e.enabled:
        f.append("disabled")
    if e.focused:
        f.append("focused")
    if e.toggled is not None:
        f.append("on" if e.toggled else "off")
    if e.expanded is not None:
        f.append("expanded" if e.expanded else "collapsed")
    if e.selected:
        f.append("selected")
    if e.readonly and "value" in e.patterns:
        f.append("readonly")
    return " {%s}" % ",".join(f) if f else ""


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


@dataclass
class Snapshot:
    gen: int
    hwnd: int
    title: str
    process: str
    windows: List[Dict[str, Any]]
    root: Optional[Elem]
    by_id: Dict[int, Elem]
    text: str
    ms: float = 0.0
    truncated: bool = False


def render(gen: int, hwnd: int, title: str, process: str, windows: List[Dict[str, Any]], root: Optional[Elem],
           max_nodes: int = 400, max_chars: int = 24000) -> Snapshot:
    """Prunes and numbers the tree. Ids follow reading order, so they are short and the model can scan them."""
    by_id: Dict[int, Elem] = {}
    lines: List[str] = []
    n = [0]
    truncated = [False]

    def keep(e: Elem) -> bool:
        if e.role in HIDDEN or e.offscreen:
            return False
        if e.role in TRANSPARENT and not e.name and not (e.patterns - {"scroll"}):
            return False
        return bool(e.name or e.value or e.role in ACTIONABLE or e.patterns - {"scroll"})

    def walk(e: Elem, depth: int) -> None:
        if n[0] >= max_nodes:
            truncated[0] = True
            return
        if e.offscreen and e.role not in ("Window",):
            return
        shown = keep(e) or e is root
        d = depth
        if shown:
            n[0] += 1
            e.id, e.depth = n[0], depth
            by_id[e.id] = e
            val = "" if e.value in (None, "") or e.value == e.name else " =%s" % _clip(repr(e.value)[1:-1], 160)
            nm = ' "%s"' % _clip(e.name, 100) if e.name else ""
            lines.append("%s[%d] %s%s%s%s" % (" " * depth, e.id, e.role, nm, val, _flags(e)))
            d = depth + 1
        for c in e.children:
            walk(c, d)

    if root is not None:
        walk(root, 0)
    wl = []
    for i, w in enumerate(windows[:12], 1):
        mark = "*" if w.get("hwnd") == hwnd else ""
        wl.append('%d) "%s" %s%s%s' % (i, _clip(w.get("title", ""), 70), w.get("process", ""), mark,
                                       " (minimized)" if w.get("minimized") else ""))
    head = ['Foreground: "%s" [%s]' % (_clip(title, 100), process),
            "Open windows (* = foreground): " + "; ".join(wl)]
    body = "\n".join(lines)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0]
        truncated[0] = True
    if truncated[0]:
        body += "\n… (more controls not shown - scroll, or use find to search by name)"
    text = "\n".join(head) + "\nControls ([id] role \"name\" =value {state}):\n" + (body or "(none exposed)")
    return Snapshot(gen, hwnd, title, process, windows, root, by_id, text, 0.0, truncated[0])


def find(snap: Snapshot, query: str, role: str = "") -> List[Elem]:
    """All elements of the FULL tree (also those pruned from the text) whose name/id/value contains query."""
    q = query.lower()
    out: List[Elem] = []

    def walk(e: Elem):
        if (q in (e.name or "").lower() or q == (e.aid or "").lower() or q in str(e.value or "").lower()) \
                and (not role or e.role.lower() == role.lower()) and not e.offscreen:
            out.append(e)
        for c in e.children:
            walk(c)
    if snap.root:
        walk(snap.root)
    return out


def match(snap: Snapshot, desc: Dict[str, str]) -> Optional[Elem]:
    """Element in a fresh snapshot that matches a stored descriptor (role + name, or automation id)."""
    best = None

    def walk(e: Elem):
        nonlocal best
        if best is None and e.role == desc.get("role") and (
                (desc.get("aid") and e.aid == desc["aid"]) or (desc.get("name") and e.name == desc["name"])):
            best = e
        for c in e.children:
            walk(c)
    if snap.root:
        walk(snap.root)
    return best
