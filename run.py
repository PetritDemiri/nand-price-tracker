"""NANDTrack launcher. Run `python run.py`, or build an .exe with build_exe.bat."""

import sys


def _report_failed_start() -> None:
    """The app could not even be loaded: no log, no Qt. Started by Windows there
    is no console either, so write the error to the log file and say so on screen
    with nothing but the standard library."""
    import os
    import traceback
    from datetime import datetime
    text = traceback.format_exc()
    where = os.environ.get("NANDTRACK_HOME") or os.path.join(
        os.environ.get("APPDATA") or os.path.expanduser("~"), "NANDTrack")
    try:
        os.makedirs(where, exist_ok=True)
        with open(os.path.join(where, "nandtrack.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},000 CRITICAL run: NANDTrack could "
                    f"not be loaded ({' '.join(sys.argv[1:]) or 'no arguments'})\n{text}")
    except OSError:
        pass
    if sys.stderr is not None:
        sys.stderr.write(text)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, "NANDTrack could not start, so it is not collecting prices.\n\n"
            f"{text.strip().splitlines()[-1]}\n\nThe details are in nandtrack.log in\n{where}",
            "NANDTrack", 0x10)                          # MB_ICONERROR


if __name__ == "__main__":
    try:
        from nandtrack.app import main
    except Exception:                                   # noqa: BLE001
        _report_failed_start()
        sys.exit(1)
    sys.exit(main())
