"""Which of the app's categories a shop's product is, from its name alone.

Pure functions; the patterns are data, in the `classify` section of a
retailer's rules file (rules/<retailer>.json, overridable like the rest).

The rule is: never guess. A shop's category pages are polluted - cables and
brackets among the graphics cards, SD cards and once a washing machine among
the RAM - and a weak keyword match turns that into wrong averages. So a product
is placed in a category only on positive evidence:

* the name *says* what it is (Albanian names lead with the type: "Kartelë
  grafike ...", "Memorie RAM ...", "Disk SSD ..."), and
* it has everything that category *requires* (a GPU chip, a DDR generation,
  an interface), and
* nothing it *rejects* (an SSD word in a RAM name, NVMe in a SATA one), and
* exactly one category passes.

Everything else has one of two outcomes:

* UNCLASSIFIED - kept, with the reason, out of every average until someone
  reviews it. Anything that claims to be one of ours and fails a check lands
  here, as does anything whose name says nothing recognisable.
* IGNORED - confidently something else, named by its own type ("Kabllo ...",
  "Disk HDD ...") or out of scope ("SSD External"). Not stored; counted.
  A name that says it is one of ours is never ignored on an incidental word -
  only on its category's own `out_of_scope` list.

A maker's part number counts as words too. "Memorie RAM Crucial CT32G48C40S5, 32GB
DDR5" says neither laptop nor desktop, but S5 is Crucial's code for a SO-DIMM. The
known ones are data (`part_numbers`), each tied to its brand and its evidence, and are
read as if the name said what they mean.

Desktop memory is never assumed. It needs the word (desktop, DIMM, UDIMM), a part number
that means it, or a line sold only as desktop modules, such as Trident Z (`lines`). A
laptop line, such as Fury Impact, rules desktop out whatever else the name says.

A weak signal is only ever used to reject, never to accept: "rpm" can stop
something being an SSD, but nothing becomes a hard drive - or anything else -
because it mentions rpm (a washing machine does: "1200rpm").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Pattern, Tuple

CLASSIFIED, UNCLASSIFIED, IGNORED = "classified", "unclassified", "ignored"

# Category a product sits in until reviewed; never one of catalog.CATEGORIES.
UNCLASSIFIED_CATEGORY = "unclassified"

MEMORY = ("ram", "ram_sodimm")
SO_DIMM = "SO-DIMM"               # what a laptop module's part number means
UDIMM = "UDIMM"                   # ... and a desktop module's
DESKTOP = "desktop"               # what a desktop line's name says


class ClassifyRulesError(ValueError):
    """The `classify` section of a rules file is malformed."""


@dataclass(frozen=True)
class Classification:
    status: str                       # CLASSIFIED, UNCLASSIFIED or IGNORED
    category: Optional[str] = None    # set only when CLASSIFIED
    reason: str = ""                  # why, in words a reviewer can act on
    conflict: bool = False            # its number or line contradicts it: for a reviewer

    @property
    def tracked(self) -> bool:
        """Kept in the database (classified or awaiting review)."""
        return self.status != IGNORED


@dataclass(frozen=True)
class Attributes:
    brand: str = ""
    capacity_gb: Optional[int] = None   # RAM total, SSD decimal GB, GPU memory
    form_factor: str = ""               # DIMM / SO-DIMM, M.2 2280 / 2.5", ...
    interface: str = ""                 # DDR5-6000 CL30, PCIe 4.0 / SATA III, GDDR7
    model: str = ""                     # GPU chip, e.g. "RTX 5070 Ti"
    vendor: str = ""                    # GPU chip maker: NVIDIA, AMD, Intel
    modules: Optional[int] = None       # RAM kit size: 2 for 2x16GB
    module_gb: Optional[int] = None


# -- rules -----------------------------------------------------------------
@dataclass
class _Category:
    name: str
    says: List[Pattern]
    requires: List[Tuple[str, Pattern]]
    rejects: List[Tuple[str, Pattern]]
    out_of_scope: List[Tuple[str, Pattern]]


@dataclass(frozen=True)
class PartNumber:
    brand: Pattern
    number: Pattern
    means: str                   # words a name could have said: "SO-DIMM", "server memory"


@dataclass(frozen=True)
class Line:
    brand: Pattern
    line: Pattern


@dataclass
class Classifier:
    categories: List[_Category]
    ignore: List[Tuple[str, Pattern]]
    brands: List[Tuple[str, Pattern]] = field(default_factory=list)
    part_numbers: List[PartNumber] = field(default_factory=list)
    states: List[Tuple[str, Pattern]] = field(default_factory=list)   # word -> how names say it
    desktop: Optional[Pattern] = None
    desktop_lines: List[Line] = field(default_factory=list)
    laptop_lines: List[Line] = field(default_factory=list)

    def classify(self, name: str, also: Iterable[str] = ()) -> Classification:
        return classify(name, self, also)

    def part_means(self, name: str) -> List[str]:
        """What the maker's part number in this name says, if it is a known one."""
        text = normalise(name)
        return list(dict.fromkeys(p.means for p in self.part_numbers
                                  if p.number.search(text) and p.brand.search(text)))

    def stated(self, name: str) -> List[str]:
        """The words of `states` that the name itself says."""
        text = normalise(name)
        return [word for word, p in self.states if p.search(text)]

    def says_desktop(self, name: str) -> bool:
        return self.desktop is not None and bool(self.desktop.search(normalise(name)))

    def desktop_line(self, name: str) -> str:
        """The line in this name that is sold only as desktop memory, or ""."""
        return _line(normalise(name), self.desktop_lines)

    def laptop_line(self, name: str) -> str:
        """The laptop memory line in this name, or ""."""
        return _line(normalise(name), self.laptop_lines)

    def is_memory(self, name: str) -> bool:
        """The name says it is a memory module, whatever kind."""
        text = normalise(name)
        return any(p.search(text) for c in self.categories if c.name in MEMORY for p in c.says)

    def attributes(self, name: str, category: Optional[str]) -> Attributes:
        return attributes(name, category, self)


