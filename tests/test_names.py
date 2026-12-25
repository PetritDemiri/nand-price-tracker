"""Cutting product names without two of them coming to look the same."""

import re
import unittest

from nandtrack.ui.names import Label, brief, shorten

LONGEST = ("Kartë grafike ASUS Prime Radeon RX 9060 XT OC 16GB GDDR6 (PRIME-RX9060XT-O16G), "
           "PCIe 5.0, 1x HDMI 2.1b, 2x DisplayPort 2.1a, e zezë")
RIPJAWS = "Memorie G.Skill Ripjaws M5 RGB, DDR5, 32 GB, 6000 MHz, CL30, F5-6000J3040F16GX2-"

# Names the shops really use, and what tells each from the other.
PAIRS = {
    "last letters": (RIPJAWS + "RM5RK", RIPJAWS + "RM5RW", "RM5RK", "RM5RW"),
    "colour": ("Kartë grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0, e bardhë",
               "Kartë grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0, e zezë",
               "bardhë", "zezë"),
    "capacity in the middle": (
        "Memorie operative Silicon Power XPOWER Zenith DDR5 Gaming, 64GB, UDIMM ECC, 288-pin",
        "Memorie operative Silicon Power XPOWER Zenith DDR5 Gaming, 32GB, UDIMM ECC, 288-pin",
        "64GB", "32GB"),
    "speed": ("Memorie RAM Kingston FURY Beast RGB Expo White, DDR5, 32GB, 5600MHz, CL36, e bardhë",
              "Memorie RAM Kingston FURY Beast RGB Expo White, DDR5, 32GB, 6000MHz, CL36, e bardhë",
              "5600MHz", "6000MHz"),
    "chip": ("Kartelë grafike Gigabyte GeForce RTX 5070 WINDFORCE OC SFF, 12GB GDDR7, e zezë",
             "Kartelë grafike Gigabyte GeForce RTX 5070 Ti WINDFORCE OC SFF, 12GB GDDR7, e zezë",
             "RTX 5070", "5070 Ti"),
}


def within(room):
    return lambda _, text: len(text) <= room


