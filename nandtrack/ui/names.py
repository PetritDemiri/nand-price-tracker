"""Product names, cut to the room there is so that no two come to look the same.

The shops' names run to 130 letters, and two products often differ in one word near
the end, or in the middle: a capacity, a speed, the last letters of a part number.
Cut at the end, or always in the middle, they would read as one product. So a name
that doesn't fit keeps what tells it from the others beside it, then as much of its
start - the maker, the model, mostly the capacity - as there is room for. Only the name is ever cut: what stands around
it - the shop, a price - is not.

shorten() is for the few names side by side in a chart, each compared with the rest.
brief() is for a table's: a row's name goes by itself alone, so it reads the same
however the rows are sorted, and costs the same however many there are. Without its
`ends` it says only what is missing in the middle.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Callable, FrozenSet, List, NamedTuple, Optional, Sequence, Set, Tuple

GAP = "\u2026"

# What is kept or left out whole: "32 GB", "2 x 16GB", "PCIe 5.0", "RTX 5070 Ti", "RTX PRO 4000",
# "WX 3200", "e zezë".
_PIECE = re.compile(r"""(?:
      \d+\s?[x\u00d7]\s?\d+\s?(?:GB|TB)\b
    | \d[\d.,]*\s?(?:GB/s|GB|TB|MHz|MT/s|MB/s|Gbps|mm)(?!\w)
    | (?:(?:RTX|GTX|GT|RX|Arc)\s?)?\d{3,4}\s?(?:Ti\s?SUPER|Ti|SUPER|XTX|XT|GRE)\b
    | (?:RTX|Arc)\sPro\s\w+ | WX\s\d{4}\b | GeForce\s\d{3}\b
    | (?:RTX|GTX|GT|RX|Arc)\s\w+
    | (?:PCIe|PCI-E|PCI\sExpress|HDMI|DisplayPort|DP|Gen)\s?\d[\w.]*
    | M\.2\s\d{4}\b
    | (?:e|i|me)\s\w+
    )[)\],;:]* | \S+""", re.X | re.I)
_LONG_WORD = 12                             # a part number is cut at its dashes
_MEASURE = re.compile(r"\d(?:gb|tb|mhz|mb/s|gb/s)$")
_CHIP = re.compile(r"(?:rtx|gtx|gt|rx|arc)[a-z]?\d{3,4}|\d{3,4}(?:ti|super|xtx|xt|gre)$"
                   # Workstation cards: RTX PRO 4000, Arc Pro B50, Radeon PRO W7500 and AI PRO
                   # R9700, Quadro T400, A2, L40S. Without theirs two of them read as one.
                   r"|(?:rtx|arc)pro[a-z]?\d{2,4}|(?:wx?\d|r9)\d{3}s?$|[atp]\d{3,4}e?$"
                   r"|(?:[al]\d{1,2}s?|b\d{2})$|geforce\d{3}$")
_CAPACITY = re.compile(r"\d(?:gb|tb)$")
_SPEED = re.compile(r"\d(?:mhz|mb/s|gb/s)$")
_CORE = 4                                   # the maker, the model, the capacity, the speed
_EDGE = " ,;:/-\u2013\u00b7&+"

# They say what kind of thing it is, which its category does already: the first to
# go, and "Kartë" beside "Kartelë" is not a difference anybody would look for.
_KIND = frozenset("""kartë kartelë kartel karte karta grafike graphics card memorie memorje
    memory memories memorjes ram modul module moduli të tëmemories operative për per laptop
    laptopi laptopë notebook pc kompjuter desktop disk disku dysk disqe hard ssd hdd intern
    interne ibrendshëm ibrendshem ebrendshme brendshëm ijashtëm ejashtme""".split())
# Before the maker in some names, where others have it at the end: "SSD M.2 Kingston".
_FORM = frozenset("m.2 msata nvme sata ddr3 ddr4 ddr5 dimm udimm sodimm so-dimm".split())


class Label(NamedTuple):
    """A name and what stands around it, which is never cut."""
    lead: str
    name: str
    tail: str = ""

    def __str__(self) -> str:
        return self.lead + self.name + self.tail


class _Piece(NamedTuple):
    start: int
    end: int
    key: str                                # as compared: no case, spaces or commas


@lru_cache(maxsize=4096)
def _pieces(name: str) -> Tuple[_Piece, ...]:
    found: List[_Piece] = []
    for match in _PIECE.finditer(name):
        start, word = match.start(), match.group()
        parts = (re.findall(r"[^-/_]*[-/_]+|[^-/_]+", word)
                 if len(word) > _LONG_WORD and " " not in word else [word])
        for part in parts:
            found.append(_Piece(start, start + len(part), _key(part)))
            start += len(part)
    return tuple(found)


def _key(text: str) -> str:
    key = re.sub(r"\s+", "", text.casefold()).strip(".,;:()[]-/_&+\u2013\"'\u201d")
    return key.replace("pciexpress", "pcie").replace("pci-e", "pcie").replace("mt/s", "mhz").replace("\u00d7", "x")


def _keys(name: str) -> FrozenSet[str]:
    return frozenset(piece.key for piece in _pieces(name))


@lru_cache(maxsize=4096)
def _same(text: str) -> str:
    """Equal for two texts nobody would tell apart at a glance."""
    return re.sub(r"[\W_]+", "", text.casefold())


def _spelled_in(key: str, other: str) -> bool:
    """"T-Force" beside "T Force", "128-bit" beside "128bit"; not 2GB beside 32GB."""
    same = _same(key)
    if not same or same not in _same(other):
        return False
    return bool(re.search(rf"(?<!\d){r'[\W_]*'.join(same)}(?!\d)", other.casefold()))


@lru_cache(maxsize=4096)
def _tells(name: str, other: str) -> FrozenSet[int]:
    """The pieces of a name that tell it from another: the other hasn't got them. Not
    another spelling of what it has, nor a word for the kind of thing, unless that is
    all there is."""
    pieces, keys = _pieces(name), _keys(other)
    new = {k for k, piece in enumerate(pieces) if piece.key and piece.key not in keys}
    new = {k for k in new if pieces[k].key not in _KIND} or new
    return frozenset({k for k in new if not _spelled_in(pieces[k].key, other)} or new)


def shorten(labels: Sequence[Label], fits: Callable[[int, str], bool]) -> List[str]:
    """Each label whole where `fits(its index, the text)` allows, else with its name cut.

    Two that would still read the same - they differ only in what no room is left
    for - are numbered: "... (2)".
    """
    whole = [str(label) for label in labels]
    cut = [i for i, text in enumerate(whole) if not fits(i, text)]
    if not cut:
        return whole
    names = [label.name for label in labels]
    done = [i for i in range(len(labels)) if i not in cut]

    def clashes(i: int) -> bool:
        for j in done:
            if _same(labels[i].lead + names[i] + labels[i].tail) \
                    == _same(labels[j].lead + names[j] + labels[j].tail):
                return True
            # At two shops: the same product may read the same, another may not.
            if _keys(labels[i].name) != _keys(labels[j].name) and _same(names[i]) == _same(names[j]):
                return True
        return False

    for i in cut:
        lead, name, tail = labels[i]
        others = [label.name for j, label in enumerate(labels) if j != i]
        number = ""
        for n in range(2, len(labels) + 2):
            names[i] = _cut(name, others, lambda text: fits(i, lead + text + number + tail)) + number
            if not clashes(i):
                break
            number = f" ({n})"
        done.append(i)
    return [label.lead + name + label.tail for label, name in zip(labels, names)]


def brief(name: str, fits: Callable[[str], bool], ends: bool = True) -> str:
    """The name whole if it fits; else without its words for the kind of thing; else
    the maker, the model, the capacity and the speed, and what more there is room for.
    ends=False: no "\u2026" where its start or its end is left out."""
    if not ends:
        name = name.strip(" ,;:")
    if fits(name):
        return name
    text, kept = _worthiest(name, fits, ends)
    if not ends and not _says_capacity(name, kept):
        # What fits only without the "\u2026" must not take the capacity's place.
        kept = _worthiest(name, fits, True)[1]
        if _says_capacity(name, kept):
            text = _drawn(name, _pieces(name), kept, ends)
    return text or _cut_letters(name, fits)


def _worthiest(name: str, fits: Callable[[str], bool], ends: bool) -> Tuple[str, Set[int]]:
    """As many of a name's pieces as fit, by their worth, and which they are."""
    pieces, order = _pieces(name), _by_worth(name)
    best, low, high = "", 0, len(order)
    while low < high:                       # how many of them fit, in a few tries
        count = (low + high + 1) // 2
        text = _drawn(name, pieces, set(order[:count]), ends)
        if fits(text):
            best, low = text, count
        else:
            high = count - 1
    kept = set(order[:low])
    for k in order[low + 1:_CORE] if low else ():       # one too long: perhaps the next
        text = _drawn(name, pieces, kept | {k}, ends)
        if fits(text):
            best = text
            kept.add(k)
    return best, kept


