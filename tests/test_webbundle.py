"""Tests for the encrypted web UI bundle, packaging hardening and window loading."""
from __future__ import annotations

import atexit
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_TEST_HOME = tempfile.mkdtemp(prefix="gl-webbundle-tests-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["LOCALAPPDATA"] = _TEST_HOME
os.environ["APPDATA"] = _TEST_HOME

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gamelibrary as core  # noqa: E402
import gamelibrary_app as app  # noqa: E402
import webbundle  # noqa: E402


class FakeWebview:
    """Minimal stand-in for the pywebview module."""

    def __init__(self):
        self.settings = {}
        self.args = None
        self.kwargs = None
        self.start_kwargs = None
        self.api = None
        self.window = SimpleNamespace()

    def create_window(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.api = kwargs.get("js_api")
        return self.window

    def start(self, **kwargs):
        self.start_kwargs = kwargs


class BundleCryptoTests(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip_and_plaintext_hidden(self):
        html = "<!doctype html><html><body><h1>Game Library secret marker ✓</h1></body></html>"
        data = webbundle.encrypt_html(html)
        self.assertTrue(data.startswith(b"GLWB1"))
        self.assertNotIn(b"Game Library secret marker", data)
        self.assertNotIn(b"<html>", data)
        self.assertEqual(webbundle.decrypt_bundle(data), html)
        # random nonce every time -> different ciphertext, same plaintext
        data2 = webbundle.encrypt_html(html)
        self.assertNotEqual(data, data2)
        self.assertEqual(webbundle.decrypt_bundle(data2), html)
        # a fixed nonce is deterministic and must be 16 bytes
        nonce = bytes(range(16))
        self.assertEqual(webbundle.encrypt_html(html, nonce=nonce),
                         webbundle.encrypt_html(html, nonce=nonce))
        with self.assertRaises(ValueError):
            webbundle.encrypt_html(html, nonce=b"short")

    def test_corrupt_truncated_and_tampered_bundles_are_rejected(self):
        data = webbundle.encrypt_html("<html>hello</html>")
        hdr = len(webbundle._MAGIC) + webbundle._NONCE_LEN + webbundle._TAG_LEN
        bad_cases = [
            b"",
            b"short",
            b"NOTMAGIC" + data[8:],
            data[:-1],
            data[:20],
            data + b"\x00",
            data[:8] + bytes(16) + data[24:],               # wrong nonce
            data[:24] + bytes(8) + data[32:],               # wrong integrity tag
            data[:hdr] + b"\x00" * (len(data) - hdr),        # zeroed ciphertext
        ]
        for blob in bad_cases:
            with self.assertRaises(webbundle.BundleError, msg=repr(blob[:24])):
                webbundle.decrypt_bundle(blob)
        flipped = bytearray(data)
        flipped[-5] ^= 0x01
        with self.assertRaises(webbundle.BundleError):
            webbundle.decrypt_bundle(bytes(flipped))
        with self.assertRaises(webbundle.BundleError):
            webbundle.decrypt_bundle("not bytes")  # type: ignore[arg-type]

    def test_bundles_are_not_interchangeable_with_payloadsync_format(self):
        # Game Library uses its own magic and key material.
        data = webbundle.encrypt_html("<html>hello</html>")
        self.assertFalse(data.startswith(b"PSWB1"))
        with self.assertRaises(webbundle.BundleError):
            webbundle.decrypt_bundle(b"PSWB1\x00\x00\x00" + data[8:])

    def test_load_bundle_html_returns_none_for_missing_or_damaged_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self.assertIsNone(webbundle.load_bundle_html(tmp / "missing.bin"))
            corrupt = tmp / "bad.bin"
            corrupt.write_bytes(b"garbage")
            self.assertIsNone(webbundle.load_bundle_html(corrupt))
            self.assertIsNone(webbundle.load_main_html(tmp))
            (tmp / webbundle.MAIN_BUNDLE).write_bytes(b"broken")
            self.assertIsNone(webbundle.load_main_html(tmp))


class BundleBuildTests(unittest.TestCase):
    def test_build_main_html_inlines_css_js_logo_and_icons(self):
        html = webbundle.build_main_html(ROOT)
        # CSS and JS are inlined, not linked as loose files
        self.assertIn("<style>", html)
        self.assertIn("<script>", html)
        self.assertEqual(html.count("<style>"), 1)
        self.assertEqual(html.count("<script>"), 1)
        self.assertEqual(html.count("</script>"), 1)
        self.assertIn(".brand-logo", html)                  # from app.css
        self.assertIn('id="app"', html)                     # from index.html
        self.assertIn('id="details"', html)
        self.assertIn("pywebviewready", html)               # from app.js
        self.assertIn("window.pywebview", html)
        self.assertIn("FMT_META", html)
        self.assertIn("About Game Library", html)
        # a UTF-8 BOM from any source file must not survive inside the bundle
        self.assertNotIn("\ufeff", html)
        self.assertNotIn("<link", html)
        # logo is a data URI wherever the page/JS referenced ../assets/logo.png
        logo_uri = "data:image/png;base64," + base64.b64encode(
            (ROOT / "assets" / "logo.png").read_bytes()).decode("ascii")
        self.assertIn(logo_uri, html)
        # every format icon is a data URI too
        for icon in sorted((ROOT / "web" / "icons").glob("*.png")):
            uri = "data:image/png;base64," + base64.b64encode(
                icon.read_bytes()).decode("ascii")
            self.assertIn(uri, html, icon.name)
        # no loose references remain
        for leftover in ('href="app.css"', 'src="app.js"', "../assets/",
                         "../assets/logo.png", "icons/", "app.css", "app.js"):
            self.assertNotIn(leftover, html)

    def test_check_self_contained_rejects_loose_references(self):
        with self.assertRaises(ValueError):
            webbundle._check_self_contained('<link rel="stylesheet" href="app.css">')
        with self.assertRaises(ValueError):
            webbundle._check_self_contained('<script src="app.js"></script>')
        with self.assertRaises(ValueError):
            webbundle._check_self_contained('<img src="icons/pkg.png">')
        with self.assertRaises(ValueError):
            webbundle._check_self_contained('<img src="../assets/logo.png">')
        webbundle._check_self_contained('<img src="data:image/png;base64,AAAA">')

    def test_build_html_strips_bom_from_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "web").mkdir()
            (root / "web" / "icons").mkdir()
            (root / "assets").mkdir()
            (root / "web" / "index.html").write_text(
                '<!doctype html><link rel="stylesheet" href="app.css">'
                '<img src="../assets/logo.png"><script src="app.js"></script>',
                encoding="utf-8")
            (root / "web" / "app.css").write_text(
                "\ufeff:root { --bg: #18181B; }", encoding="utf-8")
            (root / "web" / "app.js").write_text(
                "\ufeffconst ICON = 'icons/pkg.png'; window.pywebviewready = 1;",
                encoding="utf-8")
            (root / "web" / "icons" / "pkg.png").write_bytes(b"\x89PNG\r\n\x1a\nA")
            (root / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nL")
            html = webbundle.build_main_html(root)
            self.assertNotIn("\ufeff", html)
            self.assertIn(":root { --bg: #18181B; }", html)
            self.assertIn("data:image/png;base64,", html)
            self.assertNotIn("icons/pkg.png", html)

    def test_build_bundles_writes_encrypted_bundle_and_loader_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            bundles = webbundle.ensure_bundles(ROOT, out_dir=out)
            self.assertEqual(Path(bundles["main"]).name, "webbundle.bin")
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["webbundle.bin"])
            blob = (out / "webbundle.bin").read_bytes()
            for marker in (b"Game Library", b"app.css", b"app.js",
                           b"pywebviewready", b"<html", b"FMT_META"):
                self.assertNotIn(marker, blob)
            html = webbundle.load_main_html(out)
            self.assertEqual(html, webbundle.build_main_html(ROOT))
            self.assertIn("pywebviewready", html)
            self.assertLess(len(blob), len(html.encode("utf-8")))

    def test_tools_pack_web_cli_builds_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bundles"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "tools" / "pack_web.py"), "--out", str(out)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("webbundle.bin", proc.stdout)
            self.assertTrue((out / "webbundle.bin").is_file())
            html = webbundle.load_main_html(out)
            self.assertIsNotNone(html)
            self.assertIn("pywebviewready", html)


class BundleRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.res_dir = self.tmp_path / "res"
        self.res_dir.mkdir()
        self.data_dir = self.tmp_path / "data"
        self.data_dir.mkdir()
        self._saved = {}
        for key in ("GAMELIBRARY_UPDATE_REPO", "GAMELIBRARY_GH_TOKEN",
                    "GITHUB_TOKEN", "GL_DEBUG", "GL_DEBUG_PORT"):
            self._saved[key] = os.environ.pop(key, None)
        self._patches = [
            mock.patch.object(core, "_user_data_dir", return_value=str(self.data_dir)),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        for key, val in self._saved.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self.tmp.cleanup()

    def _run_main(self, fake, argv=(), res_dir=None):
        res = str(self.res_dir) if res_dir is None else str(res_dir)
        with mock.patch.dict(sys.modules, {"webview": fake}), \
                mock.patch.object(app, "_res_dir", return_value=res):
            return app.main(list(argv))

    def test_main_window_loads_decrypted_bundle_html(self):
        webbundle.build_bundles(ROOT, out_dir=self.res_dir)
        fake = FakeWebview()
        self._run_main(fake)
        self.assertEqual(fake.args[0], app.APP_TITLE)
        html = fake.kwargs.get("html")
        self.assertIsNotNone(html)
        self.assertIn("pywebviewready", html)
        self.assertIn(".brand-logo", html)
        self.assertIn("data:image/png;base64,", html)
        self.assertNotIn("url", fake.kwargs)
        self.assertIsInstance(fake.kwargs.get("js_api"), app.Api)
        self.assertTrue(fake.kwargs.get("text_select"))
        self.assertEqual(fake.kwargs.get("min_size"), (1180, 740))
        self.assertIsNotNone(fake.start_kwargs)
        self.assertFalse(fake.start_kwargs["private_mode"])
        self.assertTrue(fake.start_kwargs["storage_path"].endswith("webview"))

    def test_main_window_falls_back_to_web_files_when_bundle_missing_or_corrupt(self):
        web = self.res_dir / "web"
        web.mkdir()
        (web / "index.html").write_text("<html>dev fallback</html>", encoding="utf-8")
        fake = FakeWebview()
        self._run_main(fake)
        self.assertNotIn("html", fake.kwargs)
        self.assertTrue(fake.kwargs["url"].startswith("file://"))
        self.assertTrue(fake.kwargs["url"].endswith("/web/index.html"))
        self.assertIsInstance(fake.kwargs.get("js_api"), app.Api)

        # corrupt bundle + loose web/index.html -> still uses the file fallback
        (self.res_dir / webbundle.MAIN_BUNDLE).write_bytes(b"GLWB1\x00\x00\x00corrupt")
        fake2 = FakeWebview()
        self._run_main(fake2)
        self.assertNotIn("html", fake2.kwargs)
        self.assertTrue(fake2.kwargs["url"].endswith("/web/index.html"))

    def test_main_window_falls_back_to_classic_tk_when_bundle_and_web_missing(self):
        fake = FakeWebview()
        with mock.patch.object(core, "run_gui") as run_gui:
            self._run_main(fake)
        run_gui.assert_called_once_with()
        self.assertIsNone(fake.kwargs)

    def test_main_window_falls_back_to_classic_tk_when_bundle_corrupt_and_no_web(self):
        (self.res_dir / webbundle.MAIN_BUNDLE).write_bytes(b"broken")
        fake = FakeWebview()
        with mock.patch.object(core, "run_gui") as run_gui:
            self._run_main(fake)
        run_gui.assert_called_once_with()
        self.assertIsNone(fake.kwargs)

    def test_classic_and_cli_flags_are_preserved(self):
        fake = FakeWebview()
        with mock.patch.object(core, "run_gui") as run_gui:
            self._run_main(fake, ["--classic"])
        run_gui.assert_called_once_with()
        self.assertIsNone(fake.kwargs)

        with mock.patch.object(core, "cli_main") as cli_main:
            self._run_main(fake, ["--scan", "C:\\games"])
        cli_main.assert_called_once_with(["--scan", "C:\\games"])
        self.assertIsNone(fake.kwargs)

    def test_dev_source_run_uses_raw_web_files(self):
        # Repository root has no webbundle.bin -> main() serves web/index.html.
        fake = FakeWebview()
        self._run_main(fake, res_dir=ROOT)
        self.assertNotIn("html", fake.kwargs)
        self.assertTrue(fake.kwargs["url"].endswith("/web/index.html"))


class PackagingHardeningTests(unittest.TestCase):
    def _datas_block(self, spec):
        self.assertIn("datas = [", spec)
        return spec.split("datas = [", 1)[1].split("\n]", 1)[0]

    def test_specs_ship_bundle_not_raw_web_files(self):
        for name in ("GameLibrary.spec", "GameLibrary-onedir.spec"):
            spec = (ROOT / name).read_text(encoding="utf-8")
            # the packer runs at spec-execution time, before Analysis
            self.assertIn("import webbundle as _webbundle", spec, name)
            self.assertIn("ensure_bundles(ROOT)", spec, name)
            self.assertLess(spec.index("ensure_bundles(ROOT)"), spec.index("Analysis("), name)
            self.assertIn("'webbundle'", spec, name)
            self.assertIn("'updater'", spec, name)
            # docstrings/asserts stripped from shipped bytecode
            self.assertIn("optimize=2", spec, name)
            self.assertNotIn("optimize=0", spec, name)
            block = self._datas_block(spec)
            for keep in ("os.path.join(ROOT, 'assets'), 'assets'",
                         "_WEB_BUNDLES['main']"):
                self.assertIn(keep, block, "%s: missing %s" % (name, keep))
            # raw web UI files are NOT bundled
            self.assertNotIn("os.path.join(ROOT, 'web')", block, name)
            self.assertNotIn("'web'", block, name)
            # pywebview runtime pieces stay bundled
            for keep in ("collect_data_files('webview', subdir='js')",
                         "collect_data_files('webview', subdir='lib'",
                         "collect_dynamic_libs('webview')",
                         "collect_dynamic_libs('clr_loader')"):
                self.assertIn(keep, spec, "%s: missing %s" % (name, keep))

    def test_installer_removes_legacy_loose_web_files_on_upgrade(self):
        iss = (ROOT / "installer" / "GameLibrary.iss").read_text(encoding="utf-8")
        self.assertIn("[InstallDelete]", iss)
        section = iss.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
        self.assertIn('Type: filesandordirs; Name: "{app}\\_internal\\web"', section)
        self.assertIn('Type: filesandordirs; Name: "{app}\\web"', section)
        # logo/source assets are still shipped for the classic Tk window
        self.assertNotIn('Name: "{app}\\_internal\\assets\\logo.png"', section)
        # the cleanup runs before [Files] copies the hardened build
        self.assertLess(iss.index("[InstallDelete]"), iss.index("[Files]"))


if __name__ == "__main__":
    unittest.main()
