"""Elements of a `uiautomator dump` and the taps that are safe to aim at them (pure, no device)."""

import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from typing import Iterable, List, Optional, Tuple

SKIP_TEXTS = (
    "pay", "confirm", "buy", "subscribe", "purchase", "checkout",
    "recharge", "top up", "topup", "renew", "activate",
    "ادفع", "دفع", "تأكيد", "أكد", "اشتر", "شراء", "اشترك", "اشتراك",
    "سداد", "شحن", "اشحن", "تجديد", "تفعيل",
    "log out", "logout", "sign out", "delete", "remove", "transfer", "redeem", "unlink",  # change the account (T-006 D10)
    "خروج", "حذف", "إزالة", "تحويل", "استبدال",
)  # words that move money: matching too much is the safe side (a tap left out costs nothing)

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_TASHKEEL = re.compile("[\u064b-\u065f\u0670\u0640]")
_INVISIBLE = re.compile("[\u200b-\u200f\u061c\u2066-\u2069]")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "\u0671": "ا"})


def fold(text: Optional[str]) -> str:
    """NFKC, case-insensitive; invisible marks, tashkeel and tatweel dropped; alef forms folded to ا."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text or ""))
    return _TASHKEEL.sub("", text.translate(_ALEF)).casefold().replace("-", " ").replace("_", " ")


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
    inner: bool = False  # an inner point of a big clickable container (a copy of a labelled descendant, see `targets`)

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
    except (ET.ParseError, ValueError, UnicodeError, RecursionError):
        return []
    found: List[Element] = []
    stack = [(node, None) for node in reversed(list(root) if root.tag != "node" else [root]) if node.tag == "node"]
    while stack:
        node, parent = stack.pop()
        match = _BOUNDS.fullmatch(node.get("bounds", "").strip())
        bounds = tuple(int(part) for part in match.groups()) if match else (0, 0, 0, 0)
        item = Element(len(found), bounds, node.get("text", ""), node.get("content-desc", ""),
                       node.get("resource-id", ""), node.get("clickable") == "true", parent)
        found.append(item)
        if parent is not None:
            found[parent].children.append(item.index)
        stack.extend((child, item.index) for child in reversed(list(node)) if child.tag == "node")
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


def _subtree(items: List[Element], item: Element) -> List[Element]:
    out, stack = [], [item]
    while stack:
        current = stack.pop()
        out.append(current)
        stack.extend(items[child] for child in current.children)
    return out


def _inside(item: Element, x: int, y: int) -> bool:
    left, top, right, bottom = item.bounds
    return right > left and bottom > top and left <= x <= right and top <= y <= bottom


def _marks(items: List[Element], blocked_texts: Iterable[str], blocked_ids: Iterable[str]):
    """`(marked, covers)`: the nodes that show a skip text or a blocked id, and those plus every clickable ancestor of one
    (a Buy bar takes the tap anywhere in it)."""
    words = _SKIP + tuple(fold(text) for text in blocked_texts if text)
    ids = {_short_id(text) for text in blocked_ids if text}

    def shows(other: Element) -> bool:
        shown = fold(other.text) + "\n" + fold(other.desc)
        return any(word in shown for word in words) or bool(
            other.resource_id and _short_id(other.resource_id) in ids)

    marked = {other.index for other in items if shows(other)}
    covers = set(marked)
    for index in marked:
        parent = items[index].parent
        while parent is not None:
            if items[parent].clickable:
                covers.add(parent)
            parent = items[parent].parent
    return marked, covers


def _withheld(items: List[Element], item: Element, x: int, y: int, marked, covers) -> bool:
    """True when a tap at (x, y) on the clickable `item` must not be sent: see `targets` for the three rules."""
    if any(other.index in marked for other in _family(items, item)):
        return True
    if any(_inside(items[index], x, y) for index in covers):
        return True
    unlabelled = not any(part.text.strip() or part.desc.strip() for part in _subtree(items, item))
    if unlabelled and item.parent is not None:
        siblings = [items[i] for i in items[item.parent].children if i != item.index and not items[i].clickable]
        if any(part.index in marked for sibling in siblings for part in _subtree(items, sibling)):
            return True
    return False


MAX_INNER = 12  # inner points offered per big container


def _is_big(item: Element, area) -> bool:
    """A container worth more than its centre: at least 25% of the area, or at least a third of its height."""
    width, height = item.bounds[2] - item.bounds[0], item.bounds[3] - item.bounds[1]
    area_width, area_height = area.right - area.left, area.bottom - area.top
    return 4 * width * height >= area_width * area_height or 3 * height >= area_height


def _in_area(item: Element, area) -> bool:
    x, y = item.centre
    return area.left <= x <= area.right and area.top <= y <= area.bottom


def _sized(item: Element) -> bool:
    return item.bounds[2] > item.bounds[0] and item.bounds[3] > item.bounds[1]


def _inner_points(items: List[Element], item: Element, area, marked, covers) -> List[Element]:
    """Labelled, not clickable descendants of the big clickable `item` that may be tapped (D11), as copies marked `inner`."""
    found = []
    for index in sorted(other.index for other in _subtree(items, item) if other.index != item.index):
        child = items[index]
        if child.clickable or not _sized(child) or not (child.text.strip() or child.desc.strip()):
            continue
        x, y = child.centre
        if not _in_area(child, area) or not _inside(item, x, y):
            continue
        if _withheld(items, child, x, y, marked, covers):
            continue
        if any(other.clickable and _inside(other, x, y) and _withheld(items, other, x, y, marked, covers)
               for other in items):  # the point also sits on another clickable that is withheld
            continue
        found.append(replace(child, inner=True))
        if len(found) >= MAX_INNER:
            break
    return found


def targets(items: List[Element], area, blocked_texts: Iterable[str] = (),
            blocked_ids: Iterable[str] = ()) -> List[Element]:
    """Clickable elements with the centre inside the area, left out when
    - the element, any child or any parent shows a skip text or a blocked id,
    - its centre lies inside any element (clickable or not) that shows one (a Buy bar over a row),
    - no node in its own subtree shows text and a non-clickable sibling (or the sibling's children) does (an icon by a Pay label).
    A big clickable container that is offered also offers the centres of its labelled descendants (`inner` True).
    Matching too much is the safe side. Sorted top to bottom, then left to right, then document order."""
    marked, covers = _marks(items, blocked_texts, blocked_ids)
    found = []
    for item in items:
        if not item.clickable:
            continue
        x, y = item.centre
        if not _in_area(item, area) or not _sized(item):
            continue
        if _withheld(items, item, x, y, marked, covers):
            continue
        found.append(item)
        if _is_big(item, area):
            found.extend(_inner_points(items, item, area, marked, covers))
    return sorted(found, key=lambda item: (item.bounds[1], item.bounds[0], item.index))


def lands_on_skip(items: List[Element], x: int, y: int, blocked_texts: Iterable[str] = (),
                  blocked_ids: Iterable[str] = ()) -> bool:
    """True when a tap at (x, y) lands on something `targets` would not offer: a point inside an element that shows a
    skip text or blocked id (or a clickable ancestor of one), or inside a clickable element whose family does.
    Only the family of an element holding the point is looked at, so a big container does not withhold every tap."""
    marked, covers = _marks(items, blocked_texts, blocked_ids)
    if not marked:
        return False
    if any(_inside(items[index], x, y) for index in covers):
        return True
    return any(item.clickable and _inside(item, x, y) and _withheld(items, item, x, y, marked, covers) for item in items)


def clickable_in_area(items: List[Element], area) -> int:
    """How many clickable elements have a centre inside the area and a size: what `targets` starts from."""
    count = 0
    for item in items:
        x, y = item.centre
        if item.clickable and area.left <= x <= area.right and area.top <= y <= area.bottom \
                and item.bounds[2] > item.bounds[0] and item.bounds[3] > item.bounds[1]:
            count += 1
    return count


def withheld_count(items: List[Element], area, blocked_texts: Iterable[str] = (),
                   blocked_ids: Iterable[str] = ()) -> int:
    """Clickable elements with a size and a centre in the area that `targets` leaves out (skip text, blocked id, cover)."""
    marked, covers = _marks(items, blocked_texts, blocked_ids)
    return sum(1 for item in items if item.clickable and _sized(item) and _in_area(item, area)
               and _withheld(items, item, item.centre[0], item.centre[1], marked, covers))


def outside_count(items: List[Element], area) -> int:
    """Clickable elements with a size whose centre is outside the area: what a dump holds that no tap can reach."""
    return sum(1 for item in items if item.clickable and _sized(item) and not _in_area(item, area))


def inner_count(items: List[Element], area, blocked_texts: Iterable[str] = (),
                blocked_ids: Iterable[str] = ()) -> int:
    """How many of the `targets` are inner points of a big container."""
    return sum(1 for item in targets(items, area, blocked_texts, blocked_ids) if item.inner)
