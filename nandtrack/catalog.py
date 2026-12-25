"""The app's categories, and the products older versions used to ship.

Products are no longer shipped: they are discovered from what a shop actually
lists. Until v1.2 this file carried 29 products with modelled EU baselines;
none was sold where the app looks, so none could ever have a real price. They
are kept in existing databases as `retired` rows (see Database._retire_builtins)
and listed here only so that migration can find them.
"""

from __future__ import annotations

from typing import Dict, FrozenSet

CATEGORIES: Dict[str, dict] = {
    "ram": {"label": "Desktop RAM", "blurb": "DDR4 and DDR5 DIMMs", "colour": "#F2994A"},
    # Laptop modules are their own category so desktop RAM's figures stay desktop-only.
    "ram_sodimm": {"label": "Laptop RAM", "blurb": "DDR4 and DDR5 SO-DIMMs", "colour": "#E8C547"},
    "gpu": {"label": "Graphics cards", "blurb": "Gaming and workstation cards, up to GDDR7", "colour": "#B47DE8"},
    "sata_ssd": {"label": "SATA SSDs", "blurb": "2.5-inch, M.2 and mSATA drives", "colour": "#4EA8FF"},
    "nvme_ssd": {"label": "NVMe SSDs", "blurb": "PCIe 3.0, 4.0 and 5.0 drives", "colour": "#3ECFB0"},
}

CATEGORY_ORDER = ["ram", "ram_sodimm", "gpu", "sata_ssd", "nvme_ssd"]

# Frozen: the SKUs v1.2 and earlier shipped. Never add to this.
RETIRED_SKUS: FrozenSet[str] = frozenset({
    "ram-ddr5-32-6000c30", "ram-ddr5-32-6400c32", "ram-ddr5-64-6000c30",
    "ram-ddr5-16-5600c36", "ram-ddr5-so-32-5600", "ram-ddr4-32-3200c16",
    "ram-ddr4-16-3600c18",
    "gpu-rtx5090", "gpu-rtx5080", "gpu-rtx5070ti", "gpu-rtx5070", "gpu-rtx5060ti16",
    "gpu-rx9070xt", "gpu-rx9060xt16", "gpu-arcb580",
    "sata-870evo-1tb", "sata-870evo-2tb", "sata-870qvo-4tb", "sata-mx500-1tb",
    "sata-wdblue-2tb", "sata-a400-480gb",
    "nvme-sn850x-1tb", "nvme-sn850x-2tb", "nvme-990pro-2tb", "nvme-990pro-4tb",
    "nvme-t700-2tb", "nvme-p3plus-1tb", "nvme-kc3000-1tb", "nvme-firecuda530-4tb",
})
