"""Classifying shop products by name: positive evidence only, never a guess.

The inline names are real Gjirafa50 tile names from 2026-12-15 and run
anywhere. The sample test reads every listing page saved in samples/
(gitignored) and skips without them.

Run from the project root:  python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import json
import os
import unittest
from collections import Counter
from pathlib import Path

from tests import HOME as _HOME  # sets NANDTRACK_HOME before nandtrack loads

from nandtrack import classify, scrape  # noqa: E402
from nandtrack.catalog import CATEGORIES  # noqa: E402
from nandtrack.classify import CLASSIFIED, IGNORED, UNCLASSIFIED  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = Path(os.environ.get("NANDTRACK_SAMPLES", ROOT / "samples"))

RULES = scrape.load_rules("gjirafa50")
C = classify.build(RULES, set(CATEGORIES))

PLACED = {
    "ram": [
        "Memorie RAM Kingston FURY Beast, 16GB DDR5 5600MT/s, Kit 2x8GB, e zezë",
        "Moduli i memories PATRIOT VIPER Venom, DDR5, 32GB (2x16GB), 6000MHz, CL30, XMP 3.0",
        "Ram DDR5 G.Skill Flare X5, 16GB 6000MHz, AMD EXPO, i zi",
        "Memorie G.Skill Trident Z RGB, DDR4, 16 GB, 3600 MHz, CL16, F4-3600C16D-16GTZRC",
        # Spellings the shop also uses (real names, 2026-12-15 crawl).
        "Modul memorie G.Skill Flare X5 F5-6000J3038F8GH1-FX5, 8GB DDR5 6000 MT/s",
        "Memorje operative G.Skill Ripjaws V, DDR4, 16 GB,3600MHz, CL16",
        "Set memorie për kompjuter G. Skill Trident Z Neo, DDR4, 128GB, 3600MHz, CL18",
        # No "Memorie" word, but DDR4/5 and a DIMM state both what and which (2026-12-16).
        "G.Skill Flare X5 - DDR5 - kit - 32 GB: 2 x 16 GB - DIMM 288-pin / PC5-48000 - unbuffered",
        "Ramë ADATA Premier DDR5, 16GB 5600MHz, U DIMM, e zezë",
        "Ddr4 KINGSPEC DDR4 8GB Longdimm",
        "Memorie RAM Goodram DDR5 CUDIMM, 16GB, 6400MT/s, pa ftohës",
        # "Non ECC" and on-die ECC are ordinary desktop memory.
        "Memorie RAM Crucial DIMM DDR4, 16GB, 3200MHz, Non ECC",
        "Memorie RAM Silicon Power DDR5 32GB Kit, 4800MHz, DIMM 288-pin, on-die ECC",
    ],
    # Laptop modules: their own category, so desktop RAM's figures stay desktop-only.
    "ram_sodimm": [
        "Ram laptopi Origin Storage 16GB, DDR5 5600MHz, SODIMM",
        "Memorie RAM Kingston ValueRAM, SODIMM, DDR5, 32 GB, 4800 MHz, CL40",
        "Memorie për laptop Lexar SODIMM DDR4, 8GB, 3200MHz, CL22",
        "Module të memories Transcend 32GB DDR5 4800 CL40 SO-DIMM",
        "Memorja Kingston SO-DIMM DDR5, 16GB, 5600MHz, CL46",
    ],
    "gpu": [
        "Kartelë grafike Palit GeForce RTX 4070 Ti SUPER JetStream OC, 16GB GDDR6X, 8448 CUDA, e zezë",
        "Kartë grafike XFX Mercury AMD Radeon RX 9060 XT OC Gaming, 16GB",
        "Kartelë grafike Asrock Challenger RX9070XT 16GB",
        "Kartelë grafike Intel Arc Pro B50, 16GB, Ray Tracing, e zezë",
        "VGA Zotac RTX5060 8GB Twin Edge OC GDDR7",
        "MSI RTX 5060 8G INSPIRE 2X OC 8GB GDDR7 - Graphics card",
        # Data-centre and workstation boards, named by chip alone.
        "Kartelë grafike PNY L40S 48GB GDDR6",
        "Kartelë grafike NVIDIA A2 16GB GDDR6",
        "Kartelë grafike HP T400E, 4GB GDDR6",
        "Kartelë grafike PowerColor R9700S AI PRO 32GB GDDR6, pasive",
    ],
    "nvme_ssd": [
        "SSD Samsung 990 PRO 1TB me Heatsink - M.2 NVMe PCIe 4.0, deri 7450 MB/s, i përshtatshëm për PS5",
        "SSD Samsung 9100 PRO, 1TB, PCIe 5.0 NVMe M.2",
        "Disk Silicon Power P34A60 M.2, 512GB, PCI Express SLC NVMe",
        "Disk SSD HYNIX PC801, 512GB, PCIe 4.0",
        "Dysk SSD SanDisk Green SN3000 500GB M.2 2280 PCI-E x4 Gen4 NVMe (WDS500G4G0E)",
    ],
    "sata_ssd": [
        "SSD Crucial MX500 500GB SATA 2.5\", 7mm (with 9.5mm adapter)",
        "Disk SSD Samsung 870 EVO 1TB, 2.5\", SATA 6 Gbps",
        # "Serial ATA" is SATA; TLC names flash, which a hard drive never has.
        "SSD SanDisk SDSS51100TAB-000G0, 1TB, 2.5\", Serial ATA III, 3D TLC NAND",
        "Disk Kingston A400, 480GB, 2.5\" SATA III TLC",
        # Starts like RAM ("Memorie"), but the SSD word rules RAM out.
        "Memorie SSD Kingston A400 240 GB SATA3 2.5″ – 500/350 MB/s, TLC, 80 TBW",
        "Disk SSD Hiksemi (Hikvision) HS-SSD-E100 128Gb – 2.5″ SATA III, i brendshëm",
    ],
}

# name -> (status, reason fragment)
NOT_PLACED = {
    # The washing machine that sat in the RAM listing. "rpm" is a hard-drive
    # word, but no rule ever places anything on it: it is set aside by its own
    # type word, "Lavatriçe", not as an HDD.
    "Lavatriçe Electrolux 600 SensiCare EWS6307BE, 7kg, 1200rpm, e bardhë":
        (IGNORED, "household part"),
    # Laptop and printer parts from the RAM listing's tail, named by their type.
    "Tastierë laptopi Lenovo 5N21D68281, pjesë origjinale, me layout standard, e zezë":
        (IGNORED, "laptop, printer"),
    "Bateri laptopi CoreParts MBXAC-BA0125, zëvendësuese, e zezë": (IGNORED, "laptop, printer"),
    # "Disk i fortë" is Albanian for hard disk; a 3.5" disk is one too.
    "Disk i fortë serverik Dell YGY9G, 600GB, 2.5\" SAS 15K": (IGNORED, "hard drive"),
    "Disk i brendshëm Seagate IronWolf, 3.5\", 8TB, SATA": (IGNORED, "hard drive"),
    "Kartë SDXC Lexar 800x Blue Series, 256GB, UHS I V30, blu": (IGNORED, "memory card"),
    # "printer" anywhere, with no category claiming the name: a printer part.
    "Set mirëmbajtjeje printeri Lexmark 41X1229, origjinal": (IGNORED, "printer part"),
    "Ngrohës i tonerit për printer HP Fuser Assy, 220V": (IGNORED, "printer part"),
    # Names no type we know: kept for a reviewer, never guessed at.
    "Modul Bluetooth Intel AX201, për laptop": (UNCLASSIFIED, "does not say"),
    # Parts named by their own type; "Modul", "Kit" and "Set" only with the word after.
    "Modul kamere Dell 5MP MIPI, 30fps, i zi": (IGNORED, "household part"),
    "Set menteshash Lenovo për ThinkPad, për ekran laptopi, çelik, argjendtë": (IGNORED, "household part"),
    "Kit fuzeri Kyocera FK-1150 302RV93050, 100000 faqe, për ECOSYS M2135": (IGNORED, "household part"),
    "Panel LCD Dell 14\", Full HD, për laptop": (IGNORED, "household part"),
    "Laptop Lenovo ThinkPad T16 Gen 3 CU9-275HX, 16\", Intel Core Ultra 9, 64GB RAM, i zi":
        (IGNORED, "whole computer"),
    "Kartë WWAN HP Qualcomm 9205 LTE M CAT M1, modul LTE i brendshëm, për laptop HP":
        (IGNORED, "network module"),
    "Kartelë SDXC Card Kioxia Exceria (LNEX1L128GG4), 128GB, Class 10": (IGNORED, "memory card"),
    "Disk golfi Discmania FD1 S-Line, fairway driver, stabilitet 7/4/0/2, blu":
        (IGNORED, "not computer hardware"),
    "Atlete TBS Cerise Havane 1713, lëkurë natyrale, nr 41, kafe": (IGNORED, "not computer hardware"),
    # Called memory, but a RAID key and a transceiver.
    "Modul i memories Intel VROC": (IGNORED, "RAID key"),
    "Modul i memories SFP HP": (IGNORED, "RAID key"),
    "Caddy HDD SSD për laptop CoreParts KIT147, aksesor laptopi, i zi": (IGNORED, "caddy"),
    # A card that takes an SSD is none, though its name has all a SATA SSD needs. An SSD that
    # comes with an adapter, or suits something, is still one: see PLACED.
    "Sata to M.2 SSD Adapter Card Gembird": (IGNORED, "an SSD adapter"),
    "Adapter Card PCIe NVMe SSD Axagon PCEM2-N": (IGNORED, "adapter"),
    "NVMe SSD adapter M.2 PCIe x4": (IGNORED, "an SSD adapter"),
    # Server drives and SSDs: interfaces the app doesn't track.
    "Disk i brendshëm HPE 600GB SAS, 15K rpm, SFF": (IGNORED, "hard drive"),
    "Disk i brendshëm HPE 518022-002, 146GB, 2.5\", SAS": (IGNORED, "SAS"),
    "SSD i brendshëm HPE P26285-B21, 960GB, SAS, TLC": (IGNORED, "SAS"),
    "Disk SSD Transcend GPSD330, 32GB, 2.5\" PATA (IDE)": (IGNORED, "IDE"),
    # "Disk" + rpm / 7.2K / LFF / 3.5'': a hard drive, set aside - never placed.
    "Disk i brendshëm HPE 4TB SATA 6G, 7.2K RPM, LFF": (IGNORED, "hard drive"),
    "Disk Western Digital Blue SATA III (WD5000AZLX), 500 GB, 3.5''": (IGNORED, "hard drive"),
    "Disku WD Black Gaming 4TB, 3.5\", SATA III (WD4006FZBX)": (IGNORED, "hard drive"),
    # Older memory however it is spelt.
    "Ddr3 KINGSPEC DDR3 4GB Sodimm": (IGNORED, "DDR3"),
    "Memorie RAM Renov8 1GB, DDR, 400MHz, 184 pin": (IGNORED, "DDR3"),
    "RAM laptop Renov8 512MB, DDR400, SODIMM 200 pin": (IGNORED, "DDR3"),
    # 2.5" and SATA, no SSD or flash word: this one is a hard drive. Never ruled in.
    "Disk Seagate BarraCuda SATA III, 2.5\", 1TB": (UNCLASSIFIED, "does not say"),
    # 2.5" and SATA, but no SSD word and no rpm: an SSD or a laptop hard drive.
    "Disk Seagate BarraCuda 2TB 2.5\" SATA III (ST2000LM015)": (UNCLASSIFIED, "does not say"),
    "Hard disk i brendshëm Seagate BarraCuda, 24TB, SATA III 7200RPM, i gjelbër":
        (IGNORED, "hard drive"),
    "Disk HDD WD Blue, 2TB, 3.5\" SATA III (WD20EARZ)": (IGNORED, "hard drive"),
    "Kartë memorie SanDisk Extreme PRO SDXC, 128GB, Class 10 UHS I U3 V30":
        (IGNORED, "memory card"),
    "Kabllo PremiumCord HDMI 10 m, e zezë": (IGNORED, "cable"),
    # Says "Kartel Grafike", but not at the start: a holder for one.
    "NZXT H7 Series - GPU bracket kit, Mbajtese per Kartel Grafike": (IGNORED, "bracket"),
    "Mbajtës kartele grafike ASUS ROG Herculx, i rregullueshëm, me ndriçim RGB, i bardhë":
        (IGNORED, "holder"),
    # DDR5 and PCIe 5.0, but a motherboard is neither RAM nor a GPU.
    "Motherboard GIGABYTE X870 AORUS STEALTH ICE, AMD Ryzen 9000, DDR5, PCIe 5.0, e bardhë":
        (IGNORED, "component"),
    "Samsung T7 MU-PC1T0H 1TB USB 3.2, SSD External": (IGNORED, "external"),
    "Disk Icy Box for M.2 NVMe SSD - USB-C 3.1": (IGNORED, "enclosure"),
    # An SSD, but SATA or NVMe? The name doesn't say, so neither.
    "Disk SSD GoodRam PX500 Gen3, 512GB": (UNCLASSIFIED, "doesn't settle which"),
    # Probably an SSD, but the name never says so.
    "Disk Patriot Burst Elite, 2.5 \"- 480GB": (UNCLASSIFIED, "does not say"),
    # Says it is a graphics card, names no GPU: a capture card. Reviewed, not dropped.
    "Kartelë grafike AVerMedia Live Gamer 4K (61GC5730A0AS)": (UNCLASSIFIED, "GPU chip"),
    "Memorie RAM Kingston 8GB DDR3 1600MHz": (IGNORED, "DDR3"),
    # 3200 says DDR4, but nothing says desktop or laptop.
    "Memorie RAM Kingston 16GB, 3200MHz": (UNCLASSIFIED, "doesn't settle which"),
    # DDR4, and still neither: it was assumed to be desktop memory until 2026-12-24.
    "Memorie RAM Crucial DDR4, 16GB, 3200MHz, Non ECC": (UNCLASSIFIED, "doesn't settle which"),
    "Memorie RAM Kingston 16GB, 2400MHz": (UNCLASSIFIED, "DDR4 or DDR5"),
    "Memorie RAM AFOX SO-DIMM, 8GB, DDR3L, 1333MHz": (IGNORED, "DDR3"),
    "Memorie RAM CoreParts MMD8804, 16GB DDR3L 1600MHz ECC": (IGNORED, "DDR3"),
    "Kartë memorje SDHC Intenso 32 GB, Klasa 10": (IGNORED, "memory card"),
    "Kartë e memories Intenso SDHC, 4 GB, 24 x 32 x 2.1 mm": (IGNORED, "memory card"),
    "Memorie Imro MicroSDXC, 128 GB": (IGNORED, "memory card"),
    # "Memory card" is what the shop calls this DDR4 module: not a card, but no
    # form factor either, so it waits for a reviewer (2026-12-18).
    "Kartë memorie HP DDR4, 16 GB, 2933 MHz": (UNCLASSIFIED, "does not say"),
    "Kartë Imro MicroSDHC, 4 GB": (IGNORED, "memory card"),
    "Karta SanDisk Ultra MicroSDXC 128 GB Klasa 10 UHS-I (SDSQUNR-128G-GN6MN)": (IGNORED, "memory card"),
    # Separator variants of a registered module (2026-12-18: seven sat in Desktop RAM).
    "Memorie RAM G.Skill Zeta R5, 64GB DDR5 R-DIMM, 6000MHz, e zezë": (IGNORED, "server memory"),
    # Server and ECC modules are out of scope (decided 2026-12-16), NAS and
    # workstation ECC included.
    "Memorie RAM Lenovo RDIMM, 32GB DDR4, 3200MHz, jeshile": (IGNORED, "server memory"),
    "Memorie serveri HPE SmartMemory DDR4, 64GB, 3200MHz, Registered": (IGNORED, "server memory"),
    "Memorie RAM serveri HPE 32GB, 2Rx8, PC5-6400B-R, Smart Kit": (IGNORED, "server memory"),
    "Memorie RAM Synology, 8GB DDR4 2666MHz ECC UDIMM": (IGNORED, "ECC memory"),
    "Memorie RAM Synology D4ES04-4G, 4GB DDR4 ECC SODIMM": (IGNORED, "ECC memory"),
    "Memorie RAM Patriot DDR4 ECC, 32GB, 3200MHz, e zezë": (IGNORED, "ECC memory"),
    "RAM Memorje Synology D4ER01-16G 16GB ECC për NAS": (IGNORED, "ECC memory"),
    # ... except DDR5, whatever the maker: shops print "ECC" for the on-die ECC all
    # DDR5 has, so a reviewer decides (2026-12-20).
    "Memorie RAM XPG LANCER BLADE RGB, 32GB DDR5, 2x16GB, ECC": (UNCLASSIFIED, "server or ECC"),
    "Modul i memories Patriot Viper Venom, 16GB DDR5, 6000 MHz ECC": (UNCLASSIFIED, "server or ECC"),
    "RAM Memorje GOODRAM IRDM DDR5 8GB 6000MHz CL30 UDIMM 288-pin ECC, e zezë":
        (UNCLASSIFIED, "server or ECC"),
    "RAM Memorje Crucial CT16G56C46S5T, 16GB DDR5 5600MHz SO-DIMM ECC, e zezë":
        (UNCLASSIFIED, "server or ECC"),
    "Memorie RAM Dell 16GB DDR5, 5600 MT/s, UDIMM ECC, 1Rx8": (UNCLASSIFIED, "server or ECC"),
    # No "DDR5", but 5600 MHz says it.
    "RAM Memorje Micron, 16 GB, UDIMM ECC, 5600 MHz, CL46, 1.1 V, e gjelbër":
        (UNCLASSIFIED, "server or ECC"),
    # DDR5 that says it is for servers still goes, by word or by part number.
    "Memorie operative Kingston 32GB, DDR5 ECC Reg, 5600MT/s, CL46, DIMM": (IGNORED, "server memory"),
    "Memorie RAM serveri HPE 32GB DDR5 4800MHz, ECC Registered, Smart Memory":
        (IGNORED, "server memory"),
    "Memorie RAM Kingston KSM56E46BD8KM-32HA, DDR5, 32GB 5600MHz, ECC": (IGNORED, "server memory"),
    # DDR2/DDR3 boards with no chip: display cards of another era.
    "Kartelë grafike Matrox M9120, 512MB DDR2": (IGNORED, "old display card"),
    "Kartë grafike Biostar VA5825RQ82, DDR3, PCI Express, e zezë": (IGNORED, "old display card"),
    "": (UNCLASSIFIED, "no name"),
}


class PlacementTests(unittest.TestCase):
    def test_real_products_land_in_their_category(self) -> None:
        for category, names in PLACED.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(C.classify(name),
                                     classify.Classification(CLASSIFIED, category))

    def test_everything_else_is_never_guessed_in(self) -> None:
        for name, (status, why) in NOT_PLACED.items():
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual(result.status, status, result.reason)
                self.assertIsNone(result.category)
                self.assertIn(why, result.reason)

    def test_unclassified_is_kept_ignored_is_not(self) -> None:
        self.assertTrue(C.classify("Disk SSD GoodRam PX500 Gen3, 512GB").tracked)
        self.assertFalse(C.classify("Kabllo PremiumCord HDMI 10 m, e zezë").tracked)

    def test_rpm_places_nothing(self) -> None:
        # rpm alone never makes anything a hard drive: a washing machine has it.
        for name in ("Lavatriçe Beko 1400rpm", "Ventilator Arctic P12, 1800 rpm",
                     "Mikser Bosch MFQ 1200rpm"):
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertNotEqual(result.status, CLASSIFIED)
                self.assertNotIn("hard drive", result.reason)

    def test_a_disk_with_rpm_is_set_aside_never_placed(self) -> None:
        result = C.classify("Disk Toshiba 7200rpm 2TB")
        self.assertEqual((result.status, result.reason), (IGNORED, "a hard drive"))

    def test_a_dimm_spec_in_a_board_name_is_not_a_module(self) -> None:
        result = C.classify("Pllakë amë ASUS PRIME B650, DDR5, 4x DIMM, AM5")
        self.assertNotEqual(result.status, CLASSIFIED)

    def test_rpm_still_rejects_an_ssd_claim(self) -> None:
        result = C.classify("Disk SSD hibrid Seagate 1TB SATA 5400rpm")
        self.assertEqual(result.status, UNCLASSIFIED)
        self.assertIn("hard drive", result.reason)

    def test_a_claim_is_never_dropped_on_an_incidental_word(self) -> None:
        # Starts like a GPU and mentions a cable: reviewed, not silently ignored.
        result = C.classify("Kartelë grafike MSI RTX 5060 8GB, me kabllo")
        self.assertEqual(result.status, UNCLASSIFIED)

    def test_two_passing_categories_is_unclassified(self) -> None:
        rules = {"classify": {"categories": {
            "nvme_ssd": {"says": ["ssd"], "requires": {"capacity": r"\dTB"}},
            "sata_ssd": {"says": ["ssd"], "requires": {"capacity": r"\dTB"}}}}}
        result = classify.build(rules).classify("SSD 1TB")
        self.assertEqual(result.status, UNCLASSIFIED)
        self.assertIn("more than one", result.reason)

    def test_invisible_characters_and_marks_do_not_matter(self) -> None:
        self.assertEqual(C.classify("Kartelë Grafike ASUS TUF Gaming GeForce RTX® 4080 "
                                    "16GB GDDR6X").category, "gpu")
        self.assertEqual(C.attributes("Kartelë Grafike ASUS TUF Gaming GeForce RTX® 4080 "
                                      "16GB GDDR6X", "gpu").model, "RTX 4080")
        self.assertEqual(C.classify("Kabllo PremiumCord HDMI High Speed ​​+ "
                                    "Ethernet, 2 m").status, IGNORED)


class AttributeTests(unittest.TestCase):
    def test_a_size_right_after_a_comma(self) -> None:
        """Shops leave the space out. The comma parts two facts, unless it is decimal."""
        self.check("Kartelë grafike Zotac GAMING GeForce RTX 5060 Ti Twin Edge OC NVIDIA,16 GB "
                   "GDDR7", "gpu", capacity_gb=16, model="RTX 5060 Ti", interface="GDDR7")
        self.check("Kartelë grafike MSI GeForce RTX 5070,12GB GDDR7", "gpu", capacity_gb=12)
        self.check("Memorie RAM Kingston DDR4,16GB,3200MHz", "ram", capacity_gb=16)
        self.check("Memorie RAM Kingston DDR4 3200,16GB", "ram", capacity_gb=16)
        self.check("Memorie RAM Kingston DDR5 CL36,32GB", "ram", capacity_gb=32)
        self.check("Disk SSD Samsung 990 PRO PCIe 4.0,1TB", "nvme_ssd", capacity_gb=1000)
        self.check('Disk SSD Samsung 870 EVO 2.5",1TB', "sata_ssd", capacity_gb=1000)
        for name, size in (("SSD Micron 1,92 TB NVMe", 1920), ("SSD Micron (1,92TB) NVMe", 1920),
                           ("SSD Micron 2.05 TB NVMe", 2050), ("SSD Micron,1,92TB NVMe", 1920)):
            self.check(name, "nvme_ssd", capacity_gb=size)
        self.check("Disk SSD Micron 1,024GB NVMe", "nvme_ssd", capacity_gb=None)   # not 24

    def check(self, name: str, category: str, **expected) -> None:
        got = C.attributes(name, category)
        for key, value in expected.items():
            with self.subTest(name=name, field=key):
                self.assertEqual(getattr(got, key), value)

    def test_ram(self) -> None:
        self.check("Memorie RAM Kingston FURY Beast, 16GB DDR5 5600MT/s, Kit 2x8GB, e zezë",
                   "ram", brand="Kingston", capacity_gb=16, modules=2, module_gb=8,
                   form_factor="DIMM", interface="DDR5-5600")
        self.check("Moduli i memories PATRIOT VIPER Venom, DDR5, 32GB (2x16GB), 6000MHz, CL30",
                   "ram", brand="Patriot", capacity_gb=32, interface="DDR5-6000 CL30")
        self.check("Memorie RAM G.Skill Trident Z Neo 32GB DDR4-3600, i zi",
                   "ram", brand="G.Skill", capacity_gb=32, interface="DDR4-3600")
        self.check("Ram laptopi Origin Storage 16GB, DDR5 5600MHz, SODIMM",
                   "ram_sodimm", brand="Origin Storage", form_factor="SO-DIMM",
                   capacity_gb=16, interface="DDR5-5600")
        # No size in the name: None, not a guess.
        self.check("Memorie RAM Kingston FURY Renegade DDR4 3200 MHz, CL16, DIMM",
                   "ram", capacity_gb=None, interface="DDR4-3200 CL16")
        self.check("Memorie RAM Corsair DDR5, 64GB KIT 2x32GB, 5600MT/s",
                   "ram", brand="Corsair", capacity_gb=64, modules=2, module_gb=32)

    def test_a_kit_whose_sticks_have_no_gb(self) -> None:
        """Only where the name says "Kit" and the sticks come to the size it gives."""
        kit = "DIMM 32GB DDR5 6000MHz Kingston Fury Beast CL30 EXPO Kit (2x16)"
        self.check(kit, "ram", capacity_gb=32, modules=2, module_gb=16)
        self.check(kit.replace("DIMM", "SO-DIMM"), "ram_sodimm", modules=2, module_gb=16)
        self.check(kit.replace("2x16", "2 x 16"), "ram", modules=2, module_gb=16)
        for name in ("Memorie RAM GoodRam DDR5 32GB (2x16) 6000MHz",               # no "Kit"
                     "DIMM 32GB DDR5 6000MHz Crucial PRO Kit CL36 (2x32)",         # not 32
                     "DIMM DDR5 6000MHz Kingston Fury Beast Kit (2x16)",           # no size
                     "DIMM 32GB DDR5 Kitty CL30 (2x16)"):
            self.check(name, "ram", modules=None, module_gb=None)
        self.check("DIMM 32GB DDR5 6000MHz Crucial PRO Kit CL36 (2x32)", "ram", capacity_gb=32)

    def test_ssd(self) -> None:
        self.check("SSD Kingston NV3 2TB M.2 2280 PCIe 4.0 NVMe – 6000 / 5000 MB/s, 640 TBW",
                   "nvme_ssd", brand="Kingston", capacity_gb=2000, form_factor="M.2 2280",
                   interface="PCIe 4.0")                  # 640 TBW is endurance, not size
        self.check("Disk SSD Kingston Technology 500G NV3 M.2 2280 NVMe",
                   "nvme_ssd", capacity_gb=500, interface="PCIe")
        self.check("Disk SSD Verbatim Vi3000 512GB M.2 2280 PCI-E x4 Gen4 NVMe",
                   "nvme_ssd", interface="PCIe 4.0")
        self.check("Disk SSD Samsung 990 PCIe 4.0x4 NVMe M.2", "nvme_ssd",
                   capacity_gb=None, form_factor="M.2")
        self.check("Memorie SSD Samsung 870 QVO 1TB 2.5\" SATA III", "sata_ssd",
                   brand="Samsung", capacity_gb=1000, form_factor='2.5"', interface="SATA III")

    def test_gpu(self) -> None:
        self.check("Kartelë grafike Palit GeForce RTX 4070 Ti SUPER JetStream OC, 16GB GDDR6X",
                   "gpu", brand="Palit", vendor="NVIDIA", model="RTX 4070 Ti SUPER",
                   capacity_gb=16, interface="GDDR6X")
        self.check("Kartelë grafike Asrock Challenger RX9070XT 16GB", "gpu",
                   brand="ASRock", vendor="AMD", model="RX 9070 XT", capacity_gb=16)
        self.check("Kartelë grafike NVIDIA RTX Pro 5000 Blackwell, 48G", "gpu",
                   brand="NVIDIA", model="RTX Pro 5000", capacity_gb=48)
        self.check("Kartelë grafike Intel Arc Pro B50, 16GB", "gpu",
                   vendor="Intel", model="Arc Pro B50")
        self.check("Kartelë grafike XFX AMD Radeon AI Pro R9700, 32GB GDDR6", "gpu",
                   brand="XFX", model="Radeon AI Pro R9700")
        self.check("Kartelë grafike Zotac GeForce GT 710 2GB DDR3", "gpu",
                   model="GT 710", interface="DDR3")
        self.check("Kartelë grafike PNY L40S 48GB GDDR6", "gpu",
                   brand="PNY", vendor="NVIDIA", model="L40S", capacity_gb=48)
        self.check("Kartelë grafike HP T400E, 4GB GDDR6", "gpu", vendor="NVIDIA", model="T400E")
        self.check("Kartelë grafike PowerColor R9700S AI PRO 32GB GDDR6, pasive", "gpu",
                   vendor="AMD", model="Radeon AI Pro R9700S")


class RulesTests(unittest.TestCase):
    def test_shipped_rules_compile(self) -> None:
        self.assertEqual({c.name for c in C.categories}, set(CATEGORIES))

    def test_unknown_category_is_an_error(self) -> None:
        rules = {"classify": {"categories": {"hdd": {"says": ["x"], "requires": {"y": "y"}}}}}
        with self.assertRaisesRegex(classify.ClassifyRulesError, "not one of"):
            classify.build(rules, set(CATEGORIES))

    def test_a_category_needs_evidence(self) -> None:
        for spec, msg in (({"says": [], "requires": {"y": "y"}}, "says"),
                          ({"says": ["x"]}, "requires"),
                          ({"says": ["("], "requires": {"y": "y"}}, "bad regex")):
            with self.subTest(msg=msg), self.assertRaisesRegex(classify.ClassifyRulesError, msg):
                classify.build({"classify": {"categories": {"gpu": spec}}})

    def test_broken_override_falls_back_to_shipped_rules(self) -> None:
        folder = scrape.user_rules_dir()
        folder.mkdir(parents=True, exist_ok=True)
        override = folder / "gjirafa50.json"
        override.write_text(json.dumps({"classify": {"categories": {
            "gpu": {"says": ["("]}}}}), encoding="utf-8")
        try:
            with self.assertLogs("nandtrack", "ERROR"):
                rules = scrape.load_rules("gjirafa50")
            self.assertNotIn("_override", rules)
            self.assertEqual(classify.build(rules).classify(PLACED["gpu"][0]).category, "gpu")
        finally:
            override.unlink()


class SharedRulesTests(unittest.TestCase):
    """What names mean is the same at every shop: classify.json, plus a shop's
    own classify_extra."""

    def test_shops_are_the_rules_files_with_listings(self) -> None:
        self.assertEqual(scrape.shops()[0], scrape.Shop("gjirafa50", "Gjirafa50"))
        self.assertNotIn("classify", [s.key for s in scrape.shops()])

    def test_extra_adds_to_the_shared_rules(self) -> None:
        shared = {"brands": ["A"], "categories": {"gpu": {"says": ["x"], "requires": {"r": "1"}}}}
        out = scrape._extend(shared, {"brands": ["B"],
                                      "categories": {"gpu": {"says": ["y"]}}})
        self.assertEqual((out["brands"], out["categories"]["gpu"]["says"]), (["A", "B"], ["x", "y"]))
        self.assertEqual(out["categories"]["gpu"]["requires"], {"r": "1"})
        self.assertEqual(shared["brands"], ["A"])

    def test_your_own_classify_file_applies_and_a_broken_one_is_ignored(self) -> None:
        folder = scrape.user_rules_dir()
        folder.mkdir(parents=True, exist_ok=True)
        mine = folder / "classify.json"
        self.addCleanup(lambda: mine.unlink(missing_ok=True))
        mine.write_text(json.dumps({"brands": ["Only"]}), encoding="utf-8")
        self.assertEqual(scrape.load_rules("gjirafa50")["classify"]["brands"], ["Only"])
        mine.write_text(json.dumps({"categories": {"gpu": {"says": ["("]}}}), encoding="utf-8")
        with self.assertLogs("nandtrack", "ERROR"):
            rules = scrape.load_rules("gjirafa50")
        self.assertEqual(rules["classify"], RULES["classify"])


class SampleTests(unittest.TestCase):
    """Every listing tile saved on 2026-12-15. A rule change that moves these
    numbers should be a deliberate one: update them with the reason."""

    maxDiff = None

    def test_saved_listings(self) -> None:
        pages = {"gpu": sorted(SAMPLES.glob("discovery/gpu-all-p*.html")),
                 "ram": [SAMPLES / "discovery" / "ram-p1.html"],
                 "disk": sorted(SAMPLES.glob("listing-p*.html"))
                 + sorted(SAMPLES.glob("discovery/disk-*-p1.html"))}
        if not all(p.exists() for ps in pages.values() for p in ps) or len(pages["gpu"]) < 26:
            self.skipTest(f"listing samples not found under {SAMPLES}")
        seen = {}
        for feed, paths in pages.items():
            for path in paths:
                listing = scrape.parse_listing(path.read_bytes(), RULES, path.name)
                self.assertTrue(listing.ok, path.name)
                for tile in listing.tiles:
                    seen.setdefault(tile.id, (feed, tile.name))
        tally = Counter()
        for feed, name in seen.values():
            result = C.classify(name)
            tally[(feed, result.status, result.category)] += 1
            if result.category and result.category not in {"gpu": {"gpu"}, "ram": {"ram", "ram_sodimm"}}.get(
                    feed, {result.category}):
                self.fail(f"{name!r} from the {feed} listing classified as {result.category}")
            if feed == "disk" and result.status == CLASSIFIED:
                self.assertNotRegex(name.lower(), r"\bhdd\b|hard ?disk", name)
        self.assertEqual(dict(tally), {
            # +4 GPUs: data-centre boards (A2, L40S, T400E, R9700S AI PRO).
            # 5 DDR2/DDR3 Matrox and Biostar boards are old display cards; the
            # AVerMedia capture card waits for review.
            ("gpu", CLASSIFIED, "gpu"): 505, ("gpu", IGNORED, None): 58,
            ("gpu", UNCLASSIFIED, None): 1,
            # The SO-DIMM is laptop RAM; the Viper Venom ECC module awaits review.
            # So does "G.Skill, 32GB (2 x 16GB), DDR5, 6000MHz", which says neither form.
            ("ram", CLASSIFIED, "ram"): 16, ("ram", CLASSIFIED, "ram_sodimm"): 1,
            ("ram", IGNORED, None): 4,                           # + the washing machine
            ("ram", UNCLASSIFIED, None): 2,
            ("disk", CLASSIFIED, "nvme_ssd"): 25, ("disk", CLASSIFIED, "sata_ssd"): 10,
            ("disk", IGNORED, None): 13, ("disk", UNCLASSIFIED, None): 4,
        })


if __name__ == "__main__":
    unittest.main()


class SeparatorTests(unittest.TestCase):
    """A space, hyphen or unicode hyphen must not change what a name is
    (2026-12-18: 41 'SO DIMM' laptop modules had landed in Desktop RAM)."""

    def test_every_so_dimm_spelling_is_a_laptop_module(self) -> None:
        for so in ("SO-DIMM", "SO DIMM", "SODIMM", "SO\u2011DIMM", "SO\u2010DIMM", "CSODIMM"):
            name = f"Memorie RAM Crucial 16GB DDR5 5600MHz, {so}"
            with self.subTest(so=so):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "ram_sodimm"))
                self.assertEqual(C.attributes(name, "ram_sodimm").form_factor, "SO-DIMM")

    def test_a_notebook_module_is_a_so_dimm_too(self) -> None:
        name = "Memorie RAM notebook Kingston FURY Impact, 32GB DDR5, 5600MHz, e zezë"
        self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "ram_sodimm"))
        self.assertEqual(C.attributes(name, "ram_sodimm").form_factor, "SO-DIMM")

    def test_every_dimm_spec_spelling_places_desktop_memory(self) -> None:
        for dimm in ("DIMM", "UDIMM", "U DIMM", "U-DIMM", "CUDIMM", "Long DIMM", "Longdimm"):
            name = f"Kingston FURY Beast - DDR5 - 16 GB - {dimm} 288-pin"
            with self.subTest(dimm=dimm):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "ram"))

    def test_every_registered_spelling_is_server_memory(self) -> None:
        for r in ("RDIMM", "R-DIMM", "LRDIMM", "LR-DIMM", "Registered"):
            name = f"Memorie RAM G.Skill Zeta R5, 64GB DDR5 {r}, 6000MHz"
            with self.subTest(r=r):
                result = C.classify(name)
                self.assertEqual((result.status, result.reason), (IGNORED, "server memory"))

    def test_unicode_hyphens_read_as_hyphens(self) -> None:
        for dash in "\u2010\u2011\u2012\u2212":
            self.assertEqual(classify.normalise(f"SO{dash}DIMM"), "SO-DIMM")
        self.assertEqual(classify.normalise("SO\u00adDIMM"), "SODIMM")      # soft hyphen


class SpeedGenerationTests(unittest.TestCase):
    """A speed names the generation when the name doesn't (1600 DDR3, 2666/3200/3600
    DDR4, 5600+ DDR5) - and never decides desktop or laptop (2026-12-18). 2666 since
    2026-12-22: DDR5 has no such grade."""

    def test_speed_gives_the_generation_with_a_stated_form(self) -> None:
        for name, category, spec in (
                ("Memorie RAM Kingston 16GB, DIMM, 3200MHz", "ram", "DDR4-3200"),
                ("Memorie RAM desktop Kingston 16GB 5600MHz", "ram", "DDR5-5600"),
                ("Memorie operative Patriot Signature Line CORE për laptop, 16GB, 5600 MT/s",
                 "ram_sodimm", "DDR5-5600"),
                ("Memorie RAM Kingston 16GB, SO DIMM, 3600MHz", "ram_sodimm", "DDR4-3600"),
                # Foleja, 2026-12-18: the name had only the speed for its generation.
                ("RAM memorje Teamgroup Team Elite 8GB 2666MHz SODIMM", "ram_sodimm",
                 "DDR4-2666"),
                ("Memorie RAM Kingston 16GB, DIMM, 2666 MHz", "ram", "DDR4-2666")):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, category))
                self.assertEqual(C.attributes(name, category).interface, spec)

    def test_speed_never_makes_it_desktop(self) -> None:
        for name in ("Memorie RAM Kingston ValueRAM, 16GB, 3200 MHz, e zezë",
                     # A 288-pin desktop DIMM by its page; the name says neither.
                     "RAM Memorje Innovation IT 2666 16GB CL19-19-19 1.20V LD 8-Chip"):
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual(result.status, UNCLASSIFIED)
                self.assertIn("doesn't settle which", result.reason)

    def test_1600_is_older_memory(self) -> None:
        result = C.classify("Memorie operative Dell P4T2F, 4GB, DIMM, 1600MHz")
        self.assertEqual((result.status, result.reason), (IGNORED, "older (DDR3 or earlier) memory"))

    def test_other_speeds_imply_nothing(self) -> None:
        # 2400 and 4800 can be either of two generations: still for a reviewer.
        for name in ("Memorie RAM Lenovo 8GB, DIMM, 2400MHz", "Memorie Samsung DIMM 4800MHz 16GB"):
            with self.subTest(name=name):
                self.assertIn("names no DDR4 or DDR5", C.classify(name).reason)

    def test_a_named_ddr_wins_over_speed(self) -> None:
        name = "Memorie RAM Kingston 16GB DDR4, 1600MHz, DIMM"   # unlikely, but DDR4 is said
        self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "ram"))


class NvmeInModelCodeTests(unittest.TestCase):
    def test_nvme_inside_a_model_code(self) -> None:
        name = "SSD Gigabyte G3NVME512G, M.2, 512GB"
        self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "nvme_ssd"))
        self.assertEqual(C.attributes(name, "nvme_ssd").interface, "PCIe")


class SataCeilingTests(unittest.TestCase):
    """SATA III tops out near 600 MB/s, so an SSD quoting more is NVMe - unless it
    is SAS, which passes 600 MB/s too and is set aside first (2026-12-22)."""

    def test_a_speed_past_sata_is_nvme(self) -> None:
        # Real Foleja names: no NVMe or PCIe in them, only the speed.
        for name in ("SSD Western Digital Blue SN5000, 2 TB, M.2, 5150 MB/s",
                     "SSD Lexar NM620, 1 TB, M.2, 3300 MB/s",
                     "SSD Intenso 3835460, 1 TB, M.2, 2100 MB/s",
                     "SSD Kingston KC3000, 2.05 TB, M.2, 7000 MB/s",
                     "SSD Samsung 990 PRO, 2 TB, M.2, 7,450 MB/s",
                     "SSD Foo, 1 TB, M.2, 601MB/s"):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, "nvme_ssd"))

    def test_a_speed_sata_can_reach_settles_nothing(self) -> None:
        for name in ('SSD Samsung 870 EVO, 4 TB, 2.5", 560 MB/s, 6 Gbit/s, e zezë',
                     "SSD Foo, 1 TB, M.2, 600 MB/s",
                     'SSD Foo, 1 TB, 2.5", 6 Gb/s'):              # a line rate, not a speed
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual(result.status, UNCLASSIFIED)
                self.assertIn("doesn't settle which", result.reason)

    def test_sata_and_a_speed_past_it_is_for_a_reviewer(self) -> None:
        result = C.classify('SSD Foo SATA III, 1 TB, 2.5", 1050 MB/s')
        self.assertEqual(result.status, UNCLASSIFIED)
        self.assertIn("a speed above SATA's 600 MB/s", result.reason)

    def test_sas_is_set_aside_before_the_speed_is_asked(self) -> None:
        for name in ('SSD Samsung PM1653, 1.92 TB, 2.5", 4200 MB/s, 24 Gbit/s',
                     'SSD i brendshëm KIOXIA PM7-V, 1.6TB, 2.5", SAS4 22.5Gb/s, SED, argjendtë',
                     'Disk SSD Foo, 960GB, 2.5", 1100 MB/s, 12 Gbit/s',
                     'SSD Samsung PM1643a, 3.84 TB, 2.5"'):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name).status, IGNORED)

    def test_an_external_drive_stays_out(self) -> None:
        result = C.classify("SSD i jashtëm Samsung T7, 1 TB, USB 3.2, 1050 MB/s")
        self.assertEqual(result.status, IGNORED)


class ServerPartNumberTests(unittest.TestCase):
    """Server and workstation modules known by part number, not by a word in
    the name (2026-12-18): set aside like other server memory."""

    def test_server_part_numbers_are_set_aside(self) -> None:
        for name in (
                "Memorie RAM Kingston KSM56R46BD8PMI-32HAI, 32GB, DDR5, 5600MT/s",
                "Memorie RAM Kingston KSM48E40BS8KI-16HA, 16GB DDR5, 4800MHz",
                "Memorie RAM G.Skill T5 Neo, DDR5 192GB, 6400MHz CL32, e zezë",
                "Memorie RAM G.Skill Zeta R5, DDR5 192GB 6000MHz, kit 4x48GB, AMD EXPO, e zezë",
                "Memorie RAM G.SKILL F5-6000R3036G16GQ4-G5N, 64GB DDR5, 6000 MT/s, EXPO",
                "Memorie RAM Samsung M393A2K40DB3-CWE, 16GB, DDR4, e gjelbër",
                "Memorie RAM Samsung M321R8GA0EB2-CCP",
                "Memorie RAM Samsung M386AAG40AM3-CWE, 128GB DDR4, 3200 MHz",
                "Memorie RAM Micron MTC20F2085S1RC64BD2R, 32GB DDR5, 6400MHz",
                "Memorie RAM HPE P43019-B21, DDR4, 16GB, 3200MHz"):
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual((result.status, result.reason), (IGNORED, "server memory"))

    def test_desktop_and_laptop_part_numbers_are_not(self) -> None:
        for name, category in (
                ("Memorie RAM Micron MTA4ATF51264AZ-3G2J1, DIMM DDR4, 4GB 3200MHz, CL22", "ram"),
                ("Memorie RAM laptopi SK Hynix HMA81GS6AFR8N UH, 8GB, DDR4 2133MHz", "ram_sodimm"),
                ("Memorie RAM G.Skill Trident Z5 Neo RGB, DDR5, 32 GB, 6000MHz, CL30", "ram"),
                ("Memorie RAM G.Skill Flare X5 F5-6000J3038F8GH1-FX5, 8GB DDR5 6000 MT/s", "ram")):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, category))


class DatacentreDriveTests(unittest.TestCase):
    """Datacentre drives are out of scope (2026-12-19), like server memory.
    NAS drives for home and small offices are not datacentre drives."""

    def test_datacentre_drives_are_set_aside(self) -> None:
        for name in (
                "SSD Sandisk Ultrastar DC SN655, 3.84TB, NVMe PCIe Gen4, U.3",
                "SSD Western Digital Ultrastar SN150, 3.2 TB, 3000 MB/s, e zezë",
                "SSD Kioxia CD8-R 3.84TB, NVMe PCIe 4.0 x4, 2.5\", 7200/3800 MB/s, argjendtë",
                "SSD i brendshëm KIOXIA CD8P-V 3.2TB, 2.5\", PCIe 5.0 NVMe, argjendtë",
                "SSD i brendshëm Kioxia CM7-V 3.2TB, 2.5\", NVMe PCIe 5.0",
                "SSD interne Micron 7500 PRO, 1.92TB, U.3 NVMe PCIe 4.0, e zezë",
                "SSD Micron 7600 PRO 1.92TB NVMe U.2 PCIe 5.0 2.5\" 15mm, e zezë",
                "SSD Micron 5400 PRO 1.92TB SATA 2.5\" (7mm) Non-SED, Tray",
                "SSD Solidigm D3-S4520, 1.92TB, 2.5\" SATA III, argjend",
                "SSD Samsung PM893, 1.92 TB, 2.5\", 550 MB/s, 6 Gbit/s",
                "SSD Samsung MZ7L3960HCJR-00A07, 960 GB, 2.5\", 550 MB/s",
                "SSD Samsung PM9A3, 3.84 TB, 2.5\", 6900 MB/s",
                "SSD i brendshëm Samsung PM9D3a 960GB, PCIe 5.0 NVMe, 2.5\", e zezë",
                "Disk SSD Samsung PM883, 480GB, SATA III, 550MB/s, i zi",
                "SSD Kingston DC600M 480GB, 2.5\", 560 MB/s",
                "SSD Kingston DC3000ME 7.68TB U.2 PCIe 5.0, për servera",
                "SSD Seagate Exos 1.92TB, SATA III",
                "SSD HPE 960GB SATA 6G, 2.5\" SFF, Read Intensive, Hot-Plug, e zezë",
                "SSD interne Hewlett Packard Enterprise 960GB SATA 6G 3.5\" LFF, Read Intensive",
                "Disk SSD Dell 345-BGSY, 960 GB, 2.5\", SATA 6 Gbit/s",
                "SSD Lenovo ThinkSystem 1.92TB, 2.5\", SATA 6Gb/s, Hot-Swap, e zezë/argjendtë",
                "SSD i brendshëm Lenovo 4XB7A90874, 960GB, 2.5\" SATA III"):
            with self.subTest(name=name):
                result = C.classify(name)
                self.assertEqual((result.status, result.reason), (IGNORED, "a datacentre drive"))

    def test_nas_and_pc_drives_are_not(self) -> None:
        for name, category in (
                ("SSD disk SanDisk WD Red SN700 WDS400T1R0C 4TB M.2 2280 NVMe PCIe 3.0", "nvme_ssd"),
                ("SSD WD Red SA500, 2TB, 2.5\", SATA III, për server NAS", "sata_ssd"),
                ("SSD Seagate IronWolf 125, 1TB, 2.5\", SATA III, për NAS", "sata_ssd"),
                ("SSD M.2 Synology SNV5420-800G, NVMe, 800GB, 2280", "nvme_ssd"),
                ("SSD M.2 Gigabyte AORUS Gen4 7300, 1TB, PCIe 4.0 NVMe, 7300/6000 MB/s", "nvme_ssd"),
                ("SSD M.2 Dell PM9A1, 1TB, NVMe, jeshile", "nvme_ssd"),
                ("Disk SSD Dell 400-AHIG, 512GB, 2.5\", SATA, Class 20", "sata_ssd"),
                ("SSD i brendshëm Dell Micron 2300, 1TB, M.2 2280 NVMe PCIe 3.0 x4, jeshil", "nvme_ssd"),
                ("SSD Solidigm P44 Pro, 1TB, M.2 NVMe PCIe 4.0", "nvme_ssd"),
                ("SSD Kioxia Toshiba BG4, 256GB, M.2 2242 NVMe, blu", "nvme_ssd"),
                ("SSD M.2 KIOXIA EXCERIA PLUS G4 LVD10Z002TG8, 2TB, PCIe 5.0 NVMe 2280", "nvme_ssd"),
                ("SSD Lenovo ThinkPad, 512GB, M.2 PCIe NVMe", "nvme_ssd"),
                ("SSD HP 480GB, 2.5\", SATA III", "sata_ssd")):
            with self.subTest(name=name):
                self.assertEqual(C.classify(name), classify.Classification(CLASSIFIED, category))
