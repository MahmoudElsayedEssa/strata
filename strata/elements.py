"""Elements of a `uiautomator dump` and the taps that are safe to aim at them (pure, no device)."""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Tuple

SKIP_TEXTS = (
    "pay", "confirm", "buy", "subscribe", "purchase", "checkout",
    "ادفع", "دفع", "تأكيد", "أكد", "اشتر", "شراء", "اشترك", "اشتراك",
)

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_TASHKEEL = re.compile("[\u064b-\u065f\u0670\u0640]")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا"})


def fold(text: Optional[str]) -> str:
    """Case-insensitive; Arabic alef forms folded to ا, tashkeel and tatweel dropped."""
    return _TASHKEEL.sub("", (text or "").translate(_ALEF)).casefold()


_SKIP = tuple(fold(word) for word in SKIP_TEXTS)


@dataclass
class Element:
    index: int
    bounds: Tuple[int, int, int, int]
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    clickable: bool = False
    parent: Optional[int] = None
    children: List[int] = field(default_factory=list)

    @property
    def centre(self) -> Tuple[int, int]:
        left, top, right, bottom = self.bounds
        return (left + right) // 2, (top + bottom) // 2


def parse(xml: Optional[str]) -> List[Element]:
    """Every node of the dump in document order; a broken or empty dump gives []."""
    if not xml or not xml.strip():
        return []
    try:
        root = ET.fromstring(xml.strip().encode("utf-8"))
    except (ET.ParseError, ValueError, UnicodeError):
        return []
    found: List[Element] = []

    def walk(node, parent):
        match = _BOUNDS.fullmatch(node.get("bounds", "").strip())
        bounds = tuple(int(part) for part in match.groups()) if match else (0, 0, 0, 0)
        item = Element(len(found), bounds, node.get("text", ""), node.get("content-desc", ""),
                       node.get("resource-id", ""), node.get("clickable") == "true", parent)
        found.append(item)
        if parent is not None:
            found[parent].children.append(item.index)
        for child in node:
            if child.tag == "node":
                walk(child, item.index)

    for top in ([root] if root.tag == "node" else [child for child in root if child.tag == "node"]):
        walk(top, None)
    return found


def _short_id(resource_id: str) -> str:
    return fold(resource_id.split("/", 1)[-1])


def _family(items: List[Element], item: Element) -> List[Element]:
    out = [item]
    stack = list(item.children)
    while stack:
        child = items[stack.pop()]
        out.append(child)
        stack.extend(child.children)
    parent = item.parent
    while parent is not None:
        out.append(items[parent])
        parent = items[parent].parent
    return out


def targets(items: List[Element], area, blocked_texts: Iterable[str] = (),
            blocked_ids: Iterable[str] = ()) -> List[Element]:
    """Clickable elements with the centre inside the area, left out when the element, any child
    or any parent shows a skip text or a blocked id (matching too much is the safe side).
    Sorted top to bottom, then left to right, then document order."""
    words = _SKIP + tuple(fold(text) for text in blocked_texts if text)
    ids = {_short_id(text) for text in blocked_ids if text}
    found = []
    for item in items:
        if not item.clickable:
            continue
        x, y = item.centre
        if not (area.left <= x <= area.right and area.top <= y <= area.bottom):
            continue
        if item.bounds[2] <= item.bounds[0] or item.bounds[3] <= item.bounds[1]:
            continue
        unsafe = False
        for other in _family(items, item):
            shown = fold(other.text) + "\n" + fold(other.desc)
            if any(word in shown for word in words) or (other.resource_id and _short_id(other.resource_id) in ids):
                unsafe = True
                break
        if not unsafe:
            found.append(item)
    return sorted(found, key=lambda item: (item.bounds[1], item.bounds[0], item.index))
