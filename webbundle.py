"""Encrypted, self-contained web UI bundle for Game Library.

Shipped Windows builds do not carry the loose ``web/`` HTML/CSS/JS files.
At build time (``tools/pack_web.py`` / the PyInstaller specs) the main window
UI is inlined into one self-contained HTML document (CSS in ``<style>``, JS in
``<script>``, the logo and format icons as data URIs), compressed with zlib and
encrypted into ``webbundle.bin``.

At runtime the app decrypts the bundle in memory and hands the HTML string to
pywebview (WebView2 ``NavigateToString``); nothing is written to disk. In
source/dev mode a missing or damaged bundle falls back to the normal ``web/``
files via ``file://``.

The cipher is a stdlib-only SHA-256 counter-mode XOR stream cipher plus a
truncated SHA-256 integrity tag. This is practical obfuscation for a private
source app, not a substitute for real secrets: the key ships with the app, so
a determined reverse engineer can still recover the HTML from the process.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import zlib
from pathlib import Path

MAIN_BUNDLE = "webbundle.bin"
BUNDLE_DIR = os.path.join("build", "web_bundles")

_MAGIC = b"GLWB1\x00\x00\x00"
_NONCE_LEN = 16
_TAG_LEN = 8
_HEADER_LEN = len(_MAGIC) + _NONCE_LEN + _TAG_LEN

# Cipher key material split into three parts and mixed at runtime, so no
# single literal in the compiled bytecode is the key by itself.
_KEY_FRONT = bytes((
    0x7b, 0x1e, 0x4c, 0x92, 0xd0, 0xa6, 0xf3, 0x58,
    0x19, 0xc2, 0xe4, 0x7b, 0x5d, 0x83, 0xa1, 0xf0,
))
_KEY_MID = bytes((
    0xc6, 0x5a, 0x0f, 0x93, 0xe8, 0xb2, 0x4d, 0x71,
    0xa9, 0x0c, 0x5e, 0x36, 0xf4, 0xd2, 0xb8, 0x17,
))
_KEY_BACK = bytes((
    0x2f, 0x8d, 0x47, 0xc1, 0xb9, 0xe6, 0x03, 0x5a,
    0xd4, 0xc1, 0x72, 0x8f, 0x0e, 0x6b, 0x93, 0xd5,
    0xc8, 0xa1,
))

_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}


class BundleError(ValueError):
    """Raised when a UI bundle is missing, truncated, corrupt or tampered."""


def _bundle_key() -> bytes:
    material = (
        bytes(b ^ 0x5A for b in _KEY_FRONT)
        + _KEY_MID[::-1]
        + _KEY_BACK
        + b"|gamelibrary-ui-bundle|"
    )
    return hashlib.sha256(material).digest()


def _xor_stream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """SHA-256 counter-mode keystream XOR (32-byte blocks)."""
    out = bytearray(len(data))
    n = len(data)
    pos = 0
    counter = 0
    prefix = key + nonce
    while pos < n:
        block = hashlib.sha256(prefix + counter.to_bytes(4, "big")).digest()
        chunk = data[pos:pos + 32]
        ln = len(chunk)
        if ln == 32:
            out[pos:pos + 32] = (
                int.from_bytes(chunk, "big") ^ int.from_bytes(block, "big")
            ).to_bytes(32, "big")
        else:
            padded = chunk + b"\x00" * (32 - ln)
            mixed = (
                int.from_bytes(padded, "big") ^ int.from_bytes(block, "big")
            ).to_bytes(32, "big")
            out[pos:pos + ln] = mixed[:ln]
        pos += ln
        counter += 1
    return bytes(out)


def encrypt_html(html: str, nonce: bytes | None = None) -> bytes:
    """Compress + encrypt one HTML document into bundle bytes."""
    plain = zlib.compress(str(html).encode("utf-8"), 9)
    tag = hashlib.sha256(plain).digest()[:_TAG_LEN]
    if nonce is None:
        nonce = os.urandom(_NONCE_LEN)
    nonce = bytes(nonce)
    if len(nonce) != _NONCE_LEN:
        raise ValueError("bundle nonce must be %d bytes" % _NONCE_LEN)
    cipher = _xor_stream(plain, _bundle_key(), nonce)
    return _MAGIC + nonce + tag + cipher


def decrypt_bundle(data: bytes) -> str:
    """Decrypt bundle bytes back to the HTML string (raises BundleError)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise BundleError("bundle data must be bytes")
    data = bytes(data)
    if len(data) < _HEADER_LEN or data[:len(_MAGIC)] != _MAGIC:
        raise BundleError("not a Game Library UI bundle")
    nonce = data[len(_MAGIC):len(_MAGIC) + _NONCE_LEN]
    tag = data[len(_MAGIC) + _NONCE_LEN:_HEADER_LEN]
    cipher = data[_HEADER_LEN:]
    plain = _xor_stream(cipher, _bundle_key(), nonce)
    if hashlib.sha256(plain).digest()[:_TAG_LEN] != tag:
        raise BundleError("bundle integrity check failed")
    try:
        return zlib.decompress(plain).decode("utf-8")
    except Exception as exc:
        raise BundleError("bundle payload is corrupt") from exc


