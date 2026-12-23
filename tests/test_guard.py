"""The guard that keeps every test away from your real data and registry.

Each attempt runs in a process of its own, on a decoy folder the guard is told is
real. The few aimed at the real places could do no harm even with the guard
broken: they name a file that does not exist, or only open a key.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import HOME, guard

HERE = str(Path(__file__).resolve().parent)
NOWHERE = "guard-test-there-is-no-such-file"


class GuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(dir=HOME))
        self.decoy = self.base / "NANDTrack"
        self.decoy.mkdir()
        self.file = self.decoy / "prices.db"
        self.file.write_bytes(b"precious")
        self.other = self.base / "elsewhere"
        self.other.mkdir()

    def attempt(self, code: str, env=None) -> subprocess.CompletedProcess:
        """Run `code` under a guard, inside a try that swallows everything."""
        body = "\n    ".join(code.strip().splitlines())
        script = (f"import sys; sys.path.insert(0, {HERE!r})\n"
                  "import os, pathlib, shutil, sqlite3, subprocess, guard\n"
                  f"d, f, o = {str(self.decoy)!r}, {str(self.file)!r}, {str(self.other)!r}\n"
                  "guard.arm(also=[d])\n"
                  f"try:\n    {body}\nexcept BaseException as e:\n    print('error', e)\n"
                  "print('went on')")
        return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60,
                              env={**os.environ, **(env or {})})

    def assertStopped(self, code: str, **kw) -> None:
        ran = self.attempt(code, **kw)
        self.assertEqual(ran.returncode, guard.EXIT_CODE, (code, ran.stdout, ran.stderr[-400:]))
        self.assertNotIn("went on", ran.stdout)
        self.assertIn("THE TEST RUN WAS STOPPED", ran.stderr)
        self.assertEqual(self.file.read_bytes(), b"precious")

    def test_nothing_in_a_real_folder_can_be_removed_or_written(self) -> None:
        for code in ("os.remove(f)", "pathlib.Path(f).unlink()", "os.unlink(f.upper())",
                     "shutil.rmtree(d)", "shutil.rmtree(os.path.dirname(d), ignore_errors=True)",
                     "os.rename(os.path.dirname(d), os.path.dirname(d) + '-moved')",
                     "os.replace(f, o + '/x')", "os.replace(o, d)",
                     "open(f, 'w')", "open(f, 'r+b')", "open(d + '/new.txt', 'x')",
                     "os.open(f, os.O_WRONLY)", "os.mkdir(d + '/sub')", "os.rmdir(d)",
                     "sqlite3.connect(f)", "sqlite3.connect('file:' + f + '?mode=ro', uri=True)",
                     "sqlite3.connect(pathlib.Path(f).as_uri(), uri=True)",
                     "os.chdir(d); os.remove('prices.db')",
                     "os.remove('\\\\\\\\?\\\\' + f)" if os.name == "nt" else "os.remove(f)"):
            with self.subTest(code):
                self.assertStopped(code)

    @unittest.skipUnless(os.name == "nt", "junctions are Windows'")
    def test_nor_through_a_junction(self) -> None:
        import _winapi
        link = self.other / "looks-harmless"
        _winapi.CreateJunction(str(self.decoy), str(link))
        self.addCleanup(os.rmdir, link)
        self.assertStopped(f"os.remove({str(link / 'prices.db')!r})")

    def test_elsewhere_everything_works(self) -> None:
        ran = self.attempt("p = o + '/x'; open(p, 'w').close(); os.remove(p); os.rmdir(o)\n"
                           "print(open(f).read(), os.listdir(d))\nsqlite3.connect(':memory:')")
        self.assertEqual((ran.returncode, ran.stdout.split()),
                         (0, ["precious", "['prices.db']", "went", "on"]), ran.stderr)

    @unittest.skipUnless(os.name == "nt", "the registry is Windows'")
    def test_no_registry_key_but_the_tests_own(self) -> None:
        run = r"Software\Microsoft\Windows\CurrentVersion\Run"
        for code in (f"winreg.OpenKey(winreg.HKEY_CURRENT_USER, {run!r}, 0, winreg.KEY_SET_VALUE)",
                     f"winreg.CreateKey(winreg.HKEY_CURRENT_USER, {run!r})",
                     "winreg.DeleteKey(winreg.HKEY_CURRENT_USER, "
                     f"{'Software' + chr(92) + NOWHERE!r})",
                     "winreg.CreateKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software'), "
                     "'Microsoft')"):
            with self.subTest(code):
                self.assertStopped("import winreg\n" + code)
        ran = self.attempt(f"import winreg\nwinreg.OpenKey(winreg.HKEY_CURRENT_USER, {run!r})")
        self.assertEqual(ran.returncode, 0, ran.stderr)            # reading is no harm

    def test_no_program_is_started_on_real_data(self) -> None:
        start = "subprocess.run([sys.executable, '-c', 'pass'])"
        self.assertEqual(self.attempt(start).returncode, 0)
        self.assertStopped("del os.environ['NANDTRACK_HOME']\n" + start)
        self.assertStopped(start, env={"NANDTRACK_HOME": str(self.decoy)})
        self.assertStopped("os.environ['NANDTRACK_RUN_KEY'] = 'Software' + chr(92) + 'Microsoft'\n"
                           + start)
        self.assertStopped("del os.environ['NANDTRACK_APPROVED_KEY']\n" + start)

    def test_your_own_folder_is_one_of_them(self) -> None:
        """Whatever the environment says it is."""
        real = guard.real_folders()
        self.assertTrue(real)
        for folder in real:
            self.assertTrue(guard.is_real(folder) and guard.is_real(Path(folder) / "prices.db"))
            self.assertStopped(f"os.remove({str(Path(folder) / NOWHERE)!r})")
            self.assertStopped(f"os.remove({str(Path(folder) / NOWHERE)!r})",
                               env={"APPDATA": str(self.other)})
        self.assertFalse(guard.is_real(HOME))

    def test_the_run_starts_only_with_a_folder_of_its_own(self) -> None:
        code = "import tests; print('loaded')"
        root = str(Path(HERE).parent)
        ran = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
        self.assertIn("loaded", ran.stdout)
        ran = subprocess.run([sys.executable, "-c", "from nandtrack import paths; import pathlib; "
                              f"paths.data_dir = lambda: pathlib.Path({str(self.other)!r}); "
                              + code], cwd=root, capture_output=True, text=True)
        self.assertNotIn("loaded", ran.stdout)
        self.assertIn("no test may run", ran.stderr)


if __name__ == "__main__":
    unittest.main()
