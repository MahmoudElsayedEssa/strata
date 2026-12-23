"""Elements of a `uiautomator dump` and the taps that are safe to aim at them (pure, no device).

A tap must not spend money or change the account. So an element that shows a skip word gets none, and neither does what
stands around it when the screen asks to confirm: see `_shield`. Leaving out too much is the safe side.
"""

import functools
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from typing import Iterable, List, NamedTuple, Optional, Tuple

SKIP_TEXTS = (
    "pay", "confirm", "buy", "subscribe", "purchase", "checkout", "order", "upgrade", "proceed",
    "recharge", "top up", "topup", "renew", "activate", "send", "submit",
    "ادفع", "دفع", "تأكيد", "أكد", "اشتر", "شراء", "اشترك", "اشتراك",
    "سداد", "سدد", "شحن", "اشحن", "تجديد", "جدد", "تفعيل", "فعّل", "إرسال", "ارسل",
    "charge", "withdraw", "deposit", "donate", "إيداع", "تبرع",
    "log out", "logout", "sign out", "delete", "remove", "transfer", "redeem", "unlink",  # change the account (T-006 D10)
    "خروج", "حذف", "امسح", "إزالة", "تحويل", "حوّل", "استبدال", "استبدل", "الربط",
    "طلب", "ترقية", "تعبئة", "تقديم",  # order, upgrade, top up, submit
)  # words that move money: matching too much is the safe side (a tap left out costs nothing)
# A plain yes: harmless on most screens, the confirm button of one that also shows a skip word. Whole words only, and only
# those that can agree to a payment: a Save or an Apply is a form to test, also beside a Recharge tab.
YES_TEXTS = ("ok", "okay", "yes", "continue", "agree", "accept", "next", "go", "get it", "complete", "finish", "done",
             "نعم", "موافق", "موافقة", "أوافق", "أوك", "قبول", "حسنا", "متابعة", "المتابعة", "تابع", "استمرار", "استمر", "التالي",
             "أكمل", "إكمال", "إتمام", "إنهاء", "تم")
# The other button of a confirmation, or the handle of a sheet: the whole label. "Back" is not one: most toolbars have it.
NO_TEXTS = ("cancel", "no", "no thanks", "not now", "later", "maybe later", "not interested", "skip", "close", "x", "×", "✕",
            "dismiss", "drag handle", "إلغاء", "إلغاء الأمر", "لا", "لا شكرا", "ليس الآن", "لاحقا", "تخطي", "إغلاق", "مقبض السحب")
MAX_BUTTONS = 5  # of a confirmation; a page with a Close somewhere has more
_CURRENCY = r"(?:egp|l\.?e\.?|aed|sar|qar|kwd|bhd|omr|jod|usd|eur|gbp|جنيه\w*|ج\s?\.\s?م\.?|درهم|دراهم|ريال\w*|دينار|دولار|يورو|[$€£])"
_AMOUNT = r"\d[\d.,٫٬]*"
# "25 EGP", "$ 9.99", "٥٠ جنيه", or the currency alone, whose amount is a text of its own
_PRICE = re.compile(r"(?<!\w)%s\s?%s|%s\s?%s(?!\w)|^%s$" % (_CURRENCY, _AMOUNT, _AMOUNT, _CURRENCY, _CURRENCY))
PANEL_IDS = ("parentPanel", "design_bottom_sheet")  # Android's dialog and Material's sheet inside the app's own window
# A sheet in a window of its own, which is as large as the screen: what Material (the id) and Compose (the label) put behind it
SHEET_WINDOW_ID, SHEET_WINDOW_TEXTS = "touch_outside", ("close sheet", "إغلاق الورقة")

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_TASHKEEL = re.compile("[\u064b-\u065f\u0670\u0640]")
_INVISIBLE = re.compile("[\u200b-\u200f\u061c\u2066-\u2069]")
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "\u0671": "ا", "\u06cc": "ي", "\u06a9": "ك", "ة": "ه"})