def _line(text: str, lines: List[Line]) -> str:
    for known in lines:
        m = known.line.search(text)
        if m and known.brand.search(text):
            return m.group(0)
    return ""


def _compile(pattern: str, where: str) -> Pattern:
    if not isinstance(pattern, str) or not pattern:
        raise ClassifyRulesError(f"{where}: a pattern must be a non-empty string")
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise ClassifyRulesError(f"{where}: bad regex {pattern!r}: {exc}") from None


def _named(spec, where: str) -> List[Tuple[str, Pattern]]:
    if spec is None:
        return []
    if not isinstance(spec, dict):
        raise ClassifyRulesError(f"{where}: must be an object of description -> regex")
    return [(label, _compile(p, f"{where}.{label}")) for label, p in spec.items()]


def build(rules: Dict, known: Optional[set] = None) -> Classifier:
    """Compile a retailer's `classify` section; raise ClassifyRulesError if bad.

    `known` is the set of category keys the app has; a rule for any other
    category is an error rather than a silent new category.
    """
    section = rules.get("classify")
    if not isinstance(section, dict):
        raise ClassifyRulesError("the rules have no 'classify' section")
    cats = section.get("categories")
    if not isinstance(cats, dict) or not cats:
        raise ClassifyRulesError("classify.categories must be a non-empty object")
    categories = []
    for key, spec in cats.items():
        where = f"classify.categories.{key}"
        if known is not None and key not in known:
            raise ClassifyRulesError(f"{where}: not one of the app's categories")
        if key == UNCLASSIFIED_CATEGORY or not isinstance(spec, dict):
            raise ClassifyRulesError(f"{where}: must be an object")
        says = spec.get("says")
        if not isinstance(says, list) or not says:
            raise ClassifyRulesError(f"{where}.says: needs at least one pattern - a "
                                     f"category nothing can claim to be is never used")
        if not spec.get("requires"):
            raise ClassifyRulesError(f"{where}.requires: needs at least one check - "
                                     f"a name alone is not evidence enough")
        categories.append(_Category(
            name=key,
            says=[_compile(p, f"{where}.says") for p in says],
            requires=_named(spec.get("requires"), f"{where}.requires"),
            rejects=_named(spec.get("rejects"), f"{where}.rejects"),
            out_of_scope=_named(spec.get("out_of_scope"), f"{where}.out_of_scope"),
        ))
    brands = []
    for brand in section.get("brands", []):
        if not isinstance(brand, str) or not brand.strip():
            raise ClassifyRulesError("classify.brands: each brand must be a name")
        brands.append((brand, re.compile(
            r"(?<![\w.])" + re.escape(brand).replace(r"\ ", r"\s+") + r"(?![\w])", re.I)))
    known, states, desktop = _part_numbers(section.get("part_numbers"))
    return Classifier(categories, _named(section.get("ignore"), "classify.ignore"), brands,
                      known, states, desktop, *_lines(section.get("lines")))