class ShortenTests(unittest.TestCase):
    def test_a_name_that_fits_is_left_alone(self) -> None:
        labels = [Label("Foleja: ", LONGEST, " at €960.00"), Label("", "MSI RTX 5070")]
        room = len(str(labels[0]))
        self.assertEqual(shorten(labels, within(room)), [str(label) for label in labels])
        self.assertEqual(shorten(labels, within(room - 1))[1], "MSI RTX 5070")
        self.assertNotEqual(shorten(labels, within(room - 1))[0], str(labels[0]))

    def test_what_tells_two_names_apart_is_kept(self) -> None:
        for what, (one, other, mark, other_mark) in PAIRS.items():
            for room in range(18, min(len(one), len(other))):
                with self.subTest(what=what, room=room):
                    first, second = shorten([Label("", one), Label("", other)], within(room))
                    self.assertLessEqual(max(len(first), len(second)), room)
                    self.assertIn(mark, first)
                    self.assertIn(other_mark, second)
                    self.assertNotEqual(first, second)

    def test_one_name_that_is_the_start_of_another(self) -> None:
        short = "SSD SanDisk Optimus GX PRO 850X, 4TB, M.2 PCIe 4.0 NVMe"
        for room in range(18, len(short)):
            first, second = shorten([Label("", short), Label("", short + ", TLC 3D NAND")],
                                    within(room))
            self.assertTrue(any(word in second for word in ("TLC", "3D", "NAND")), second)
            self.assertNotEqual(first, second)

    def test_a_cut_name_is_told_from_one_shown_whole(self) -> None:
        whole = "Corsair Vengeance 32GB DDR5"
        cut = "Memorie RAM Corsair Vengeance 32GB DDR5 6000MHz CL30 e zezë"
        texts = shorten([Label("", whole), Label("", cut)], within(len(whole)))
        self.assertEqual(texts[0], whole)
        self.assertRegex(texts[1], "6000MHz|CL30|zezë")

    def test_what_stands_around_a_name_is_never_cut(self) -> None:
        for room in range(50, 150, 7):
            text, = shorten([Label("cheapest available: ", LONGEST, " at €960.00 · Foleja")],
                            within(room))
            self.assertTrue(text.startswith("cheapest available: "))
            self.assertTrue(text.endswith(" at €960.00 · Foleja"))
            self.assertLessEqual(len(text), room)

    def test_the_start_is_kept_first(self) -> None:
        """The maker, the model and the capacity; not "graphics card", nor the ports."""
        text, = shorten([Label("", LONGEST)], within(48))
        self.assertEqual(text, "…ASUS Prime Radeon RX 9060 XT OC 16GB GDDR6…")

    def test_two_words_for_a_graphics_card_are_not_the_difference(self) -> None:
        name = " grafike XFX Swift AMD Radeon RX 9070XT, 16GB GDDR6, PCI Express 5.0"
        for room in range(18, 60):
            first, second = shorten([Label("", "Kartë" + name + ", e zezë"),
                                     Label("", "Kartelë" + name + ", e bardhë")], within(room))
            self.assertIn("zezë", first)
            self.assertIn("bardhë", second)
            self.assertNotIn("Kart", first + second)

    def test_another_spelling_is_not_the_difference(self) -> None:
        one = "Memorie RAM Team T Force Delta RGB 32GB, DDR5 6400MHz, CL32, e zezë"
        other = "Memorie RAM Team T-Force Delta RGB 32GB, DDR5 5200MHz, për desktop, e zezë"
        for room in range(22, 60):
            first, second = shorten([Label("", one), Label("", other)], within(room))
            self.assertRegex(first, "6400MHz|CL32")
            self.assertIn("5200MHz", second)
        first, second = shorten([
            Label("", "SSD AFOX ME300, M.2 PCI-Ex4, 2TB, TLC, 3.5 / 2.6 GB/s, NVMe"),
            Label("", "SSD AFOX ME300, M.2 PCIe x4, 512GB, QLC, NVMe, 3.2 GB/s")], within(25))
        self.assertIn("2TB", first)
        self.assertIn("512GB", second)

    def test_names_that_differ_only_in_a_comma_are_numbered(self) -> None:
        name = "Memorie RAM për laptop Patriot Viper Steel PVS48G320C8S, 8GB{} DDR4 3200MHz, SODIMM"
        for room in (20, 30, 45, 60):
            first, second = shorten([Label("", name.format("")), Label("", name.format(","))],
                                    within(room))
            self.assertNotIn("(2)", first)
            self.assertTrue(second.endswith(" (2)"), second)
            self.assertLessEqual(len(second), room)

    def test_the_same_product_at_two_shops_is_not_numbered(self) -> None:
        texts = shorten([Label("Gjirafa50: ", LONGEST), Label("Foleja: ", LONGEST)], within(45))
        self.assertTrue(texts[0].startswith("Gjirafa50: ") and texts[1].startswith("Foleja: "))
        self.assertFalse(any("(2)" in text for text in texts), texts)

    def test_two_products_at_two_shops_do_not_read_as_one(self) -> None:
        for what, (one, other, mark, other_mark) in PAIRS.items():
            texts = shorten([Label("Gjirafa50: ", one), Label("Foleja: ", other)], within(34))
            self.assertIn(mark, texts[0], what)
            self.assertIn(other_mark, texts[1], what)

    def test_ten_at_once_and_almost_no_room(self) -> None:
        names = [name for pair in PAIRS.values() for name in pair[:2]]
        for room in (60, 34, 24, 14, 9):
            texts = shorten([Label("", name) for name in names], within(room))
            self.assertEqual(len(set(texts)), len(names), texts)
            self.assertLessEqual(max(map(len, texts)), room)

    def test_one_endless_word(self) -> None:
        text, = shorten([Label("", "KF560C36BBEAK232KF560C36BBEAK264")], within(12))
        self.assertLessEqual(len(text), 12)
        self.assertRegex(text, "^KF56.*…")