@functools.lru_cache(maxsize=4096)
def fold(text: Optional[str]) -> str:
    """One spelling: NFKC, case-insensitive, single spaces; no invisible marks, tashkeel or tatweel; one form each of
    alef, yeh, kaf (a Persian keyboard writes other letters) and teh marbuta."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text or ""))
    return " ".join(_TASHKEEL.sub("", text.translate(_LETTERS)).casefold().replace("-", " ").replace("_", " ").split())


_SKIP = tuple(fold(word) for word in SKIP_TEXTS)
_YES = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(fold(word)) for word in YES_TEXTS))
_NO = frozenset(fold(word) for word in NO_TEXTS)
_SHEET_WINDOW = frozenset(fold(word) for word in SHEET_WINDOW_TEXTS)
_SIGNS = re.compile(r"[^\w ×✕]+")  # "No, thanks!" is "no thanks"
_PANELS = frozenset(fold(name) for name in PANEL_IDS)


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
    web: bool = False    # a web view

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
                       node.get("resource-id", ""), node.get("clickable") == "true", parent, web=node.get("class", "").endswith("WebView"))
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


def words(items: List[Element], item: Element) -> str:
    """What a person reads on it: its text or description, else those of the elements in it (a row is often a box around them)."""
    own = item.text.strip() or item.desc.strip()
    return own or " ".join(filter(None, (part.text.strip() or part.desc.strip() for part in sorted(_subtree(items, item), key=lambda one: one.index))))


def _inside(item: Element, x: int, y: int) -> bool:
    left, top, right, bottom = item.bounds
    return right > left and bottom > top and left <= x <= right and top <= y <= bottom


class _Shield(NamedTuple):
    """What must not be tapped on one screen."""
    marked: frozenset   # the elements that show a skip word or a blocked id, and a plain yes beside one
    covers: frozenset   # those, every clickable ancestor of one (a Buy bar takes the tap anywhere in it), and confirmations
    everything: bool    # the whole dump is a confirmation
    priced: frozenset = frozenset()  # the buttons that may cost what a price on the screen says
    safe: frozenset = frozenset()    # the buttons the profile calls safe: a price does not keep a tap away from them


_NOTHING = _Shield(frozenset(), frozenset(), False)


def _priced(items, shown, buttons, leaves, area, safe_texts):
    """`(the clickable elements a price withholds, the ones the profile calls safe)`.

    A button that buys can say anything ("Get it now"), but it stands with its price: so every button of the biggest group
    around a price that has few buttons is withheld. Where the page is flat, a price stands in no such group: then the next
    button and the last wide one of the page are. And on any screen with a price a plain yes (Continue) is."""
    prices = [item for item, texts in zip(items, shown) if any(_PRICE.search(text) for text in texts)]
    if not prices:
        return frozenset(), frozenset()
    labels = {index: [text for part in _subtree(items, items[index]) for text in shown[part.index]] for index in leaves}
    found = {index for index in leaves if any(_YES.search(text) for text in labels[index])}
    for price in prices:
        group = price
        while group.parent is not None and buttons[group.parent] <= MAX_BUTTONS:
            group = items[group.parent]
        if buttons[group.index]:
            found.update(part.index for part in _subtree(items, group) if part.clickable)
        else:
            wide = [i for i in leaves if 2 * (items[i].bounds[2] - items[i].bounds[0]) >= area.right - area.left]
            found.update([i for i in leaves if i > price.index][:1] + wide[-1:])
    names = {fold(text) for text in safe_texts}
    return frozenset(found), frozenset(index for index in leaves if any(text in names for text in labels[index]))


def _shield(items: List[Element], area, blocked_texts: Iterable[str], blocked_ids: Iterable[str],
            safe_texts: Iterable[str] = (), web_views: bool = False) -> _Shield:
    """The elements to keep taps away from.

    A confirmation is recognised by what it is made of, whatever its yes button says ("Place it"): a skip word in
    - a panel of Android's dialog or Material's sheet: no tap inside it;
    - a sheet in its own window: no tap at all on this dump;
    - a window that does not fill the screen, when it has few buttons (an app shown with bars beside it has more): none at all;
    - the biggest group around a no button (Cancel, Not now) that has few buttons: none inside it. A page is not one, so a
      Close and a skip word somewhere on it do not close the whole page.
    And on any screen that shows a skip word a plain yes (OK, Continue) is withheld like one.

    What stands with a price is withheld too (`_priced`), and all of a web view unless `web_views`: nobody sees which server
    it calls, and its buttons may say nothing.
    """
    words = _SKIP + tuple(fold(text) for text in blocked_texts if text)
    ids = {_short_id(text) for text in blocked_ids if text}
    shown = [[fold(text) for text in (item.text, item.desc) if text] for item in items]  # most elements show nothing
    marked = {item.index for item, texts in zip(items, shown)
              if any(word in text for word in words for text in texts) or (item.resource_id and _short_id(item.resource_id) in ids)}
    holds, buttons, leaves = set(marked), [0] * len(items), []  # whose subtree has a marked element, and how many buttons (clickable, nothing clickable inside)
    for item in reversed(items):  # a child comes after its parent in the dump
        if item.clickable and not buttons[item.index]:
            buttons[item.index] = 1
            leaves.append(item.index)
        if item.parent is not None:
            buttons[item.parent] += buttons[item.index]
            if item.index in holds:
                holds.add(item.parent)

    priced, safe = _priced(items, shown, buttons, leaves[::-1], area, safe_texts)
    covers, everything = {item.index for item in items if item.web and not web_views}, False
    if not marked:
        return _Shield(frozenset(), frozenset(covers), False, priced, safe) if covers or priced else _NOTHING
    for item, texts in zip(items, shown):
        name = _short_id(item.resource_id) if item.resource_id else ""
        if name in _PANELS and item.index in holds:
            covers.add(item.index)
        elif name == fold(SHEET_WINDOW_ID) or any(text in _SHEET_WINDOW for text in texts):
            everything = True
        elif item.parent is None and item.index in holds and buttons[item.index] <= MAX_BUTTONS and not _fills(item, area):
            everything = True
        elif any(_SIGNS.sub("", text).strip() in _NO for text in texts):
            group = item
            while group.parent is not None and buttons[group.parent] <= MAX_BUTTONS:
                group = items[group.parent]
            if group.index in holds:
                covers.add(group.index)
                everything = everything or group.parent is None
    marked.update(item.index for item, texts in zip(items, shown) if any(_YES.search(text) for text in texts))
    for index in marked:
        covers.add(index)
        parent = items[index].parent
        while parent is not None:
            if items[parent].clickable:
                covers.add(parent)
            parent = items[parent].parent
    return _Shield(frozenset(marked), frozenset(covers), everything, priced, safe)


def _costs(items: List[Element], x: int, y: int, shield: _Shield) -> bool:
    """True when a tap at (x, y) lands on a button that stands with a price and is not called safe."""
    return any(_inside(items[index], x, y) for index in shield.priced) and not any(_inside(items[index], x, y) for index in shield.safe)


def _fills(item: Element, area) -> bool:
    left, top, right, bottom = item.bounds
    return left <= area.left and top <= area.top and right >= area.right and bottom >= area.bottom


def _withheld(items: List[Element], item: Element, x: int, y: int, shield: _Shield) -> bool:
    """True when a tap at (x, y) on the clickable `item` must not be sent: see `targets` for the three rules."""
    if shield.everything or any(other.index in shield.marked for other in _family(items, item)):
        return True
    if any(_inside(items[index], x, y) for index in shield.covers) or _costs(items, x, y, shield):
        return True
    unlabelled = not any(part.text.strip() or part.desc.strip() for part in _subtree(items, item))
    if unlabelled and item.parent is not None:
        siblings = [items[i] for i in items[item.parent].children if i != item.index and not items[i].clickable]
        if any(part.index in shield.marked for sibling in siblings for part in _subtree(items, sibling)):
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


def _inner_points(items: List[Element], item: Element, area, shield: _Shield) -> List[Element]:
    """Labelled, not clickable descendants of the big clickable `item` that may be tapped (D11), as copies marked `inner`."""
    found = []
    for index in sorted(other.index for other in _subtree(items, item) if other.index != item.index):
        child = items[index]
        if child.clickable or not _sized(child) or not (child.text.strip() or child.desc.strip()):
            continue
        x, y = child.centre
        if not _in_area(child, area) or not _inside(item, x, y):
            continue
        if _withheld(items, child, x, y, shield):
            continue
        if any(other.clickable and _inside(other, x, y) and _withheld(items, other, x, y, shield)
               for other in items):  # the point also sits on another clickable that is withheld
            continue
        found.append(replace(child, inner=True))
        if len(found) >= MAX_INNER:
            break
    return found


def targets(items: List[Element], area, blocked_texts: Iterable[str] = (),
            blocked_ids: Iterable[str] = (), safe_texts: Iterable[str] = (), web_views: bool = False) -> List[Element]:
    """Clickable elements with the centre inside the area, left out when
    - the element, any child or any parent shows a skip text or a blocked id,
    - its centre lies inside any element (clickable or not) that shows one (a Buy bar over a row) or inside a confirmation,
    - it stands with a price, or lies in a web view (see `_shield`; `safe_texts` and `web_views` are what the profile allows),
    - no node in its own subtree shows text and a non-clickable sibling (or the sibling's children) does (an icon by a Pay label).
    A big clickable container that is offered also offers the centres of its labelled descendants (`inner` True).
    Matching too much is the safe side. Sorted top to bottom, then left to right, then document order."""
    shield = _shield(items, area, blocked_texts, blocked_ids, safe_texts, web_views)
    found = []
    for item in items:
        if not item.clickable:
            continue
        x, y = item.centre
        if not _in_area(item, area) or not _sized(item):
            continue
        if _withheld(items, item, x, y, shield):
            continue
        found.append(item)
        if _is_big(item, area):
            found.extend(_inner_points(items, item, area, shield))
    return sorted(found, key=lambda item: (item.bounds[1], item.bounds[0], item.index))


def lands_on_skip(items: List[Element], x: int, y: int, area, blocked_texts: Iterable[str] = (),
                  blocked_ids: Iterable[str] = (), safe_texts: Iterable[str] = (), web_views: bool = False) -> bool:
    """True when a tap at (x, y) lands on something `targets` would not offer: a point inside an element that shows a
    skip text or blocked id (or a clickable ancestor of one) or inside a confirmation, or inside a clickable element whose
    family does. Only the family of an element holding the point is looked at, so a big container does not withhold every
    tap."""
    shield = _shield(items, area, blocked_texts, blocked_ids, safe_texts, web_views)
    if shield is _NOTHING:
        return False
    if shield.everything or any(_inside(items[index], x, y) for index in shield.covers) or _costs(items, x, y, shield):
        return True
    return any(item.clickable and _inside(item, x, y) and _withheld(items, item, x, y, shield) for item in items)


def shows_skip_word(items: List[Element], area, blocked_texts: Iterable[str] = (), blocked_ids: Iterable[str] = (), safe_texts: Iterable[str] = (), web_views: bool = False) -> bool:
    """True when anything on the screen shows a skip text or a blocked id, a plain label too."""
    return bool(_shield(items, area, blocked_texts, blocked_ids, safe_texts, web_views).marked)


def withheld_count(items: List[Element], area, blocked_texts: Iterable[str] = (),
                   blocked_ids: Iterable[str] = (), safe_texts: Iterable[str] = (), web_views: bool = False) -> int:
    """Clickable elements with a size and a centre in the area that `targets` leaves out."""
    shield = _shield(items, area, blocked_texts, blocked_ids, safe_texts, web_views)
    return sum(1 for item in items if item.clickable and _sized(item) and _in_area(item, area)
               and _withheld(items, item, item.centre[0], item.centre[1], shield))


def outside_count(items: List[Element], area) -> int:
    """Clickable elements with a size whose centre is outside the area: what a dump holds that no tap can reach."""
    return sum(1 for item in items if item.clickable and _sized(item) and not _in_area(item, area))