def _says_capacity(name: str, kept: Set[int]) -> bool:
    pieces = _pieces(name)
    return any(_CAPACITY.search(pieces[k].key) for k in kept)


@lru_cache(maxsize=4096)
def _by_worth(name: str) -> Tuple[int, ...]:
    """A name's pieces, the last to go first. Not the words for the kind of thing."""
    pieces = _pieces(name)
    rest = list(range(_start(pieces), len(pieces)))
    first = next((k for k in rest if pieces[k].key not in _FORM), rest[0]) if rest else 0
    chip = next((k for k in rest if _CHIP.match(pieces[k].key)), None)
    size = next((k for k in rest if _CAPACITY.search(pieces[k].key)), None)
    speed = next((k for k in rest if _SPEED.search(pieces[k].key)), None)
    model = chip if chip is not None else first + 1 if first + 1 < len(pieces) else None
    return tuple(dict.fromkeys(
        [k for k in (first, model, size, speed) if k is not None] + rest))


def _start(pieces: Sequence[_Piece]) -> int:
    """Where a name begins, past "Kartelë grafike" or "Memorie RAM"."""
    return next((k for k, p in enumerate(pieces) if p.key not in _KIND), 0)


def _cut(name: str, others: Sequence[str], fits: Callable[[str], bool]) -> str:
    pieces = _pieces(name)
    tells = [new for other in others if (new := _tells(name, other))]

    must: Set[int] = set()
    tried: Set[int] = set()
    while True:
        kept = _fill(name, pieces, must, fits)
        missing = [new for new in tells if not new & kept]
        choice = set().union(*missing) - tried
        if not choice:
            break
        best = max(choice, key=lambda k: (
            sum(k in new for new in missing), bool(_MEASURE.search(pieces[k].key)),
            len(pieces[k].key) > 1 and any(c.isdigit() for c in pieces[k].key), pieces[k].start - pieces[k].end, k))
        tried.add(best)
        if fits(_drawn(name, pieces, must | {best})):
            must.add(best)
    return _drawn(name, pieces, kept) if kept else _cut_letters(name, fits)