def _brand_pattern(brand: str, at: str) -> Pattern:
    return _compile(r"(?<!\w)" + re.escape(brand).replace(r"\ ", r"\s*") + r"(?!\w)", at)


def _lines(spec) -> Tuple[List[Line], List[Line]]:
    where = "classify.lines"
    if spec is None:
        return [], []
    if not isinstance(spec, dict) or not all(isinstance(spec.get(k, []), list)
                                             for k in ("desktop", "laptop")):
        raise ClassifyRulesError(f"{where}: must be an object of 'desktop' and 'laptop' lists")
    found: Dict[str, List[Line]] = {"desktop": [], "laptop": []}
    for kind, lines in found.items():
        for i, entry in enumerate(spec.get(kind, [])):
            at = f"{where}.{kind}[{i}]"
            brands = entry.get("brand") if isinstance(entry, dict) else None
            brands = [brands] if isinstance(brands, str) else brands
            if not isinstance(brands, list) or not brands or not all(
                    isinstance(v, str) and v.strip()
                    for v in (*brands, entry.get("line"), entry.get("because"))):
                raise ClassifyRulesError(f"{at}: needs a brand (or a list of its spellings), a "
                                         f"line, and because of what evidence")
            line = _compile(r"(?<!\w)(?:" + entry["line"] + r")(?!\w)", at)
            lines += [Line(_brand_pattern(brand, at), line) for brand in brands]
    return found["desktop"], found["laptop"]


def _part_numbers(spec) -> Tuple[List[PartNumber], List[Tuple[str, Pattern]], Optional[Pattern]]:
    where = "classify.part_numbers"
    if spec is None:
        return [], [], None
    if not isinstance(spec, dict) or not isinstance(spec.get("known", []), list):
        raise ClassifyRulesError(f"{where}: must be an object with a list of 'known' numbers")
    known = []
    for i, entry in enumerate(spec.get("known", [])):
        at = f"{where}.known[{i}]"
        if not isinstance(entry, dict) or not all(
                isinstance(entry.get(k), str) and entry[k].strip()
                for k in ("brand", "number", "means", "because")):
            raise ClassifyRulesError(f"{at}: needs a brand, a number, what it means, and "
                                     f"because of what evidence")
        known.append(PartNumber(
            _brand_pattern(entry["brand"], at),
            _compile(r"(?<![\w-])(?:" + entry["number"] + r")(?!\w)", at), entry["means"]))
    desktop = spec.get("desktop")
    return (known, _named(spec.get("states"), f"{where}.states"),
            _compile(desktop, f"{where}.desktop") if desktop is not None else None)


