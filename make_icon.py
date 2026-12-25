"""Write nandtrack.ico so the built .exe has a proper Windows icon.

Run automatically by build_exe.bat; needs PySide6, which you already have. The drawing
is nandtrack/ui/icon.py, the same one the window and the tray use.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from nandtrack.ui.icon import SIZES, ico


def main() -> int:
    QGuiApplication(sys.argv)
    target = Path(__file__).with_name("nandtrack.ico")
    target.write_bytes(ico())
    print(f"wrote {target} with {len(SIZES)} sizes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