# ---------------------------------------------------------------------------
# runtime loading
# ---------------------------------------------------------------------------

def _res_root(res_dir=None) -> Path:
    if res_dir is not None:
        return Path(res_dir)
    try:
        import gamelibrary_app as app
        return Path(app._res_dir())
    except Exception:
        return Path(__file__).resolve().parent


def load_bundle_html(path) -> str | None:
    """Decrypt the bundle at *path*; None when missing or damaged (never raises)."""
    try:
        return decrypt_bundle(Path(path).read_bytes())
    except Exception:
        return None


def load_main_html(res_dir=None) -> str | None:
    """Self-contained main-window HTML from webbundle.bin, or None."""
    return load_bundle_html(_res_root(res_dir) / MAIN_BUNDLE)


# ---------------------------------------------------------------------------
# build-time packing
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> str:
    # utf-8-sig strips a leading BOM (app.css may carry one); a BOM left inside
    # an inline <style> would glue onto ":root" and silently drop every CSS variable.
    return Path(path).read_text(encoding="utf-8-sig")


def _data_uri(data: bytes, mime: str) -> str:
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def _inline_css(html: str, css_name: str, css: str) -> str:
    css = css.replace("</style", "<\\/style")
    pattern = re.compile(
        r"<link\b[^>]*\bhref=[\"']%s[\"'][^>]*>" % re.escape(css_name), re.I
    )
    out, count = pattern.subn(lambda _m: "<style>\n%s\n</style>" % css, html, count=1)
    if count != 1:
        raise ValueError("could not find stylesheet link for %s" % css_name)
    return out


def _inline_js(html: str, js_name: str, js: str) -> str:
    js = re.sub(r"</(script)", r"<\/\1", js, flags=re.I)
    pattern = re.compile(
        r"<script\b[^>]*\bsrc=[\"']%s[\"'][^>]*>\s*</script>" % re.escape(js_name),
        re.I,
    )
    out, count = pattern.subn(lambda _m: "<script>\n%s\n</script>" % js, html, count=1)
    if count != 1:
        raise ValueError("could not find script tag for %s" % js_name)
    return out


def _inline_assets(text: str, root: Path) -> str:
    """Replace relative local asset references with data URIs."""
    root = Path(root)
    web = root / "web"

    logo_png = root / "assets" / "logo.png"
    if not logo_png.is_file():
        raise FileNotFoundError("missing UI asset: %s" % logo_png)
    logo_uri = _data_uri(logo_png.read_bytes(), "image/png")
    text = text.replace("../assets/logo.png", logo_uri)
    text = text.replace("./assets/logo.png", logo_uri)
    text = text.replace("assets/logo.png", logo_uri)

    icon_dir = web / "icons"
    icon_re = re.compile(
        r"(?<![\w./-])(?:\.\.?/)?(?:web/)?icons/([A-Za-z0-9_.-]+)", re.I
    )

    def _icon_uri(match):
        name = match.group(1)
        path = icon_dir / name
        if not path.is_file():
            raise FileNotFoundError("missing UI icon: %s" % path)
        mime = _MIME_BY_SUFFIX.get(path.suffix.lower(), "application/octet-stream")
        return _data_uri(path.read_bytes(), mime)

    text = icon_re.sub(_icon_uri, text)
    return text


def _check_self_contained(html: str) -> None:
    """Fail the build if a local stylesheet/script/icon reference survived."""
    if re.search(r"<link\b[^>]*\bhref=[\"'](?!data:)[^\"']+[\"']", html, re.I):
        raise ValueError("external stylesheet link left in bundled HTML")
    if re.search(r"<script\b[^>]*\bsrc=[\"'](?!data:)[^\"']+[\"']", html, re.I):
        raise ValueError("external script left in bundled HTML")
    for leftover in ("../assets/", "icons/"):
        if leftover in html:
            raise ValueError("unresolved local asset reference left in bundled HTML: %s" % leftover)


def build_main_html(root) -> str:
    """Inline web/index.html + app.css + app.js + logo/icons into one HTML string."""
    root = Path(root)
    web = root / "web"
    html = _read_text(web / "index.html")
    html = _inline_css(html, "app.css", _read_text(web / "app.css"))
    html = _inline_js(html, "app.js", _read_text(web / "app.js"))
    html = _inline_assets(html, root)
    _check_self_contained(html)
    return html


def build_bundles(root, out_dir=None, nonce=None) -> dict:
    """Build webbundle.bin for *root*.

    Default output folder is ``<root>/build/web_bundles``. Returns
    ``{"main": Path}``. Called by the PyInstaller specs before Analysis (and by
    ``tools/pack_web.py``), so plain ``python -m PyInstaller GameLibrary.spec``
    always ships a fresh bundle.
    """
    root = Path(root)
    out = Path(out_dir) if out_dir else root / BUNDLE_DIR
    out.mkdir(parents=True, exist_ok=True)
    html = build_main_html(root)
    data = encrypt_html(html, nonce=nonce)
    dest = out / MAIN_BUNDLE
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return {"main": dest}


def ensure_bundles(root, out_dir=None) -> dict:
    """Always (re)generate webbundle.bin; used by the specs before Analysis."""
    return build_bundles(root, out_dir=out_dir)