# -- classification --------------------------------------------------------
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿­®™"))  # and (R), TM
_QUOTES = str.maketrans({"″": '"', "”": '"', "“": '"', "′": "'",
                         "–": "-", "—": "-",
                         # the hyphens a name can carry: "SO\u2011DIMM" is SO-DIMM
                         "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-", " ": " "})


def normalise(name: str) -> str:
    """One spelling of a shop's name: no invisible characters, plain quotes."""
    text = unicodedata.normalize("NFC", name or "").translate(_INVISIBLE).translate(_QUOTES)
    return re.sub(r"\s+", " ", text).strip()


def classify(name: str, rules: Classifier, also: Iterable[str] = ()) -> Classification:
    """Where a name belongs. `also` is what is known besides the name, in words a name
    could have said ("SO-DIMM"): what other listings of the same part number say."""
    text = normalise(name)
    if not text:
        return Classification(UNCLASSIFIED, reason="the product has no name")
    means = rules.part_means(text)
    memory = rules.is_memory(text)
    laptop_line = rules.laptop_line(text) if memory else ""
    desktop_line = rules.desktop_line(text) if memory else ""
    known = [*means, *also]
    verdict = _by_words(text, rules)
    if verdict.status == IGNORED:
        return verdict                    # the name alone settles it, in its own words
    if known or desktop_line:
        verdict = _by_words(" ".join([text, *known, *([DESKTOP] if desktop_line else [])]), rules)
    says_laptop = SO_DIMM in rules.stated(text)
    if verdict.status == CLASSIFIED and SO_DIMM in known and not says_laptop \
            and (desktop_line or rules.says_desktop(text)):
        return Classification(UNCLASSIFIED, conflict=True, reason=(
            "the name says desktop, but the part number is a laptop module's" if SO_DIMM in means
            else "the name says desktop, but the same part number is listed as a laptop module"))
    if verdict.category == "ram_sodimm" and UDIMM in means:
        return Classification(UNCLASSIFIED, conflict=True, reason=(
            "the name says laptop, but the part number is a desktop module's"))
    if laptop_line and verdict.status != IGNORED and verdict.category != "ram_sodimm":
        return Classification(UNCLASSIFIED, conflict=True, reason=(
            f"{laptop_line} is a laptop memory line, but nothing says SO-DIMM"))
    return verdict


def _by_words(text: str, rules: Classifier) -> Classification:

    passed: List[str] = []
    claimed: List[Tuple[str, str]] = []           # (category, what it lacks or mentions)
    outside: List[Tuple[str, str]] = []           # (category, what it is instead)
    refuted: List[str] = []                       # met the requirements, then rejected
    for cat in rules.categories:
        if not any(p.search(text) for p in cat.says):
            continue
        scope = [label for label, p in cat.out_of_scope if p.search(text)]
        if scope:
            outside.append((cat.name, scope[0]))
            continue
        missing = [label for label, p in cat.requires if not p.search(text)]
        rejected = [label for label, p in cat.rejects if p.search(text)]
        if rejected and not missing:
            # Had everything it needs and was still ruled out: the most telling reason.
            refuted.append(f"looks like {cat.name} but mentions {rejected[0]}")
        elif missing:
            claimed.append((cat.name, f"names no {missing[0]}"))
        elif rejected:
            claimed.append((cat.name, f"mentions {rejected[0]}"))
        else:
            passed.append(cat.name)

    if len(passed) == 1:
        return Classification(CLASSIFIED, passed[0])
    if len(passed) > 1:
        return Classification(UNCLASSIFIED, reason="fits more than one category: "
                                                   + ", ".join(passed))
    if claimed or refuted:
        if outside:
            # e.g. "Memorie SSD ... USB": not RAM (mentions SSD), and an external
            # drive as far as the SSD categories go - confidently not ours.
            return Classification(IGNORED, reason=outside[0][1])
        if refuted:
            # Every category it met and was ruled out of, so the reviewer sees all of
            # it: "looks like ram but mentions a laptop SO-DIMM; looks like ram_sodimm
            # but mentions server or ECC memory".
            return Classification(UNCLASSIFIED, reason="; ".join(refuted))
        cats = " or ".join(c for c, _ in claimed)
        gaps = {gap for _, gap in claimed}
        if len(gaps) == 1:
            # One thing missing whichever it is - "Memorie RAM ..., 16GB, 3200MHz"
            # names no DDR generation, desktop or laptop: say that.
            return Classification(UNCLASSIFIED, reason=f"looks like {cats} but {gaps.pop()}")
        # "Disk SSD GoodRam PX500, 512GB": an SSD, but neither SATA nor NVMe.
        return Classification(UNCLASSIFIED, reason=f"looks like {cats} but the name "
                                                   f"doesn't settle which")
    if outside:
        return Classification(IGNORED, reason=outside[0][1])
    for label, p in rules.ignore:
        if p.search(text):
            return Classification(IGNORED, reason=label)
    return Classification(UNCLASSIFIED, reason="the name does not say it is one of "
                                               "the tracked kinds of product")