def _fill(name: str, pieces: Sequence[_Piece], must: Set[int],
          fits: Callable[[str], bool]) -> Set[int]:
    """`must`, then the name from its start while it fits, then from its end."""
    kept = set(must)
    first = _start(pieces)
    for way in (range(first, len(pieces)), range(len(pieces) - 1, first, -1)):
        for k in way:
            if k not in kept and not fits(_drawn(name, pieces, kept | {k})):
                break
            kept.add(k)
    kind = set(range(first))
    return kept | kind if kind and fits(_drawn(name, pieces, kept | kind)) else kept


def _drawn(name: str, pieces: Sequence[_Piece], kept: Set[int], ends: bool = True) -> str:
    """The kept pieces as the name has them, with a gap for each stretch left out:
    without `ends`, only for those between two that are kept."""
    runs: List[List[int]] = []
    for k in sorted(kept):
        if runs and runs[-1][1] == k - 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    text = GAP.join(_tidy(name[pieces[a].start:pieces[b].end]) for a, b in runs)
    if not runs:
        return GAP
    if not ends:
        return text
    return (GAP * (runs[0][0] > 0) + text + GAP * (runs[-1][1] < len(pieces) - 1))


def _tidy(run: str) -> str:
    run = run.strip(_EDGE)
    if run.count("(") > run.count(")"):
        run = run.replace("(", "", 1) if run.startswith("(") else run.rstrip("(")
    elif run.count(")") > run.count("("):
        run = run.rstrip(")")
    return run.strip(_EDGE)


def _cut_letters(name: str, fits: Callable[[str], bool]) -> str:
    """Not one whole piece fits: its first and last letters."""
    best: Optional[str] = None
    for count in range(1, len(name)):
        end = count // 3
        text = name[:count - end].rstrip() + GAP + (name[-end:].lstrip() if end else "")
        if not fits(text):
            break
        best = text
    return best or GAP