class BriefTests(unittest.TestCase):
    """A table's names: each by itself."""

    KIT = "Memorie RAM Kingston Fury Beast KF560C30BWE-16, DDR5, 16GB 6000MHz CL30, e bardhë"

    def at(self, name: str, room: int) -> str:
        text = brief(name, lambda part: len(part) <= room)
        self.assertLessEqual(len(text), room)
        return text

    def test_whole_when_it_fits(self) -> None:
        self.assertEqual(self.at(self.KIT, len(self.KIT)), self.KIT)

    def test_the_words_for_its_kind_go_first(self) -> None:
        for name, rest in (
                (self.KIT, self.KIT[len("Memorie RAM "):]),
                ("Kartelë grafike PNY RTX A1000 8GB GDDR6", "PNY RTX A1000 8GB GDDR6"),
                ("Memorie RAM për laptop AFOX DDR4, 16GB, 3200MHz", "AFOX DDR4, 16GB, 3200MHz"),
                ("SSD i brendshëm ADATA SU650 512GB", "ADATA SU650 512GB")):
            self.assertEqual(self.at(name, len(name) - 1), "\u2026" + rest)

    def test_then_the_maker_the_model_the_capacity_and_the_speed_stay(self) -> None:
        for name, room, parts in (
                (self.KIT, 33, ("Kingston", "Fury", "16GB", "6000MHz")),
                ("Memorie G.Skill Ripjaws M5 RGB, DDR5, 32 GB, 6000 MHz, CL30, F5-6000J3040F16GX2-RM5RK",
                 33, ("G.Skill", "Ripjaws", "32 GB", "6000 MHz")),
                ("Kartelë grafike PowerColor Red Devil Radeon RX 9070 XT Spectral White, 16GB GDDR6, "
                 "e bardhë", 32, ("PowerColor", "RX 9070 XT", "16GB")),
                ("Kartelë grafike Gainward RTX 5070Ti Phoenix-S 16GB GDDR7, PCI Express 5.0",
                 28, ("Gainward", "RTX 5070Ti", "16GB")),
                ("SSD M.2 Transcend MTE260S 2TB, PCIe Gen5 x4 NVMe, M.2 2280, 9000 MB/s, me heatsink",
                 34, ("Transcend", "MTE260S", "2TB", "9000 MB/s"))):
            text = self.at(name, room)
            for part in parts:
                self.assertIn(part, text)

    def test_one_too_long_does_not_cost_the_next(self) -> None:
        name = "Kartelë grafike PowerColor Hellhound Radeon RX 9070 XT, 16GB GDDR6, PCIe 5.0"
        self.assertEqual(self.at(name, 18), "\u2026PowerColor\u202616GB\u2026")

    def test_never_numbered_and_never_empty(self) -> None:
        for room in range(4, 80):
            self.assertNotIn("(2)", self.at(self.KIT, room))
            self.assertRegex(self.at(self.KIT, room), "[A-Z]")

    def test_without_its_ends_only_the_middle_is_marked(self) -> None:
        for room, text in ((len(self.KIT) - 1, self.KIT[len("Memorie RAM "):]),
                           (36, "Kingston Fury Beast\u202616GB 6000MHz"), (22, "Kingston Fury\u202616GB")):
            self.assertEqual(brief(self.KIT, lambda part: len(part) <= room, False), text)
        self.assertEqual(brief("AFOX DDR4, 16GB, ", lambda part: True, False), "AFOX DDR4, 16GB")

    def test_without_its_ends_no_less_of_it_is_said(self) -> None:
        names = (self.KIT, "Kartelë grafike PowerColor Hellhound Radeon RX 9070 XT, 16GB GDDR6, PCIe 5.0",
                 "Memorie RAM Corsair CMK5X8G1A52Z40B2, DDR5, 8GB, 5200MHz, e zezë",
                 "Memorie RAM për laptop CoreParts MMDE059-4GB, 4GB, DDR4, 2666MHz",
                 "SSD M.2 Transcend MTE260S 2TB, PCIe Gen5 x4 NVMe, M.2 2280, 9000 MB/s, me heatsink",
                 "Memorie RAM Transcend JetRam, 16GB DDR4, 3200MHz")
        for name in names:
            for room in range(12, len(name) + 1):
                with self.subTest(name=name, room=room):
                    before = self.at(name, room)
                    now = brief(name, lambda part, room=room: len(part) <= room, False)
                    self.assertLessEqual(len(now), room)
                    self.assertNotRegex(now, r"^[\s,;:\u2026]|[\s,;:\u2026]$")
                    if re.search(r"\d\s?[GT]B(?!/)", before):
                        self.assertRegex(now, r"\d\s?[GT]B(?!/)")

    def test_a_few_tries_do(self) -> None:
        tries = []
        brief(self.KIT, lambda part: tries.append(part) or len(part) <= 30)
        self.assertLess(len(tries), 11)


if __name__ == "__main__":
    unittest.main()