# -- attributes ------------------------------------------------------------
_KIT = re.compile(r"\b(\d{1,2})\s?x\s?(\d{1,3})\s?gb?\b", re.I)
# "32GB ... Kit CL40 (2x16)": without its GB only where the name says "Kit", and only if it
# comes to the size the name gives. One says 32GB and (2x32), and that is not for us to settle.
_BARE_KIT = re.compile(r"(?=.*\bkit\b).*\((\d{1,2})\s?x\s?(\d{1,3})\)", re.I)
# "NVIDIA,16 GB" and "DDR4,16GB" say 16: the comma parts two facts. In "1,92 TB" it is a
# decimal comma, but only after one or two digits that stand alone, unlike 5070 or 4.0.
_GB = re.compile(r"(?:(?<![\w.,])|(?<=[^\d],)|(?<=[^\W\d]\d,)|(?<=[^\W\d]\d\d,)|(?<=\.\d,)|(?<=\d{3},))"
                 r"(\d{1,2}[.,]\d{1,2}|\d{1,5}(?:\.\d{1,2})?)\s?(tb|gb|g)(?![\w])", re.I)
_DDR = re.compile(r"\bddr\s?([2-5])\b", re.I)
# The generation a speed implies when no DDR is named - 1600 DDR3, 2666/3200/3600
# DDR4, 5600 and up DDR5 - as the rules use it. Generation only, never the form.
_SPEED_GEN = re.compile(r"\b(?:(1600)|(2666|3200|3600)|(5[6-9]\d\d|[6-9]\d{3}|1[0-2]\d{3}))(?:\s?(?:mhz|mt/?s|hz))?\b(?!\s?(?:mah|wh|rpm|gb|tb|mb|w|v)\b)", re.I)
_RAM_SPEED = re.compile(r"\b(\d{4,5})\s?(?:mhz|mt/s)|\bddr[45]-(\d{4,5})\b", re.I)
_CL = re.compile(r"\bcl\s?(\d{2})\b", re.I)
_SODIMM = re.compile(r"\bc?so[\s-]?dimm\b|\blaptop", re.I)
_PCIE_GEN = re.compile(r"\bpci[\s-]?e(?:xpress)?\s?(?:gen\s?)?([345])(?:\.0)?|\bgen\s?([345])\b", re.I)
_NVME = re.compile(r"nvme|\bpci[\s-]?e|pci express", re.I)    # NVMe in a model code too
_M2 = re.compile(r"\bm\.2\b", re.I)
_M2_SIZE = re.compile(r"\b(22(?:30|42|60|80|110))\b")
_TWO_FIVE = re.compile(r"\b2[.,]5\s?(?:\"|''|inch|\b)", re.I)
_GDDR = re.compile(r"\b(g?)ddr\s?(\d)(x?)\b", re.I)
_GPU_MODELS = [
    # (vendor, pattern, formatter); first match wins, so specific before general
    ("AMD", re.compile(r"\bradeon\s+(ai\s+)?pro\s+(wx\s?\d{4}|w\d{4}|r\d{4})\b", re.I),
     lambda m: "Radeon " + ("AI " if m.group(1) else "") + "Pro "
     + re.sub(r"\s+", " ", m.group(2).upper())),
    ("NVIDIA", re.compile(r"\bquadro\s+([a-z]?\d{3,4})\b", re.I),
     lambda m: f"Quadro {m.group(1).upper()}"),
    ("NVIDIA", re.compile(r"\b(rtx|gtx|gt)\s?-?(pro\s|a)?(\d{3,4}e?)\s?(ti\s?super|super|ti)?\b", re.I),
     lambda m: " ".join(filter(None, [m.group(1).upper(),
                                      (m.group(2) or "").strip().title() or None,
                                      m.group(3).upper(),
                                      _suffix(m.group(4))]))),
    ("AMD", re.compile(r"\brx\s?(\d{3,4})\s?(xtx|xt|gre)?\b", re.I),
     lambda m: " ".join(filter(None, ["RX", m.group(1), (m.group(2) or "").upper() or None]))),
    ("Intel", re.compile(r"\barc\s?(pro\s?)?([ab]\d{2,3})\b", re.I),
     lambda m: "Arc " + ("Pro " if m.group(1) else "") + m.group(2).upper()),
    # Data-centre and workstation boards, named by chip alone ("PNY L40S", "HP T400E").
    ("NVIDIA", re.compile(r"\b(a2|a10|a16|a30|a40|a100|a800|h100|h200|l4|l40s?|t4|t400e?"
                          r"|t600|t1000)\b", re.I),
     lambda m: m.group(1).upper()),
    ("AMD", re.compile(r"\b(r\d{4}s?)\s+ai\s+pro\b", re.I),
     lambda m: f"Radeon AI Pro {m.group(1).upper()}"),
]
_VENDOR_WORDS = [("NVIDIA", re.compile(r"\b(nvidia|geforce|quadro)\b", re.I)),
                 ("AMD", re.compile(r"\b(amd|radeon)\b", re.I)),
                 ("Intel", re.compile(r"\bintel\b", re.I))]


def _suffix(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    return {"ti": "Ti", "super": "SUPER", "tisuper": "Ti SUPER"}.get(
        re.sub(r"\s+", "", text.lower()), text)


def _gb(number: str, unit: str) -> Optional[int]:
    value = float(number.replace(",", "."))
    value = value * 1000 if unit.lower() == "tb" else value
    return int(round(value)) if value > 0 else None


def _brand(text: str, rules: Classifier) -> str:
    best: Tuple[int, int, str] = (len(text) + 1, 0, "")
    for brand, p in rules.brands:
        m = p.search(text)
        if m and (m.start(), -len(m.group(0))) < (best[0], -best[1]):
            best = (m.start(), len(m.group(0)), brand)
    return best[2]


def attributes(name: str, category: Optional[str], rules: Classifier) -> Attributes:
    """What the name says about the product. Missing facts stay empty: a
    capacity the name doesn't give is None, not a guess."""
    text = normalise(name)
    brand = _brand(text, rules)
    if category in ("ram", "ram_sodimm"):
        return _ram(text, brand, category)
    if category in ("nvme_ssd", "sata_ssd"):
        return _ssd(text, brand, category)
    if category == "gpu":
        return _gpu(text, brand)
    return Attributes(brand=brand)


@lru_cache(maxsize=None)
def specs(name: str, category: Optional[str]) -> Attributes:
    """attributes() without the brand, which needs a shop's rules: what the
    name says about capacity, kit, generation and GPU chip.

    Remembered for good: nothing but the two arguments goes into it, and a
    renamed or moved product asks with different ones."""
    text = normalise(name)
    if category in ("ram", "ram_sodimm"):
        return _ram(text, "", category)
    if category in ("nvme_ssd", "sata_ssd"):
        return _ssd(text, "", category)
    if category == "gpu":
        return _gpu(text, "")
    return Attributes()


def _ram(text: str, brand: str, category: str) -> Attributes:
    kit = _KIT.search(text)
    modules = module_gb = None
    if kit:
        modules, module_gb = int(kit.group(1)), int(kit.group(2))
    total = None
    for m in _GB.finditer(text):
        if kit and kit.start() <= m.start() < kit.end():
            continue                              # the "16GB" inside "2x16GB"
        if m.group(2).lower() == "gb" or m.group(2).lower() == "g":
            total = _gb(m.group(1), "gb")
            break
    if total is None and modules and module_gb:
        total = modules * module_gb
    bare = None if kit else _BARE_KIT.match(text)
    if bare and int(bare.group(1)) * int(bare.group(2)) == total:
        modules, module_gb = int(bare.group(1)), int(bare.group(2))
    ddr = _DDR.search(text)
    speed = _RAM_SPEED.search(text)
    cl = _CL.search(text)
    parts = []
    generation = ddr.group(1) if ddr else None
    rate = (speed.group(1) or speed.group(2)) if speed else None
    if generation is None:
        by_speed = _SPEED_GEN.search(text)
        if by_speed:
            generation = "3" if by_speed.group(1) else "4" if by_speed.group(2) else "5"
            rate = rate or next(g for g in by_speed.groups() if g)
    if generation:
        parts.append(f"DDR{generation}" + (f"-{rate}" if rate else ""))
    if cl:
        parts.append(f"CL{cl.group(1)}")
    # Laptop RAM is SO-DIMMs, also when only the reviewer knew and the name doesn't say.
    laptop = category == "ram_sodimm" or _SODIMM.search(text)
    return Attributes(brand=brand, capacity_gb=total,
                      form_factor="SO-DIMM" if laptop else "DIMM",
                      interface=" ".join(parts), modules=modules, module_gb=module_gb)


def _ssd(text: str, brand: str, category: str) -> Attributes:
    capacity = None
    for m in _GB.finditer(text):
        if m.group(2).lower() in ("tb", "gb", "g"):
            capacity = _gb(m.group(1), m.group(2))
            break
    if category == "nvme_ssd":
        gen = _PCIE_GEN.search(text)
        interface = f"PCIe {gen.group(1) or gen.group(2)}.0" if gen else (
            "PCIe" if _NVME.search(text) else "")
    else:
        interface = "SATA III"
    form = ""
    if _M2.search(text) or _M2_SIZE.search(text):
        size = _M2_SIZE.search(text)
        form = f"M.2 {size.group(1)}" if size else "M.2"
    elif _TWO_FIVE.search(text):
        form = '2.5"'
    return Attributes(brand=brand, capacity_gb=capacity, form_factor=form, interface=interface)


def _gpu(text: str, brand: str) -> Attributes:
    model = vendor = ""
    for maker, pattern, fmt in _GPU_MODELS:
        m = pattern.search(text)
        if m:
            model, vendor = fmt(m), maker
            break
    if not vendor:
        for maker, p in _VENDOR_WORDS:
            if p.search(text):
                vendor = maker
                break
    memory = None
    for m in _GB.finditer(text):
        memory = _gb(m.group(1), m.group(2))
        if memory and memory <= 96:               # a GPU's memory, not a disk size
            break
        memory = None
    gddr = _GDDR.search(text)
    memory_type = ""
    if gddr:
        memory_type = ("GDDR" if gddr.group(1) else "DDR") + gddr.group(2) + gddr.group(3).upper()
    return Attributes(brand=brand, capacity_gb=memory, model=model, vendor=vendor,
                      interface=memory_type)
