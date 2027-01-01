#!/usr/bin/env python3
"""Game Library — scan a folder of PS3/PS4/PS5 games, show a table, export customer PDF.

Parse engine is imported from the sibling pkg-viewer checkout (no copy);
the frozen exe bundles the very same module, so source runs behave alike.
"""
import concurrent.futures as _fut
import hashlib as _hl
import io
import json as _json
import os
import re
import sys
import tempfile
import threading as _th
import time as _time

# pkg-viewer sits next to this repo (…/OpenCode/pkg-viewer). Keep the old
# D:\OpenCode path as a fallback so a moved checkout still starts.
# This repo's own folder stays first on sys.path so local modules (updater.py)
# win over same-named modules inside the sibling pkg-viewer checkout.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR in sys.path:
    sys.path.remove(_THIS_DIR)
sys.path.insert(0, _THIS_DIR)
for _pvd in (os.path.join(os.path.dirname(_THIS_DIR), "pkg-viewer"),
             os.path.join("D:" + os.sep, "OpenCode", "pkg-viewer")):
    if os.path.isdir(_pvd):
        if _pvd not in sys.path:
            sys.path.append(_pvd)
        break
from pkgviewer import (parse_pkg, read_entry_bytes, fmt_size,  # noqa: E402
                       _ps3_folder_base)

SUPPORTED_EXTS = (".pkg", ".iso", ".exfat", ".ffpfsc", ".ffpkg")

SORTS = {
    "size": ("Size ↓", lambda s: (-(s.get("size", 0) or 0),
                                  (s.get("title") or "").lower())),
    "title": ("Title A–Z", lambda s: ((s.get("title") or "").lower(),)),
    "added": ("Newest added", lambda s: (-(s.get("ctime", 0) or 0),
                                         (s.get("title") or "").lower())),
}

FMTS = ("pkg", "iso", "exfat", "ffpfsc", "ffpkg", "folder")

FA_WORD = "farsi"

SHOP_NAME = "Loopayeh"

APP_VERSION = "v1.0.0"  # bump on every release - the updater compares this
UPDATE_REPO = "Loopayeh/game-library"
SUPPORT_ADDR = "0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50"  # USDT (BEP-20)
SUPPORT_URL = ("https://link.trustwallet.com/send?coin=20000714&address="
               "0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50"
               "&token_id=0x55d398326f99059fF775485246999027B3197955")
UPDATE_EXE = "GameLibrary.exe"


def is_farsi(path):
    """True if the file/folder name contains 'Farsi' (any case)."""
    return FA_WORD in os.path.basename(path.rstrip("/\\")).lower()


def fmt_of_path(path):
    """Short format tag: pkg / exfat / ffpfsc / ffpkg / folder."""
    if os.path.isdir(path):
        return "folder"
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    return ext if ext in FMTS else ext or "?"


# Shared colour signature with PKG Viewer (pkgviewer.py): the same palette
# and the same format icons (assets/icons in PKG Viewer, web/icons here).
FMT_COLORS = {
    "pkg": "#4f8ef7",      # PKG / FPKG blue
    "iso": "#d88243",      # ISO orange (PKG Viewer ISO icon)
    "exfat": "#3dd6b0",    # EXF teal
    "ffpfsc": "#f2b84b",   # PFS amber
    "ffpkg": "#9b6ddb",    # FPK purple
    "folder": "#8f9bb3",   # APP slate
}
COLOR_UNKNOWN = "#6b7280"
# Console + signature colours (identical to PKG Viewer's badge palette)
CONSOLE_COLORS = {"ps3": "#e8a34c", "ps4": "#5fa8ff", "ps5": "#f1f3f8"}
SIG_COLORS = {"fpkg": "#4f8ef7", "official": "#10b981", "": COLOR_UNKNOWN}


def console_of(it):
    """ps3 / ps4 / ps5 from platform text or title id (CUSA = PS4, PPSA = PS5)."""
    pl = (it.get("platform") or "").lower()
    if "ps3" in pl:
        return "ps3"
    if "ps5" in pl:
        return "ps5"
    if "ps4" in pl:
        return "ps4"
    tid = (it.get("title_id") or "").upper()
    if tid.startswith("CUSA"):
        return "ps4"
    if tid.startswith(("NP", "BL", "BC")):
        return "ps3"
    if tid.startswith("PPSA"):
        return "ps5"
    # header gave no ID (e.g. scene-renamed rips): fall back to filename.
    # NOTE: a bare 'cnt' platform is ambiguous (both PS4 retail and some
    # PS5 rips use a CNT container), so filename wins over it.
    try:
        _fn = os.path.basename(it.get("path") or "").upper()
    except Exception:
        _fn = ""
    if "PPSA" in _fn:
        return "ps5"
    if "CUSA" in _fn:
        return "ps4"
    if "cnt" in pl:
        return "ps4"
    return "ps5"
    # header gave no ID (e.g. scene-renamed rips): fall back to filename
    try:
        _fn = os.path.basename(it.get("path") or "").upper()
    except Exception:
        _fn = ""
    if "PPSA" in _fn:
        return "ps5"
    if "CUSA" in _fn:
        return "ps4"
    return "ps5"


def norm_ptype(t):
    """Normalize a package Type string -> game / dlc / patch."""
    tl = (t or "").strip().lower()
    if ("dlc" in tl or "addcont" in tl or "additional" in tl
            or "add-on" in tl or "addon" in tl or "(ac)" in tl):
        return "dlc"
    if "patch" in tl or "update" in tl or "(gp)" in tl:
        return "patch"
    return "game"


# PS5 add-on pkgs carry no applicationCategoryType (header Type is "-")
# and only a ~1 MB param.json stub, so nothing in the header tells them
# apart from a base game. A real base app is never this small (the
# smallest one on the library drive is ~600 MB), hence this cut-off.
DLC_MAX_BYTES = 100 * 1024 * 1024


def resolve_ptype(raw_type, path, content_id="", size=0, fmt="pkg"):
    """Final game/dlc/patch decision for one item. Never raises.

    The PKG header Type wins, with evidence-based exceptions that
    only ever demote game -> dlc (never touch patch/dlc):
    - content-ID keywords (unlock/upgrade/bonus/...) and filename
      hints (dlc/unlock/backport/...): backports, unlockers and DLC
      dumps are add-ons even when built as Application containers
      (FULLGAMEUNLOCK00) or scene-renamed;
    - when the header is missing/unknown: a parent folder literally
      named 'DLC' decides, and so does a tiny .pkg size (< 100 MB,
      >= 64 KB) -- PS5 DLC stubs sit next to the base pkg. Folders and
      images are never classified DLC by size (a tiny stub folder is
      not an add-on).
    """
    p = norm_ptype(raw_type)
    if p != "game":
        return p
    try:
        _cid = (content_id or "").lower()
    except Exception:
        _cid = ""
    if any(w in _cid for w in ("unlock", "upgrade", "bonus", "pass",
                                "pack", "bundle", "addon", "addcont",
                                "dlc")):
        return "dlc"
    try:
        _fn = os.path.basename(path or "").lower()
    except Exception:
        _fn = ""
    if "dlc" in _fn or "unlock" in _fn or "addcont" in _fn \
            or "backport" in _fn:
        return "dlc"
    if (raw_type or "").strip() not in ("", "-"):
        return p
    try:
        _sz = int(size or 0)
    except (TypeError, ValueError):
        _sz = 0
    if (fmt or "").lower() == "pkg" and 64 * 1024 <= _sz < DLC_MAX_BYTES:
        return "dlc"
    try:
        _parts = os.path.dirname(os.path.abspath(path)).split(os.sep)
    except Exception:
        _parts = []
    if any(x.strip().lower() == "dlc" for x in _parts):
        return "dlc"
    return "game"


def is_extra(it):
    """True for DLC / update packages (hidden by the Hide DLC/updates ticks)."""
    return (it.get("ptype") or "") in ("dlc", "patch")


def is_dlc(it):
    """True for DLC packages (hidden by the Hide DLC tick)."""
    return (it.get("ptype") or "") == "dlc"


def is_patch(it):
    """True for update/patch packages (hidden by the Hide updates tick)."""
    return (it.get("ptype") or "") == "patch"


def drive_of(it):
    """Drive tag of an item, e.g. 'G:' ('' for relative/unknown paths)."""
    try:
        return os.path.splitdrive(it.get("path") or "")[0].upper() or "?"
    except Exception:
        return "?"


# TYPE badge: PKG Viewer's type pill colours (green base, blue update, orange DLC).
PTYPE_LABEL = {"game": "BASE", "patch": "UPDATE", "dlc": "DLC"}
PTYPE_COLORS = {"game": "#10b981", "patch": "#5fa8ff", "dlc": "#f59e5b"}


def ptype_of(it):
    p = (it.get("ptype") or "").lower()
    return p if p in PTYPE_LABEL else "?"


def fmt_tag(it):
    """Format colour tag for an item (pkg / exfat / ffpfsc / ffpkg / folder)."""
    f = (it.get("fmt") or "?").lower()
    return f if f in FMT_COLORS else "?"


def fmt_color(it):
    return FMT_COLORS.get(fmt_tag(it), COLOR_UNKNOWN)


def sig_color(it):
    s = (it.get("sig") or "").lower()
    return SIG_COLORS.get(s, COLOR_UNKNOWN)


def cover_bytes_of(r, limit=8_000_000):
    """Return PNG bytes of icon0.png (or first PNG), or b''."""
    ents = r.get("entries", []) if isinstance(r, dict) else []
    ordered = sorted(ents, key=lambda e: (e.get("name", "").lower() != "icon0.png",
                                          e.get("name", "")))
    for e in ordered:
        nm = (e.get("name") or "")
        if not nm.lower().endswith(".png"):
            continue
        try:
            if e.get("local_path") and os.path.isfile(e["local_path"]):
                with open(e["local_path"], "rb") as fh:
                    data = fh.read(limit)
            elif e.get("cached") is not None:
                data = bytes(e["cached"][:limit])
            else:
                data = read_entry_bytes(r.get("path", ""), e.get("abs_off"),
                                        e.get("size", 0), limit=limit)
        except Exception:
            continue
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data
    return b""


# Cache lives in the user's data folder (writable even when the exe sits in
# Program Files, and not wiped like PyInstaller's _MEIPASS temp dir).
# Key = abspath + size + mtime. Everything scan needs lives here:
# parsed title/id/region/version + cover path on disk. Cover PNGs are
# written once to the cache dir, so a re-scan never re-reads the image.
def _user_data_dir():
    """Writable per-user folder for cache, logs and settings."""
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or os.path.expanduser("~"))
    d = os.path.join(base, "Loopayeh", "GameLibrary")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _web_settings():
    """Load the web UI's settings.json (best effort; {} when missing/broken)."""
    try:
        with open(os.path.join(_user_data_dir(), "settings.json"),
                  "r", encoding="utf-8") as fh:
            data = _json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_CACHE_DIR = os.path.join(_user_data_dir(), "cache")
_CACHE_FILE = os.path.join(_CACHE_DIR, "cache.json")
_LEGACY_CACHE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".gamelibrary_cache",
    "cache.json")
_CACHE_LOCK = _th.Lock()


def _cache_load():
    for _f in (_CACHE_FILE, _LEGACY_CACHE_FILE):
        try:
            with open(_f, "r", encoding="utf-8") as fh:
                data = _json.load(fh)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _cache_save(cache):
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        _tmp = _CACHE_FILE + ".tmp"
        with open(_tmp, "w", encoding="utf-8") as fh:
            _json.dump(cache, fh)
        os.replace(_tmp, _CACHE_FILE)
    except Exception:
        pass


def _cache_key(path):
    ap = os.path.abspath(path)
    try:
        if not os.path.isdir(path):
            st = os.stat(_long_path(path))
            return f"{ap}|{st.st_size}|{st.st_mtime_ns}"
        # app folder: param.json stat + folder mtime (instant, no tree walk;
        # the folder mtime changes when entries are added/removed)
        pj = os.path.join(path, "sce_sys", "param.json")
        pst = os.stat(_long_path(pj))
        dst = os.stat(_long_path(path))
        return f"{ap}|dir:{pst.st_size}:{pst.st_mtime_ns}:{dst.st_mtime_ns}"
    except OSError:
        try:
            st = os.stat(_long_path(path))
            return f"{ap}|{st.st_size}|{st.st_mtime_ns}"
        except OSError:
            return f"{ap}|unknown"


def _dump_fallback_item(path):
    """Item for unparseable files: raw image dumps (exfat/ffpfsc, no PKG
    container) and pkgs with an unknown header (e.g. backport magic)
    that carry an explicit DLC signal in their name or parent folder.
    Returns dict or None. Never raises. Identity comes from the
    filename: title = basename, title ID = CUSA/PPSA (or PS3 serial)
    pattern, console follows the ID. Anything without a DLC signal
    stays an error (no invented identities for possibly-corrupt bases).
    """
    import re as _re
    try:
        if not path or os.path.isdir(path):
            return None
        _fmt = fmt_of_path(path)
        _bn = os.path.basename(path.rstrip("/\\"))
        if _fmt == "pkg":
            _fn_low = _bn.lower()
            _sig_words = ("dlc", "unlock", "addcont", "backport")
            _has_fn = any(w in _fn_low for w in _sig_words)
            try:
                _parts = os.path.dirname(
                    os.path.abspath(path)).split(os.sep)
            except Exception:
                _parts = []
            _has_dir = any(x.strip().lower() == "dlc" for x in _parts)
            if not (_has_fn or _has_dir):
                return None
        elif _fmt not in ("exfat", "ffpfsc", "ffpkg"):
            return None
        _stem = _re.sub(r"\.(exfat|ffpfsc|ffpkg|pkg)$", "", _bn,
                        flags=_re.I)
        _m = _re.search(
            r"(?<![A-Z0-9])((?:CUSA|PPSA)\d{5}|(?:NP|BL|BC)[A-Z]{2}"
            r"\d{4,5})(?![A-Z0-9])",
            _stem.upper())
        _tid = _m.group(1) if _m else "-"
        _title = _stem
        if _tid != "-" and _title.upper().endswith(_tid):
            _title = _title[: -len(_tid)].strip(" -_.")
        _cons = console_of(
            {"platform": "", "title_id": _tid, "path": path}).upper()
        try:
            _st = os.stat(path)
            _sz, _ct, _mt = _st.st_size, _st.st_ctime, _st.st_mtime
        except OSError:
            _sz, _ct, _mt = 0, 0.0, 0.0
        import datetime as _dt
        _added = _dt.datetime.fromtimestamp(_ct).strftime(
            "%Y-%m-%d") if _ct else "-"
        return {"path": path,
                "title": _title or _stem or _bn,
                "title_id": _tid,
                "region": "-",
                "version": "-",
                "size": _sz,
                "size_str": fmt_size(_sz),
                "platform": _cons,
                "ctime": _ct, "mtime": _mt, "added": _added,
                "fmt": _fmt, "fa": is_farsi(path),
                "sig": "",
                "ptype_raw": "",
                "ptype": resolve_ptype("", path, "", _sz, _fmt),
                "cover": b""}
    except Exception:
        return None


def summarize(path, cache=None, save_cover=True, key_extra=""):
    """Parse one game path -> dict for the list. Never raises.

    cache: dict from _cache_load() (shared, lock-protected on write).
    key_extra: extra cache-key suffix (e.g. split-part fingerprint).
    On a cache hit this returns in milliseconds without touching the image.
    """
    key = _cache_key(path) + (("|" + key_extra) if key_extra else "")
    hit = cache.get(key) if cache is not None else None
    if hit and "ptype" in hit and (not hit.get("cover_file")
                or os.path.isfile(hit["cover_file"])):
        d = dict(hit)
        d["path"] = path
        # backfill fields added after this entry was cached
        d["fmt"] = fmt_of_path(path)
        if "ptype_raw" not in hit:
            # legacy cache: re-read the (cheap, header-only) Type field
            # so the current DLC rules apply; never fail the hit
            try:
                _r2 = parse_pkg(path)
                _rd2 = dict(_r2.get("rows", [])) if isinstance(_r2, dict) else {}
                d["ptype_raw"] = (_rd2.get("Type", "") or "").strip()
                d["content_id"] = (
                    _rd2.get("Content ID", "") or "").strip()
            except Exception:
                d["ptype_raw"] = ""
        d["ptype"] = resolve_ptype(d.get("ptype_raw", ""), path,
                                   d.get("content_id", ""),
                                   d.get("size", 0), d.get("fmt", "pkg"))
        if not d.get("sig"):
            try:
                d["sig"] = pkg_signature(path)
            except Exception:
                d["sig"] = ""
        if not d.get("ctime"):
            try:
                _st = os.stat(path)
                d["ctime"], d["mtime"] = _st.st_ctime, _st.st_mtime
                import datetime as _dt2
                d["added"] = _dt2.datetime.fromtimestamp(
                    _st.st_ctime).strftime("%Y-%m-%d")
                with _CACHE_LOCK:
                    _u = dict(cache.get(key, {}))
                    _u.update({"fmt": d["fmt"], "ctime": d["ctime"],
                               "mtime": d["mtime"], "added": d["added"]})
                    cache[key] = _u
            except OSError:
                pass
        d["cover"] = b""
        d["fa"] = is_farsi(path)
        if d.get("cover_file"):
            try:
                with open(d["cover_file"], "rb") as fh:
                    d["cover"] = fh.read()
            except OSError:
                pass
        d.pop("cover_file", None)
        return d
    try:
        r = parse_pkg(path)
    except Exception as e:
        r = {"ok": False, "error": str(e)}
    if not isinstance(r, dict) or not r.get("ok"):
        _fb = _dump_fallback_item(path)
        if _fb is not None:
            return _fb
        err = r.get("error", "?") if isinstance(r, dict) else "parse failed"
        return {"path": path, "error": err}
    rd = dict(r.get("rows", []))
    version = (rd.get("Content Ver") or rd.get("Version")
               or rd.get("Master Ver") or "-")
    _ptype_raw = (rd.get("Type", "") or "").strip()
    cover = cover_bytes_of(r)
    try:
        _st = os.stat(path)
        _ctime, _mtime = _st.st_ctime, _st.st_mtime
    except OSError:
        _ctime = _mtime = 0.0
    import datetime as _dt
    _added = _dt.datetime.fromtimestamp(_ctime).strftime("%Y-%m-%d") if _ctime else "-"
    out = {"path": path,
           "title": r.get("title") or os.path.basename(path.rstrip("/\\")),
           "title_id": rd.get("Title ID", "-") or "-",
           "region": rd.get("Region", "-") or "-",
           "version": version,
           "size": r.get("size", 0),
           "size_str": fmt_size(r.get("size", 0)),
           "platform": rd.get("Platform", "-"),
           "ctime": _ctime, "mtime": _mtime, "added": _added,
           "fmt": fmt_of_path(path), "fa": is_farsi(path),
           "sig": pkg_signature(path),
           "ptype_raw": _ptype_raw,
           "content_id": (rd.get("Content ID", "") or "").strip(),
           "ptype": resolve_ptype(_ptype_raw, path,
                                  rd.get("Content ID", ""),
                                  r.get("size", 0), fmt_of_path(path)),
           "cover": cover}
    if cache is not None and save_cover:
        try:
            os.makedirs(_CACHE_DIR, exist_ok=True)
            cf = os.path.join(
                _CACHE_DIR,
                _hl.md5(key.encode("utf-8", "replace")).hexdigest() + ".png")
            if cover:
                with open(cf, "wb") as fh:
                    fh.write(cover)
            stored = {k: v for k, v in out.items() if k != "cover"}
            stored["cover_file"] = cf if cover else ""
            with _CACHE_LOCK:
                cache[key] = stored
        except Exception:
            pass
    return out


def is_game_dir(full):
    if not os.path.isdir(full):
        return False
    if os.path.isfile(os.path.join(full, "sce_sys", "param.json")):
        return True
    try:
        return bool(_ps3_folder_base(full))
    except Exception:
        return False


def list_drives(include_system=False):
    """Mounted Windows drives, e.g. ['C:/', 'D:/', 'H:/'].

    C: is only included with include_system=True (opt-in, never default).
    """
    letters = ("CDEFGHIJKLMNOPQRSTUVWXYZAB" if include_system
               else "DEFGHIJKLMNOPQRSTUVWXYZAB")
    out = []
    for _L in letters:
        _p = _L + ":/"
        if os.path.isdir(_p):
            out.append(_p)
    return out


_SKIP_DIRS = {"system volume information", "$recycle.bin", "windows",
               "program files", "program files (x86)", "programdata",
               "perflogs", "recovery", "esd", "config.msi", "msocache",
               "$windows.~bt", "$windows.~ws", "$winreagent",
               # dev / tool folders: a drive scan must not flood the
               # library with build outputs, repos or our own cache
               "node_modules", ".git", "__pycache__", "obj", "dist", "build",
               ".venv", "venv", ".vs", ".idea", ".gamelibrary_cache",
               ".gamelist_cache", "opencode", "github"}
# NB: never add a library folder name here (e.g. "game library") — the
# library itself often lives at <drive>:\Game Library, and skipping it
# makes a drive-root scan return nothing.


def _is_reparse(path, entry=None):
    """True for symlinks / junctions / other reparse points (never follow)."""
    try:
        if entry is not None:
            if entry.is_symlink():
                return True
            st = entry.stat(follow_symlinks=False)
        else:
            st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _collect_targets(root, depth, want, cancel=None, progress=None):
    """Find games under root, searching *depth* folder levels.

    depth=1: top level only. depth=2: + one level of subfolders, etc.
    System / dev / cache folders are never descended into; symlinks and
    junctions are skipped so a drive scan cannot loop or leave the drive.
    """
    targets, seen = [], set()
    scanned = [0]

    def _add(nm, full):
        ap = os.path.normcase(os.path.abspath(full))
        if ap not in seen:
            seen.add(ap)
            targets.append((nm, full))

    stack = [(root, max(1, depth))]
    while stack:
        if cancel is not None and cancel.is_set():
            break
        cur, d = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                if cancel is not None and cancel.is_set():
                    break
                try:
                    nm = e.name
                    low = nm.lower()
                    if e.is_dir(follow_symlinks=False):
                        if low in _SKIP_DIRS or low.startswith("."):
                            continue
                        if _is_reparse(e.path, e):
                            continue
                        scanned[0] += 1
                        if progress and scanned[0] % 400 == 0:
                            try:
                                progress(scanned[0], 0, "Finding games…")
                            except Exception:
                                pass
                        if is_game_dir(e.path):
                            if not (want and "folder" not in want):
                                _add(nm, e.path)
                                # nested games: a DLC/update folder living
                                # inside its base folder (one level only)
                                try:
                                    for _cn in os.listdir(e.path):
                                        _cf = os.path.join(e.path, _cn)
                                        if (os.path.isdir(_cf)
                                                and _cn.lower() not in _SKIP_DIRS
                                                and not _cn.startswith(".")
                                                and is_game_dir(_cf)):
                                            _add(_cn, _cf)
                                except OSError:
                                    pass
                            elif d > 1 and want:
                                # still look for inner pkg/image files when
                                # folder entries themselves are filtered out
                                stack.append((e.path, d - 1))
                        elif d > 1:
                            stack.append((e.path, d - 1))
                    elif e.is_file(follow_symlinks=False):
                        if _is_reparse(e.path, e):
                            continue
                        if not nm.lower().endswith(SUPPORTED_EXTS):
                            continue
                        if (want and os.path.splitext(nm)[1].lower()
                                .lstrip(".") not in want):
                            continue
                        _add(nm, e.path)
                except OSError:
                    continue
    return targets


_SPLIT_PART_RE = re.compile(r"^(?P<stem>.+?)_(?P<idx>\d+)\.pkg$", re.I)


def _split_part_info(name):
    m = _SPLIT_PART_RE.match(name or "")
    if not m:
        return None
    return m.group("stem"), int(m.group("idx"))


def group_split_targets(targets):
    """Collapse sibling 'stem_N.pkg' parts into one logical target.

    A 10-part PKG used to show up as 10 games, each with the full size.
    Returns [(name, primary_path, parts_or_None)]; parts are ordered by
    index and the primary path is the lowest part (normally _0.pkg).
    """
    out, groups = [], {}
    for nm, full in targets:
        base = os.path.basename(full)
        info = _split_part_info(base) if base.lower().endswith(".pkg") else None
        if not info:
            out.append((nm, full, None))
            continue
        stem, idx = info
        key = (os.path.normcase(os.path.dirname(os.path.abspath(full))),
               stem.lower())
        groups.setdefault(key, []).append((idx, full))
    for parts in groups.values():
        parts.sort(key=lambda x: (x[0], os.path.normcase(x[1])))
        if len(parts) == 1:
            fp = parts[0][1]
            out.append((os.path.basename(fp), fp, None))
        else:
            fp = parts[0][1]
            out.append((os.path.basename(fp), fp, [p for _, p in parts]))
    return out


def scan_folder(root, workers=8, progress=None, cache=None, save=True,
                sort="size", fmts=None, farsi_only=False, depth=3,
                fresh=False, cancel=None):
    """Scan for games: supported files + app-folder dirs. Parallel + cached.

    root: one folder path, or a list of them (e.g. all drives).
    workers: parallel parses (I/O-bound, threads are fine).
    progress(done, total, name): called from worker threads after each item;
      total == 0 means the "finding games" phase.
    cache: shared dict (loads its own if None). save: persist cache at end.
    sort: key into SORTS (size / title / added).
    fmts: iterable of format tags to keep (pkg/exfat/ffpfsc/ffpkg/folder),
          or None for all.
    farsi_only: keep only items whose file/folder name contains 'Farsi'.
    depth: folder levels to search (1 = top level, 2 = + subfolders, ...).
    fresh: ignore the disk cache and re-parse everything.
    cancel: optional threading.Event; scanning stops early when set.
    Multi-part packages (stem_0.pkg, stem_1.pkg, ...) are returned as ONE
    item with 'parts' and the summed size, never as N separate games.
    Returns (items, errors).
    """
    items, errors = [], []
    want = set(f.lower() for f in fmts) if fmts else None
    roots = [root] if isinstance(root, str) else list(root)
    targets = []
    for _rt in roots:
        if cancel is not None and cancel.is_set():
            break
        if not _rt or not os.path.isdir(_rt):
            errors.append(f"{_rt}: folder not found")
            continue
        if progress:
            try:
                progress(0, 0, f"Finding games in {_rt}…")
            except Exception:
                pass
        targets.extend(_collect_targets(_rt, max(1, depth), want,
                                        cancel=cancel, progress=progress))
    if progress and not (cancel is not None and cancel.is_set()):
        try:
            progress(0, 0, "Reading game info…")
        except Exception:
            pass
    grouped = group_split_targets(targets)
    total = len(grouped)
    if cache is None:
        cache = {} if fresh else _cache_load()
    done = [0]
    lock = _th.Lock()

    def one(entry):
        nm, full, parts = entry
        if cancel is not None and cancel.is_set():
            return nm, None
        if parts:
            total_sz, max_mt_ns, max_ct, stamp = 0, 0, 0.0, []
            for pp in parts:
                try:
                    st = os.stat(_long_path(pp))
                    total_sz += st.st_size
                    max_mt_ns = max(max_mt_ns, st.st_mtime_ns)
                    max_ct = max(max_ct, st.st_ctime)
                    stamp.append(f"{st.st_size}:{st.st_mtime_ns}")
                except OSError:
                    stamp.append("?")
            s = summarize(full, cache=cache,
                          key_extra="split:" + ",".join(stamp))
            if isinstance(s, dict) and "title" in s and "error" not in s:
                s["path"] = full
                s["parts"] = list(parts)
                s["part_count"] = len(parts)
                s["size"] = total_sz or s.get("size", 0)
                s["size_str"] = fmt_size(s["size"])
                if max_ct:
                    s["ctime"] = max_ct
                    s["mtime"] = max_mt_ns / 1e9
        else:
            s = summarize(full, cache=cache)
        with lock:
            done[0] += 1
            n = done[0]
        if progress:
            try:
                progress(n, total, nm)
            except Exception:
                pass
        return nm, s

    with _fut.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for nm, s in ex.map(one, grouped):
            if s is None:
                continue
            if "error" in s and "title" not in s:
                errors.append(f"{nm}: {s['error']}")
            elif farsi_only and not s.get("fa"):
                continue
            else:
                items.append(s)
    key_fn = SORTS.get(sort, SORTS["size"])[1]
    items.sort(key=key_fn)
    if save and not (cancel is not None and cancel.is_set()):
        _cache_save(cache)
    return items, errors


def sanitize_filename_part(s, limit=120):
    """Make a string safe for a Windows file/folder name. Never raises."""
    try:
        s = str(s or "")
    except Exception:
        return ""
    s = "".join(ch if ch not in '<>:"/\\|?*' and ord(ch) >= 32 else " "
                for ch in s)
    s = " ".join(s.split())
    s = s.strip(" .")
    if len(s) > limit:
        s = s[:limit].rstrip(" .")
    return s


_REGION_SHORT = {"Europe": "EU", "Americas": "US", "Japan": "JP", "Asia": "AS"}


def normalize_version(ver):
    """Clean version for filenames: '04.040.100' -> '4.40.100'.

    First segment always unpadded; other segments only unpadded when
    longer than 2 chars (keeps conventional '1.06' / '1.00').
    Same as pkg-viewer. Never raises.
    """
    try:
        segs = str(ver).strip().split(".")
        out = []
        for i, s in enumerate(segs):
            s = s.strip()
            if s.isdigit() and (i == 0 or len(s) > 2):
                s = str(int(s))
            if s != "":
                out.append(s)
        return ".".join(out)
    except Exception:
        try:
            return str(ver).strip()
        except Exception:
            return ""


NAME_PARTS = (("title", "Title"), ("tid", "Title ID"),
               ("ver", "Version"), ("region", "Region"))


def build_clean_name_from_item(it, parts=None):
    """Title - TID - vVersion - Region (same as pkg-viewer).

    parts: optional {title, tid, ver, region} bools to pick components.
    All on by default.
    """
    _pon = {"title": True, "tid": True, "ver": True, "region": True}
    if parts:
        try:
            _pon.update(parts)
        except Exception:
            pass
    try:
        title = str(it.get("title") or "").strip()
        tid = str(it.get("title_id") or "").strip()
        ver = str(it.get("version") or "").strip()
        if ver[:1].lower() == "v":
            ver = ver[1:]
        ver = normalize_version(ver)
        region = str(it.get("region") or "").strip()
        region = _REGION_SHORT.get(region, region)
        out = []
        if title and title != "-" and _pon.get("title"):
            out.append(title)
        if tid and tid != "-" and tid != title and _pon.get("tid"):
            out.append(tid)
        if ver and ver != "-" and _pon.get("ver"):
            out.append("v" + ver)
        if region and region != "-" and _pon.get("region"):
            out.append(region)
        if not out:
            return ""
        return sanitize_filename_part(" - ".join(out))
    except Exception:
        return ""


DEFAULT_NAME_TEMPLATE = "{title} - {tid} - {vver} - {region}"
NAME_TOKENS_HINT = "{title}  {tid}  {ver}  {vver}  {region}"


def build_name_from_template(it, pattern=None, parts=None):
    """Filename base rendered from a user pattern. Never raises.

    Tokens: {title}, {tid}, {ver} ('1.02'), {vver} ('v1.02'), {region}.
    parts: optional {title, tid, ver, region} bools — a False one blanks
    its token (the old 'Include' ticks), whatever the pattern order is.
    An empty token (or a '-' value) disappears together with the
    separator / bracket that hosted it, so the default pattern degrades
    cleanly for DLC dumps that have no region or version.
    """
    import re as _re
    pat = str(pattern or "").strip() or DEFAULT_NAME_TEMPLATE
    _pon = {"title": True, "tid": True, "ver": True, "region": True}
    if parts:
        try:
            for _k in _pon:
                if _k in parts:
                    _pon[_k] = bool(parts[_k])
        except Exception:
            pass
    try:
        title = str(it.get("title") or "").strip()
        title = "" if title == "-" else title
        tid = str(it.get("title_id") or "").strip()
        tid = "" if tid == "-" or tid == title else tid
        ver = str(it.get("version") or "").strip()
        if ver[:1].lower() == "v":
            ver = ver[1:]
        ver = "" if ver == "-" else normalize_version(ver)
        region = str(it.get("region") or "").strip()
        region = "" if region == "-" else _REGION_SHORT.get(region, region)
        if not _pon["title"]:
            title = ""
        if not _pon["tid"]:
            tid = ""
        if not _pon["ver"]:
            ver = ""
        if not _pon["region"]:
            region = ""
        pat = _re.sub(r"[vV]\{ver\}", "{vver}", pat)
        vals = {"title": title, "tid": tid, "ver": ver,
                "vver": ("v" + ver) if ver else "", "region": region}
        out = pat
        for _k, _v in vals.items():
            out = out.replace("{" + _k + "}", _v)
        # a missing token must not leave '()' / '[]' / '{unknown}' behind
        out = _re.sub(r"\(\s*\)|\[\s*\]", "", out)
        out = _re.sub(r"\{[^{}]*\}", "", out)
        # nor a run of separators ('Title -  -  - EU' -> 'Title - EU')
        out = _re.sub(r"(?:\s*[-_|/]\s*){2,}", " - ", out)
        out = _re.sub(r"\s{2,}", " ", out).strip(" -_|./\\")
        return sanitize_filename_part(out)
    except Exception:
        return ""


def _app_dir():
    """Folder the app lives in (exe dir when frozen, else script dir).

    All logs go here — never the current working directory, so running
    from another folder (or a shortcut with a different Start-in) can
    not scatter or 'lose' logs.
    """
    try:
        import sys as _sys
        if getattr(_sys, "frozen", False):
            return os.path.dirname(os.path.abspath(_sys.executable))
    except Exception:
        pass
    return os.path.dirname(os.path.abspath(__file__))


def _log_path(prefix):
    import datetime as _dt
    d = os.path.join(_user_data_dir(), "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = _app_dir()
    return os.path.join(d, f"{prefix}_{_dt.datetime.now():%Y%m%d_%H%M%S}.log")


def default_batch_log():
    return _log_path("batch_rename")


def _organize_group_key(it):
    """Group base + DLC + updates of the same game together.

    Title ID is the anchor (CUSA/PPSA/NP..): DLC and patches share the
    base game's ID. Falls back to normalized title when ID is missing.
    """
    tid = str(it.get("title_id") or "").strip().upper()
    if tid and tid != "-":
        return ("id", tid)
    title = str(it.get("title") or "").strip().lower()
    return ("title", " ".join(title.split()) or "unknown")


def _organize_folder_name(group_items):
    """Subfolder name for one game group: 'Title - TID' of its base game."""
    base = None
    for it in group_items:
        if (it.get("ptype") or "") == "game":
            base = it
            break
    base = base or group_items[0]
    title = str(base.get("title") or "").strip()
    tid = str(base.get("title_id") or "").strip()
    # unparseable headers fall back to the filename as title, extension
    # included — never let a file extension leak into a folder name
    import re as _re
    title = _re.sub(r"\.(pkg|iso|exfat|ffpfsc|ffpkg)$", "", title, flags=_re.I)
    if tid and tid != "-" and tid != title:
        name = f"{title} - {tid}"
    else:
        name = title or tid or "Unknown Game"
    name = sanitize_filename_part(name, limit=120)
    return name or "Unknown Game"


def _long_path(p):
    """Windows long-path safe form (\\\\?\\ prefix). Never raises."""
    try:
        ap = os.path.abspath(p)
        if os.name == "nt" and not ap.startswith("\\\\?\\"):
            if ap.startswith("\\\\"):
                return "\\\\?\\UNC\\" + ap[2:]
            return "\\\\?\\" + ap
        return ap
    except Exception:
        return p


def _organize_type_dir(ptype):
    """Subfolder inside a game folder by package type."""
    if (ptype or "") == "patch":
        return "Updates"
    if (ptype or "") == "dlc":
        return "DLC"
    return "Base"


def pkg_signature(path):
    """'official' / 'fpkg' / '' from the PKG header. Never raises.

    Retail (signed) headers carry the high bit at u32be@0x04
    (0x83000001); fakes built for jailbroken consoles have 0x00000001.
    PS5 FIH uses hdr[5] (0x80 = official). LIH is a scene backport
    wrapper (no retail issuer) — always fake. Split parts (*_N.pkg)
    have no header — resolved via the sibling _0 file.
    """
    import re as _re
    import struct as _st
    try:
        if not path or os.path.isdir(path):
            return ""
        if os.path.splitext(path)[1].lower() != ".pkg":
            return ""
        _p = path
        if _re.search(r"_\d+\.pkg$", os.path.basename(_p), _re.I):
            _sib = os.path.join(os.path.dirname(_p),
                                _re.sub(r"_\d+\.pkg$", "_0.pkg",
                                        os.path.basename(_p), flags=_re.I))
            if os.path.isfile(_sib):
                _p = _sib
            else:
                return ""
        with open(_long_path(_p), "rb") as fh:
            _h = fh.read(8)
        if len(_h) < 8:
            return ""
        if _h[:4] == b"\x7fFIH":
            return "official" if _h[5] == 0x80 else "fpkg"
        if _h[:4] == b"\x7fLIH":
            return "fpkg"
        if _h[:4] == b"\x7fCNT":
            return ("official"
                    if _st.unpack_from(">I", _h, 4)[0] & 0x80000000
                    else "fpkg")
        return ""
    except Exception:
        return ""


SIG_LABEL = {"official": "Official PKG", "fpkg": "FPKG"}
IMAGE_KIND = "Images"

IMAGE_FMTS = ("iso", "exfat", "ffpfsc", "ffpkg", "folder")


def is_official_pkg(it):
    """True for retail-signed (official) packages. Never raises.

    Official pkgs keep their original content-ID filenames: the PS4
    only accepts a split set (_0.._N) when every part shares one stem,
    so these files are NEVER renamed (and wrong names get repaired).
    Proven by header signature; split parts resolve via their _0
    sibling; anything already placed under 'Official PKG/' counts too.
    """
    try:
        if isinstance(it, dict):
            _s = it.get("sig")
            if _s == "official":
                return True
            if _s:
                return False
            _p = it.get("path") or ""
        else:
            _p = it
        if not _p or os.path.isdir(_p):
            return False
        try:
            _parts = os.path.dirname(
                os.path.abspath(_p)).split(os.sep)
            if any(x.strip().lower() == SIG_LABEL["official"].lower()
                   for x in _parts):
                return True
        except Exception:
            pass
        return pkg_signature(_p) == "official"
    except Exception:
        return False


def official_rename_repairs(dirs):
    """Find provable official-PKG name repairs under *dirs*.

    Returns (pairs, notes): pairs = [(old, new)] safe to rename (absolute
    paths), notes = human-readable lines for everything left alone.

    All parts of a split package must share one stem (<stem>_0.pkg …
    <stem>_N.pkg) — the PS4 / PS5 installer rejects a split set whose parts
    do not share the same stem. Repaired situations (each proven from the
    folder + the file's own retail header where a header exists):

    1. A pretty-renamed file carries the Content ID in its retail header
       and a split set in the same folder is missing its _0 (the classic
       "renamed _0.pkg back to a friendly name" case), or a lone full 4 GiB
       chunk renamed to a friendly name.
    2. A stray part <wrong-stem>_<N>.pkg (no _0 of its own) whose index N
       is not used by any part of one official set in the folder: renamed
       to <stem>_<N>.pkg. This is the "one of the middle/last parts was
       renamed by hand" case — works for ANY part (not just _0) and for
       several corrupted parts at once. If several official sets could own
       the part, the stem with the longest common prefix wins, otherwise
       it is reported as ambiguous and left alone.
    3. A split-named _0 of a broken set (<wrong-stem>_0.pkg): its own
       retail header proves which set it belongs to (Content ID, Title ID
       and role), and it is renamed to <stem>_0.pkg.

    Nothing unprovable is ever touched. Copy-suffixed names such as
    "<stem>_4 - Copy.pkg" or "<stem>_4 (1).pkg" are treated like any other
    stray part (the copy suffix is dropped when the name is repaired).
    """
    import re as _re
    pairs, notes = [], []
    seen_targets = set()

    def _target_ok(newp):
        k = os.path.normcase(os.path.abspath(newp))
        return k not in seen_targets and not os.path.lexists(_long_path(newp))

    _part_re = _re.compile(r"^(.*)_(\d+)(?:\s*-\s*Copy(?:\s*\(\d+\))?|\s*\(\d+\))?\.pkg$", _re.I)

    def _common_prefix(a, b):
        n = min(len(a), len(b))
        i = 0
        while i < n and a[i].lower() == b[i].lower():
            i += 1
        return i

    def _pick_broken_set(cands, fname, role=None):
        """Pick which broken set (missing _0) a renamed file belongs to.
        Prefers role consistency, then the longest common prefix (>= 24
        chars, strictly best); otherwise None (ambiguous -> left alone)."""
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        if role is not None:
            _by_role = [s for s in cands
                        if bool(_re.search(r"-A\d+-V\d+$", s, _re.I)) == (role == "patch")]
            if len(_by_role) == 1:
                return _by_role[0]
        scored = sorted(((_common_prefix(fname, s), s) for s in cands),
                        key=lambda x: (x[0], x[1].lower()), reverse=True)
        if scored[0][0] >= 24 and scored[0][0] > scored[1][0]:
            return scored[0][1]
        return None

    seen_dirs = set()
    for _d in dirs or []:
        try:
            _ad = os.path.abspath(_d)
        except Exception:
            continue
        if not _ad or _ad in seen_dirs:
            continue
        seen_dirs.add(_ad)
        if not os.path.isdir(_ad):
            continue
        try:
            _files = sorted(f for f in os.listdir(_ad)
                            if f.lower().endswith(".pkg")
                            and os.path.isfile(_long_path(os.path.join(_ad, f))))
        except OSError:
            continue
        # stem -> {index: filename}; singles = non split-named files
        parts, singles = {}, []
        for _fn in _files:
            _m = _part_re.match(_fn)
            if _m:
                try:
                    _idx = int(_m.group(2))
                except Exception:
                    continue
                parts.setdefault(_m.group(1), {})[_idx] = _fn
            elif not _re.search(r"-A\d+-V\d+", _fn, _re.I):
                # full-descriptor singles (updates, -DP deltas) already
                # carry original names — only pretty names are suspects
                singles.append(_fn)

        _sig_cache = {}

        def _sig(fn):
            if fn not in _sig_cache:
                try:
                    _sig_cache[fn] = pkg_signature(os.path.join(_ad, fn))
                except Exception:
                    _sig_cache[fn] = ""
            return _sig_cache[fn]

        def _read_meta(fn):
            """Header facts of a single (complete) package file: (sig, cid, tid, role)."""
            try:
                _p = os.path.join(_ad, fn)
                _r = parse_pkg(_p)
                _rows = dict(_r.get("rows", [])) if isinstance(_r, dict) else {}
                return (_sig(fn),
                        (_rows.get("Content ID", "") or "").strip(),
                        (_rows.get("Title ID", "") or "").strip(),
                        norm_ptype(_rows.get("Type", "")))
            except Exception:
                return ("", "", "", "")

        planned = {}            # (stem, idx) -> source filename planned to move there
        used_src = set()        # source filenames already planned for a rename
        missing = {s: sorted(ns) for s, ns in parts.items() if 0 not in ns}

        # ---------- 1) pretty-renamed files that are really a missing _0 ----------
        for _fn in sorted(singles):
            if _fn in used_src:
                continue
            _sigv, _cid, _tid, _role = _read_meta(_fn)
            if _sigv != "official" or not _cid or not _tid:
                if _sigv == "":
                    notes.append("%s: unreadable, left alone" % _fn)
                continue
            _cands = []
            for _stem in missing:
                _su = _stem.upper()
                if _tid.upper() not in _su or not _su.startswith(_cid.upper()):
                    continue
                _cands.append(_stem)
            _chosen = _pick_broken_set(_cands, _fn, _role)
            if _chosen is None:
                if not _cands and _role == "game":
                    # lone full-chunk base _0 (its set was never downloaded):
                    # retail always names the first/only chunk
                    # <content-id>_0.pkg, proven by header + size
                    try:
                        _sz = os.path.getsize(_long_path(os.path.join(_ad, _fn)))
                    except OSError:
                        _sz = -1
                    if _sz == 4294967296:
                        _new = os.path.join(_ad, _cid + "_0.pkg")
                        if _target_ok(_new):
                            pairs.append((os.path.join(_ad, _fn), _new))
                            seen_targets.add(os.path.normcase(os.path.abspath(_new)))
                            used_src.add(_fn)
                            continue
                notes.append("%s: %s, left alone"
                             % (_fn, "no matching set" if not _cands
                                else "ambiguous (%d sets)" % len(_cands)))
                continue
            _stem = _chosen
            _new = os.path.join(_ad, _stem + "_0.pkg")
            if not _target_ok(_new):
                notes.append("%s: target exists, left alone" % _fn)
                continue
            pairs.append((os.path.join(_ad, _fn), _new))
            seen_targets.add(os.path.normcase(os.path.abspath(_new)))
            used_src.add(_fn)
            planned[(_stem, 0)] = _fn
            del missing[_stem]

        # ---------- 2) split-named _0 of a broken set (e.g. wrongstem_0.pkg) ----------
        for _tstem, _tp in list(parts.items()):
            if set(_tp.keys()) != {0} or _tstem in missing:
                continue
            _fn = _tp[0]
            if _fn in used_src:
                continue
            _sigv, _cid, _tid, _role = _read_meta(_fn)
            if _sigv != "official" or not _cid or not _tid:
                continue
            _cands = []
            for _stem in missing:
                if _stem == _tstem:
                    continue
                _su = _stem.upper()
                if _tid.upper() not in _su or not _su.startswith(_cid.upper()):
                    continue
                _cands.append(_stem)
            _chosen = _pick_broken_set(_cands, _fn, _role)
            if _chosen is not None:
                _stem = _chosen
                _new = os.path.join(_ad, _stem + "_0.pkg")
                if _target_ok(_new):
                    pairs.append((os.path.join(_ad, _fn), _new))
                    seen_targets.add(os.path.normcase(os.path.abspath(_new)))
                    used_src.add(_fn)
                    planned[(_stem, 0)] = _fn
                    del missing[_stem]
                    del parts[_tstem]
                else:
                    notes.append("%s: target exists, left alone" % _fn)
            elif len(_cands) > 1:
                notes.append("%s: matches %d broken sets, left alone"
                             % (_fn, len(_cands)))

        # ---------- 3) stray parts whose stem differs from their official set ----------
        def _has(stem, idx):
            return idx in parts.get(stem, {}) or (stem, idx) in planned

        def _fn_for(stem, idx):
            return parts.get(stem, {}).get(idx) or planned.get((stem, idx))

        def _is_official_set(stem):
            fn0 = _fn_for(stem, 0)
            return bool(fn0) and _sig(fn0) == "official"

        official_sets = [s for s in parts if _is_official_set(s)]
        strays = []
        for _tstem, _tp in parts.items():
            if 0 in _tp:
                continue
            if any(st == _tstem for (st, _i) in planned):
                continue
            if all(fn in used_src for fn in _tp.values()):
                continue
            strays.append(_tstem)

        for _tstem in sorted(strays, key=str.lower):
            _tp = parts[_tstem]
            _tidx = sorted(_tp.keys())
            if any(_tp[k] in used_src for k in _tidx):
                continue
            # a stray part can only fill a gap inside an official set, or be the
            # next part right after its last part (k <= max_index + 1); indices
            # already owned by a set make that set ineligible
            _cands = []
            for _s in official_sets:
                _used_idx = set(parts.get(_s, {}).keys()) | {i for (st, i) in planned if st == _s}
                if not _used_idx:
                    continue
                _mx = max(_used_idx)
                if any((k in _used_idx) or (k > _mx + 1) for k in _tidx):
                    continue
                _cands.append(_s)
            if not _cands:
                notes.append("%s: part(s) %s do not fill a gap in an official set, left alone"
                             % (_tstem, ",".join("_%d" % k for k in _tidx)))
                continue
            chosen = None
            if len(_cands) == 1:
                chosen = _cands[0]
            else:
                _scored = sorted(((_common_prefix(_tstem, s), s) for s in _cands),
                                 reverse=True)
                if _scored[0][0] >= 24 and (_scored[0][0] > _scored[1][0]):
                    chosen = _scored[0][1]
            if chosen is None:
                notes.append("%s: part(s) %s match %d official sets, left alone"
                             % (_tstem, ",".join("_%d" % k for k in _tidx), len(_cands)))
                continue
            # plan every part of the stray stem; skip (with a note) any blocked target
            _todo = []
            for k in _tidx:
                _new = os.path.join(_ad, "%s_%d.pkg" % (chosen, k))
                if not _target_ok(_new):
                    notes.append("%s: target exists, left alone" % _tp[k])
                    continue
                _todo.append((k, _new))
            for k, _new in _todo:
                _fn = _tp[k]
                pairs.append((os.path.join(_ad, _fn), _new))
                seen_targets.add(os.path.normcase(os.path.abspath(_new)))
                used_src.add(_fn)
                planned[(chosen, k)] = _fn
    return pairs, notes


# ---------------- organize layouts: generic presets, official != fpkg ----------------
# A "kind" bucket always separates retail Official PKG from FPKG and keeps
# image formats in their own folders:
#   Official PKG · FPKG · ISO · exFAT · FFPFSC · FFPKG · App Folder
# Every built-in preset and every custom pattern carries {kind}, so an official
# package can never land in the same folder as an FPKG (or an image).
ORGANIZE_PRESETS = (
    ("per_game", "Per Game"),
    ("by_kind", "By Kind"),
    ("by_type", "By Type"),
    ("shelf", "A-Z Shelf"),
    ("flat", "Flat by Console"),
    ("custom", "Custom Pattern"),
)
ORGANIZE_PRESET_IDS = tuple(p[0] for p in ORGANIZE_PRESETS)
DEFAULT_ORGANIZE_PRESET = "per_game"
DEFAULT_LIBRARY_FOLDER = "Game Library"
ORGANIZE_PRESET_PATTERNS = {
    "per_game": "{console}/{game}/{kind}",
    "by_kind": "{console}/{kind}/{game}",
    "by_type": "{console}/{type}/{kind}",
    "shelf": "{console}/{letter}/{game}/{kind}",
}
ORGANIZE_TOKENS = (
    ("console", "PS5 / PS4 / PS3"),
    ("kind", "Official PKG / FPKG / ISO / exFAT / FFPFSC / FFPKG / App Folder"),
    ("format", "PKG / ISO / exFAT / FFPFSC / FFPKG / App Folder"),
    ("type", "Games / Updates / DLC"),
    ("game", "Game folder - Title - TID"),
    ("letter", "A-Z or #"),
    ("region", "US / EU / JP / AS / Other"),
    ("title", "Game title"),
    ("tid", "Title ID"),
)
_FORMAT_KIND = {
    "iso": "ISO", "exfat": "exFAT", "ffpfsc": "FFPFSC",
    "ffpkg": "FFPKG", "folder": "App Folder",
}


def normalize_organize_preset(mode):
    """Map a preset id (or an old split/per_game value) to a preset id."""
    m = str(mode or "").strip().lower().replace("-", "_").replace(" ", "_")
    if m in ORGANIZE_PRESET_IDS:
        return m
    if m in ("split", "standard", "by_format", "format"):
        return "by_kind"
    if m in ("pergame",):
        return "per_game"
    if m in ("alphabet", "alphabetical", "az", "a_z"):
        return "shelf"
    if m in ("by_console", "console", "flat_by_console"):
        return "flat"
    if m in ("custom_pattern", "pattern"):
        return "custom"
    return DEFAULT_ORGANIZE_PRESET


def normalize_library_folder(name):
    """Folder-safe top-level library folder name (never a path)."""
    s = str(name if name is not None else "").strip()
    s = sanitize_filename_part(s, limit=80)
    if not s or s in (".", ".."):
        return DEFAULT_LIBRARY_FOLDER
    return s


def organize_kind(it):
    """Bucket that separates Official PKG from FPKG and images by format."""
    fmt = str((it or {}).get("fmt") or "").strip().lower()
    if fmt in _FORMAT_KIND:
        return _FORMAT_KIND[fmt]
    sig = str((it or {}).get("sig") or "").strip().lower()
    if sig == "official":
        return "Official PKG"
    return "FPKG"


def normalize_organize_pattern(pattern):
    """Validate/normalize a custom folder pattern. Returns (clean, error).

    Segments are separated by '/', e.g. '{console}/{game}/{kind}'.
    Every custom pattern MUST contain {kind} so official PKGs can never be
    mixed with FPKG (or images) in one folder.
    """
    import re as _re
    raw = str(pattern or "").strip().replace("\\", "/")
    if not raw:
        return "", "Pattern is empty. Example: {console}/{game}/{kind}"
    if len(raw) > 200:
        return "", "Pattern is too long (max 200 characters)."
    allowed = {k for k, _ in ORGANIZE_TOKENS}
    unknown = sorted({t.strip().lower() for t in _re.findall(r"\{([^{}]*)\}", raw)
                      if t.strip().lower() not in allowed})
    if unknown:
        return "", "Unknown token(s): " + ", ".join("{%s}" % x for x in unknown)
    stripped = _re.sub(r"\{[^{}]*\}", "", raw)
    if "{" in stripped or "}" in stripped:
        return "", "Unbalanced braces in pattern."
    segs = [s.strip() for s in raw.split("/") if s.strip()]
    if not segs:
        return "", "Pattern is empty. Example: {console}/{game}/{kind}"
    if len(segs) > 8:
        return "", "Pattern has too many levels (max 8)."
    fixed = []
    for s in segs:
        fixed.append(_re.sub(
            r"\{([^{}]*)\}",
            lambda m: "{" + m.group(1).strip().lower() + "}", s))
    clean = "/".join(fixed)
    if "{kind}" not in clean:
        return "", ("The pattern must contain {kind} - it keeps Official PKG "
                    "separate from FPKG.")
    return clean, ""


def organize_layout_spec(mode="per_game", pattern=None, folder_name=None):
    """Resolve a preset id + optional custom pattern + library folder name."""
    preset = normalize_organize_preset(mode)
    if preset == "custom":
        pat, err = normalize_organize_pattern(pattern)
        if err:
            raise ValueError(err)
    elif preset == "flat":
        pat = "{console}/{kind}"
    else:
        pat = ORGANIZE_PRESET_PATTERNS[preset]
    return {"preset": preset, "pattern": pat,
            "folder_name": normalize_library_folder(folder_name)}


def _organize_token_value(it, token, kind, game_name):
    if token == "console":
        return console_of(it).upper()
    if token == "kind":
        return kind
    if token == "format":
        fmt = str(it.get("fmt") or "").lower()
        return "PKG" if fmt == "pkg" else kind
    if token == "type":
        return {"patch": "Updates", "dlc": "DLC"}.get(ptype_of(it), "Games")
    if token == "game":
        return game_name
    if token == "letter":
        c = (game_name or "?")[:1].upper()
        return c if "A" <= c <= "Z" else "#"
    if token == "region":
        r = str(it.get("region") or "").strip()
        if not r or r == "-":
            return "Other"
        return sanitize_filename_part(_REGION_SHORT.get(r, r), limit=24) or "Other"
    if token == "title":
        t = str(it.get("title") or "").strip()
        t = "" if t == "-" else t
        return sanitize_filename_part(t, limit=80) or "Unknown"
    if token == "tid":
        t = str(it.get("title_id") or "").strip()
        t = "" if t == "-" else t
        return sanitize_filename_part(t, limit=32) or "Unknown"
    return ""


def _organize_resolve_pattern(pattern, it, kind, game_name):
    import re as _re
    segs = []
    for raw in str(pattern or "").split("/"):
        s = raw.strip()
        if not s:
            continue
        out = _re.sub(
            r"\{([^{}]+)\}",
            lambda m: _organize_token_value(it, m.group(1).strip().lower(),
                                           kind, game_name), s)
        out = sanitize_filename_part(out, limit=120)
        if out:
            segs.append(out)
    return segs


def _organize_dest_dir(it, base_root, spec, unique_fn):
    """Exact target folder for one item under a layout spec. Pure: never
    touches the disk. *spec* comes from organize_layout_spec()."""
    kind = organize_kind(it)
    cons = console_of(it).upper()
    key = _organize_group_key(it)
    game = unique_fn((cons,), key)
    preset = spec.get("preset") or DEFAULT_ORGANIZE_PRESET
    if preset == "flat":
        return os.path.join(base_root, cons, kind)
    pattern = spec.get("pattern") or ""
    segs = _organize_resolve_pattern(pattern, it, kind, game)
    has_type = "{type}" in pattern
    has_game = "{game}" in pattern
    if has_type:
        # explicit Games / Updates / DLC folders from the {type} token;
        # DLC without {game} is still grouped under its game folder
        if ptype_of(it) == "dlc" and not has_game:
            segs.append(game)
    else:
        # base files sit directly in the leaf; updates / DLC get subfolders
        pt = ptype_of(it)
        if pt == "patch":
            segs.append("Updates")
        elif pt == "dlc":
            segs.append("DLC")
            if not has_game:
                segs.append(game)
    return os.path.join(base_root, *segs) if segs else base_root


def organize_plan(items, dest_root, folder_name="Game Library", mode="per_game",
                  pattern=None):
    """Dry-run organizer: computes EVERY folder and file move and touches
    nothing on disk.

    Generic presets (official PKG and FPKG are ALWAYS separated by {kind};
    images/app folders use their own kind bucket ISO / exFAT / FFPFSC /
    FFPKG / App Folder):
      per_game  PS3|PS4|PS5/<Game>/<Kind>/  base files; Updates/ and DLC/ inside
      by_kind   PS3|PS4|PS5/<Kind>/<Game>/  base files; Updates/ and DLC/ inside
      by_type   PS3|PS4|PS5/Games|Updates/<Kind>/  flat;
                DLC -> PS3|PS4|PS5/DLC/<Kind>/<Game>/
      shelf     PS3|PS4|PS5/<Letter>/<Game>/<Kind>/  + Updates/ and DLC/
      flat      PS3|PS4|PS5/<Kind>/  every file flat
      custom    any pattern containing {kind}, e.g. '{console}/{game}/{kind}'.
                With {type}: Games/Updates/DLC folders at {type}; DLC without
                {game} is grouped under <Game>. Without {type}: base files in
                the leaf, updates -> Updates/, DLC -> DLC/[<Game>/].
    folder_name: top-level folder under dest_root (default 'Game Library').
    mode may also be an old value: 'split' maps to by_kind, 'per_game' stays.

    The plan reports, per item:
      status: ready | same (already organized) | conflict | missing
      reason: human-readable explanation for anything not ready
      target_dir, moves: [(source, destination)] for every file/part,
      group: destination game folder name, files, size.

    Conflict rules (nothing is moved for a conflicting item):
      * target already exists (file or folder)
      * two selected items would land on the same file name
      * a split part is missing on disk
      * destination is on another drive than the source
      * a folder item contains an item that cannot be moved (so nothing
        silently rides along with a parent folder move).
    """
    spec = organize_layout_spec(mode, pattern=pattern, folder_name=folder_name)
    mode = spec["preset"]
    folder_name = spec["folder_name"]
    dest_root = os.path.abspath(dest_root) if dest_root else ""
    base_root = os.path.join(dest_root, folder_name) if dest_root else folder_name
    drv = os.path.splitdrive(base_root)[0].upper() if base_root else ""
    items = [it for it in (items or []) if isinstance(it, dict)]
    groups = {}
    for it in items:
        groups.setdefault(_organize_group_key(it), []).append(it)
    group_dir = {}
    for key in sorted(groups, key=lambda k: _organize_folder_name(groups[k]).lower()):
        group_dir[key] = _organize_folder_name(groups[key])
    used_kind = {}

    def _unique(scope, key):
        gk = (scope, key)
        if gk in used_kind:
            return used_kind[gk]
        want, i = group_dir.get(key, "Unknown Game"), 2
        taken = {nm.lower() for (sc, _k2), nm in used_kind.items()
                 if sc == scope}
        gname = want
        while gname.lower() in taken:
            gname = f"{want} ({i})"
            i += 1
        used_kind[gk] = gname
        return gname

    # deepest paths first: a DLC/update folder nested inside a base folder is
    # planned (and later moved) before its parent folder moves away
    ordered = sorted(items, key=lambda it: (
        len(os.path.abspath(it.get("path") or "").split(os.sep)),
        (it.get("path") or "").lower()), reverse=True)
    entries, seen_src, planned_dst = [], set(), {}
    for it in ordered:
        old = it.get("path") or ""
        key = _organize_group_key(it)
        e = {"path": old, "title": it.get("title") or "-",
             "title_id": it.get("title_id") or "-",
             "console": console_of(it), "ptype": ptype_of(it),
             "fmt": (it.get("fmt") or "?").lower(),
             "sig": it.get("sig") or "", "size": int(it.get("size") or 0),
             "status": "ready", "reason": "", "target_dir": "", "moves": [],
             "files": 0, "group": group_dir.get(key, "Unknown Game")}
        entries.append(e)
        ns = os.path.normcase(os.path.abspath(old)) if old else ""
        if ns:
            if ns in seen_src:
                e["status"] = "missing"
                e["reason"] = "duplicate entry in selection"
                continue
            seen_src.add(ns)
        if not old or not os.path.lexists(_long_path(old)):
            e["status"] = "missing"
            e["reason"] = "file not found"
            continue
        if drv:
            sd = os.path.splitdrive(os.path.abspath(old))[0].upper()
            if sd and sd != drv:
                e["status"] = "conflict"
                e["reason"] = f"source is on another drive ({sd})"
                continue
        # signature detection (same rule as before; cached on the item)
        if (e["fmt"] not in IMAGE_FMTS) and not e["sig"] and os.path.isfile(_long_path(old)):
            try:
                e["sig"] = pkg_signature(old) or ""
            except Exception:
                e["sig"] = ""
        probe = dict(it)
        probe["sig"] = e["sig"]
        e["kind"] = organize_kind(probe)
        target_dir = _organize_dest_dir(probe, base_root, spec, _unique)
        e["target_dir"] = target_dir
        srcs = list(it.get("parts") or [old])
        e["files"] = len(srcs)
        missing_parts = [sp for sp in srcs if not os.path.lexists(_long_path(sp))]
        if missing_parts:
            e["status"] = "missing"
            e["reason"] = (("part not found: " if len(srcs) > 1 else "file not found: ")
                           + os.path.basename(missing_parts[0]))
            continue
        if os.path.lexists(_long_path(target_dir)) and not os.path.isdir(_long_path(target_dir)):
            e["status"] = "conflict"
            e["reason"] = "target folder path is a file"
            continue
        moves, conflict, same_dir = [], "", True
        for sp in srcs:
            np = os.path.join(target_dir, os.path.basename(sp.rstrip("/\\")))
            if os.path.normcase(os.path.abspath(sp)) == os.path.normcase(os.path.abspath(np)):
                continue
            same_dir = False
            nd = os.path.normcase(os.path.abspath(np))
            if nd in planned_dst:
                conflict = "another selected item also targets " + os.path.basename(np)
                break
            if os.path.lexists(_long_path(np)):
                conflict = "target exists: " + os.path.basename(np)
                break
            moves.append((sp, np))
        if conflict:
            e["status"] = "conflict"
            e["reason"] = conflict
            continue
        if same_dir or not moves:
            e["status"] = "same"
            e["reason"] = "already organized"
            continue
        for sp, np in moves:
            planned_dst[os.path.normcase(os.path.abspath(np))] = sp
        e["moves"] = moves

    # ---- nested sources: a folder move must never drag a blocked item along ----
    for _pass in range(8):
        changed = False
        folders = [(e, os.path.normcase(os.path.abspath(e["path"])))
                   for e in entries
                   if e["path"] and os.path.isdir(_long_path(e["path"]))]
        # 1) a ready folder must not contain an item that is not being moved
        for de, dn in folders:
            if de["status"] != "ready":
                continue
            for e in entries:
                if e is de or not e["path"] or e["status"] == "ready":
                    continue
                np = os.path.normcase(os.path.abspath(e["path"]))
                if np.startswith(dn + os.sep):
                    de["status"] = "conflict"
                    de["reason"] = ("contains an item that cannot be moved: %s (%s)"
                                    % (os.path.basename(e["path"]),
                                       e["reason"] or e["status"]))
                    changed = True
                    break
        # 2) ready items inside a blocked folder are blocked as well
        blocked = [(e, os.path.normcase(os.path.abspath(e["path"])))
                   for e in entries
                   if e["status"] == "conflict" and e["path"]
                   and os.path.isdir(_long_path(e["path"]))]
        for e in entries:
            if e["status"] != "ready" or not e["path"]:
                continue
            np = os.path.normcase(os.path.abspath(e["path"]))
            for _be, bn in blocked:
                if np.startswith(bn + os.sep):
                    e["status"] = "conflict"
                    e["reason"] = "inside a folder that cannot be moved"
                    changed = True
                    break
        if not changed:
            break

    ready = [e for e in entries if e["status"] == "ready"]
    summary = {
        "total": len(entries),
        "ready": len(ready),
        "same": sum(1 for e in entries if e["status"] == "same"),
        "conflict": sum(1 for e in entries if e["status"] == "conflict"),
        "missing": sum(1 for e in entries if e["status"] == "missing"),
        "files": sum(len(e["moves"]) for e in ready),
        "bytes": sum(e["size"] for e in ready),
        "groups": len({e["target_dir"] for e in ready}),
        "base_root": base_root,
    }
    return {"dest_root": dest_root, "base_root": base_root,
            "folder_name": folder_name, "mode": mode,
            "pattern": spec["pattern"],
            "items": entries, "summary": summary}


def organize_execute(plan, log_path=None, progress=None):
    """Execute a dry-run organize_plan() result with safety rails:

    * write-ahead log: the log file is written and fsync'd BEFORE the first
      move; if the process dies mid-run the log still lists every planned
      move, and revert only restores files that really moved. After a clean
      run the log is rewritten atomically with only the moves that happened.
    * never overwrites: the destination is re-checked right before each
      rename (os.rename fails instead of replacing an existing file).
    * per-item atomicity: every part of a split package (or a folder item) is
      moved together; if any part fails or fails verification (missing file /
      size mismatch), the parts already moved are renamed back and the item
      is reported as failed — no half-moved game is ever left behind.
    * verification: destination must exist after the move and a file's size
      must equal its pre-move size.
    * same-volume only: moves use os.rename; anything that would need a copy
      is refused (never deletes a source).

    Returns a JSON-friendly result dict (moves, updates, skipped, failed, log).
    """
    import datetime as _dt
    res = {"ok": False, "moved_files": 0, "moved_items": 0, "moves": [],
           "updates": [], "skipped": [], "failed": [], "log": ""}
    entries = plan.get("items") or []
    ready = [e for e in entries if e.get("status") == "ready"]
    for e in entries:
        st = e.get("status")
        if st == "ready":
            continue
        res["skipped"].append({"path": e.get("path") or "",
                               "title": e.get("title") or "",
                               "status": st or "skipped",
                               "reason": e.get("reason") or st or "skipped"})
    if not ready:
        return res
    lp = log_path or default_organize_log()

    def _write_log(final):
        tmp = lp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("# game-library organize %s  mode=%s\n"
                     % (_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        plan.get("mode", "per_game")))
            if plan.get("pattern"):
                fh.write("# pattern: %s\n" % plan.get("pattern"))
            fh.write("# base: %s\n" % plan.get("base_root", ""))
            if not final:
                fh.write("# STATUS running\n")
                for e in ready:
                    for o, n in e.get("moves") or []:
                        fh.write(f"{o}\t{n}\n")
            else:
                fh.write("# STATUS finished  moved=%d files / %d titles  skipped=%d  failed=%d\n"
                         % (res["moved_files"], res["moved_items"],
                            len(res["skipped"]), len(res["failed"])))
                for o, n in res["moves"]:
                    fh.write(f"{o}\t{n}\n")
                for s in res["skipped"]:
                    fh.write("# SKIP %s\t%s\n" % (s.get("path") or "", s.get("reason") or ""))
                for s in res["failed"]:
                    fh.write("# FAILED %s\t%s\n" % (s.get("path") or "", s.get("reason") or ""))
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except Exception:
                pass
        os.replace(tmp, lp)

    try:
        _write_log(False)
        res["log"] = lp
    except Exception:
        res["log"] = ""
        lp = None
    total = sum(len(e.get("moves") or []) for e in ready)
    done_n = [0]
    try:
        for e in ready:
            if progress:
                try:
                    progress(done_n[0], total, e.get("title") or os.path.basename(e.get("path") or ""))
                except Exception:
                    pass
            tdir = e.get("target_dir") or ""
            # a folder item must not move if something inside it failed earlier
            ep = e.get("path") or ""
            if ep and os.path.isdir(_long_path(ep)):
                epn = os.path.normcase(os.path.abspath(ep)) + os.sep
                child_fail = next((f for f in res["failed"]
                                   if os.path.normcase(os.path.abspath(f.get("path") or "")).startswith(epn)), None)
                if child_fail is not None:
                    res["failed"].append({"path": ep, "title": e.get("title") or "",
                                          "reason": "inside it, %s could not be moved" % os.path.basename(child_fail.get("path") or "")})
                    continue
            if os.path.lexists(_long_path(tdir)) and not os.path.isdir(_long_path(tdir)):
                res["failed"].append({"path": e.get("path") or "", "title": e.get("title") or "",
                                      "reason": "target folder path is a file"})
                continue
            try:
                os.makedirs(_long_path(tdir), exist_ok=True)
            except Exception as ex:
                res["failed"].append({"path": e.get("path") or "", "title": e.get("title") or "",
                                      "reason": "cannot create folder: %s" % ex})
                continue
            done, aborted = [], ""
            for sp, np in e.get("moves") or []:
                is_dir, want_size = False, None
                try:
                    if not os.path.lexists(_long_path(sp)):
                        aborted = "source vanished: " + os.path.basename(sp)
                        break
                    if os.path.lexists(_long_path(np)):
                        aborted = "target appeared: " + os.path.basename(np)
                        break
                    is_dir = os.path.isdir(_long_path(sp))
                    if not is_dir:
                        want_size = os.path.getsize(_long_path(sp))
                    os.rename(_long_path(sp), _long_path(np))
                except Exception as ex:
                    aborted = "move failed: %s" % ex
                    break
                if not os.path.lexists(_long_path(np)):
                    aborted = "verification failed: " + os.path.basename(np)
                    done.append((sp, np))      # remember so rollback can try
                    break
                if not is_dir:
                    try:
                        if os.path.getsize(_long_path(np)) != want_size:
                            aborted = "size mismatch after move: " + os.path.basename(np)
                            done.append((sp, np))
                            break
                    except OSError as ex:
                        aborted = "verification error: %s" % ex
                        done.append((sp, np))
                        break
                done.append((sp, np))
                done_n[0] += 1
                if progress:
                    try:
                        progress(done_n[0], total, os.path.basename(np))
                    except Exception:
                        pass
            if aborted:
                rb_err = ""
                for sp, np in reversed(done):
                    try:
                        if os.path.lexists(_long_path(np)) and not os.path.lexists(_long_path(sp)):
                            os.rename(_long_path(np), _long_path(sp))
                        if os.path.lexists(_long_path(np)):
                            rb_err += " · rollback left: " + os.path.basename(np)
                    except Exception as ex:
                        rb_err += " · rollback failed: %s" % ex
                res["failed"].append({"path": e.get("path") or "", "title": e.get("title") or "",
                                      "reason": aborted + rb_err})
                continue
            for sp, np in done:
                res["moves"].append([sp, np])
            res["moved_files"] += len(done)
            res["moved_items"] += 1
            dmap = dict(done)
            new_primary = dmap.get(e.get("path"))
            if new_primary is None and done:
                new_primary = done[0][1]
            if new_primary:
                res["updates"].append({"path": e.get("path") or "", "new_path": new_primary,
                                       "moves": [[sp, np] for sp, np in done],
                                       "sig": e.get("sig") or ""})
    finally:
        if lp:
            try:
                _write_log(True)
            except Exception:
                pass
    res["ok"] = res["moved_items"] > 0
    return res


def _organize_apply_updates(items, res):
    """Apply organize_execute() updates (new paths, parts, signature) to the
    scanned item dicts in place."""
    by_path = {}
    for it in items or []:
        if it.get("path"):
            by_path[os.path.normcase(os.path.abspath(it["path"]))] = it
    for up in res.get("updates") or []:
        old = up.get("path") or ""
        it = by_path.get(os.path.normcase(os.path.abspath(old)))
        if it is None and old in [x.get("path") for x in items or []]:
            it = next((x for x in items if x.get("path") == old), None)
        if it is None:
            continue
        dmap = {os.path.normcase(os.path.abspath(o)): n for o, n in up.get("moves") or []}
        it["path"] = up.get("new_path") or it.get("path")
        if it.get("parts"):
            it["parts"] = [dmap.get(os.path.normcase(os.path.abspath(pp)), pp)
                           for pp in it["parts"]]
        if up.get("sig"):
            it["sig"] = up["sig"]
        # keep the lookup map fresh for later updates in the same run
        by_path[os.path.normcase(os.path.abspath(it["path"]))] = it


def organize_by_game(items, dest_root, folder_name="Game Library",
                     progress=None, mode="per_game", pattern=None):
    """Plan + execute organizer (classic API used by the Tk window and CLI).

    Same layout and same (moved, skipped) return value as before, but backed
    by organize_plan()/organize_execute(): write-ahead log, verified moves,
    per-item rollback and strict conflict handling. Writes a revert log in
    %LOCALAPPDATA%\\Loopayeh\\GameLibrary\\logs. Updates item['path'],
    item['parts'] and item['sig'] in place.
    """
    plan = organize_plan(items, dest_root, folder_name=folder_name, mode=mode,
                         pattern=pattern)
    res = organize_execute(plan, log_path=default_organize_log(), progress=progress)
    _organize_apply_updates(items, res)
    moved = [(m[0], m[1]) for m in res["moves"]]
    skipped = [(s.get("path") or "", s.get("reason") or "") for s in res["skipped"]]
    for f in res["failed"]:
        skipped.append((f.get("path") or "", f.get("reason") or "failed"))
    return moved, skipped


def revert_log_plan(log_path):
    """Inspect a revert log without touching anything.

    Returns {pairs, entries:[{current, restore, status, reason}], kind,
             ready, skipped}. status is 'ready' or 'skip' (+ reason)."""
    pairs = parse_revert_log(log_path)
    entries = []
    for cur, rst in pairs or []:
        e = {"current": cur, "restore": rst, "status": "ready", "reason": ""}
        if os.path.normcase(cur) == os.path.normcase(rst):
            e["status"] = "skip"
            e["reason"] = "same path"
        elif not os.path.lexists(_long_path(cur)):
            e["status"] = "skip"
            e["reason"] = "current file not found"
        elif os.path.lexists(_long_path(rst)):
            e["status"] = "skip"
            e["reason"] = "restore target exists: " + os.path.basename(rst)
        entries.append(e)
    base = os.path.basename(log_path or "").lower()
    kind = "organize" if base.startswith("organize") else "rename"
    return {"pairs": pairs, "entries": entries, "kind": kind,
            "ready": sum(1 for e in entries if e["status"] == "ready"),
            "skipped": sum(1 for e in entries if e["status"] == "skip")}


def _prune_empty_organized_dirs(paths, base_root=None):
    """Remove now-empty folders of the organized tree only.

    * directories inside the log's recorded base folder (when it is not a
      drive root) are removed when empty, including the base folder itself;
    * legacy logs without a base still prune inside any 'Game Library' path.
    Never touches a drive root or anything outside those trees.
    """
    allowed = ""
    if base_root:
        try:
            ab = os.path.abspath(base_root).rstrip("\\/")
            if ab and os.path.dirname(ab) != ab:   # never a drive root
                allowed = os.path.normcase(ab)
        except Exception:
            allowed = ""
    cand = {}
    for p in paths or []:
        d = os.path.dirname(p)
        while d and os.path.dirname(d) != d:
            try:
                nd = os.path.normcase(os.path.abspath(d))
                inside = bool(allowed) and (nd == allowed or nd.startswith(allowed + os.sep))
                legacy = "game library" in [x.lower() for x in d.split(os.sep)]
                if inside or legacy:
                    cand[nd] = d
                d = os.path.dirname(d)
            except Exception:
                break
    for nd in sorted(cand, key=lambda x: (len(x), x.count(os.sep)), reverse=True):
        d = cand[nd]
        if allowed:
            # allowed tree is authoritative; don't climb above it via legacy
            if not (nd == allowed or nd.startswith(allowed + os.sep)):
                if not ("game library" in [x.lower() for x in d.split(os.sep)]):
                    continue
        try:
            if os.path.isdir(_long_path(d)) and not os.listdir(_long_path(d)):
                os.rmdir(_long_path(d))
        except Exception:
            pass


def _log_base_root(log_path):
    """Read the '# base:' line from an organize log ('' if absent)."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            for _ in range(8):
                line = fh.readline()
                if not line:
                    break
                if line.startswith("# base:"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return ""


def revert_from_log(log_path, kind=None):
    """Safely revert the moves recorded in *log_path*.

    * never overwrites: restore targets that already exist are skipped
    * organize logs are restored deepest-path-first
    * only empty folders inside a 'Game Library' tree are pruned afterwards
    Returns {ok, reverted, skipped, skip_samples, moves, msg, kind}.
    """
    vp = revert_log_plan(log_path)
    kind = kind or vp.get("kind") or "rename"
    ready = [(e["current"], e["restore"]) for e in vp["entries"] if e["status"] == "ready"]
    skipped = [(e["current"], e["reason"]) for e in vp["entries"] if e["status"] == "skip"]
    if kind == "organize":
        ready = sorted(ready, key=lambda p: len(os.path.abspath(p[0]).split(os.sep)),
                       reverse=True)
    if not ready:
        return {"ok": False, "reverted": 0, "skipped": len(skipped),
                "skip_samples": [[os.path.basename(c), str(r)] for c, r in skipped[:8]],
                "moves": [], "kind": kind,
                "msg": "Nothing to revert — no recorded move can be restored"
                       + (f" ({len(skipped)} skipped)" if skipped else "")}
    rev, skip2 = apply_revert(ready)
    skipped.extend(skip2)
    if kind == "organize":
        # prune the folders the files were moved OUT of (the organized tree)
        _prune_empty_organized_dirs([cur for cur, _rst in rev],
                                    base_root=_log_base_root(log_path))
    msg = ("Un-organized" if kind == "organize" else "Reverted") + f" {len(rev)} item(s)"
    if skipped:
        msg += f", skipped {len(skipped)}"
    if log_path:
        msg += f" ({os.path.basename(log_path)})"
    return {"ok": bool(rev), "reverted": len(rev), "skipped": len(skipped),
            "skip_samples": [[os.path.basename(c), str(r)] for c, r in skipped[:8]],
            "moves": [[cur, rst] for cur, rst in rev], "msg": msg, "kind": kind}


def list_revert_logs(kind="organize"):
    """List saved revert logs (organize_*.log / batch_rename_*.log), newest first."""
    prefix = "organize_" if kind == "organize" else "batch_rename_"
    dirs, seen = [], set()
    for d in (os.path.join(_user_data_dir(), "logs"), _app_dir()):
        try:
            ad = os.path.abspath(d)
        except Exception:
            continue
        if ad not in seen and os.path.isdir(ad):
            seen.add(ad)
            dirs.append(ad)
    out = []
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for fn in names:
            low = fn.lower()
            if not low.endswith(".log") or not low.startswith(prefix):
                continue
            p = os.path.join(d, fn)
            if not os.path.isfile(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            vp = revert_log_plan(p)
            status, n_skip, n_fail = "unknown", 0, 0
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh):
                        if i > 60:
                            break
                        s = line.strip()
                        su = s.upper()
                        if su.startswith("# STATUS"):
                            sl = s.lower()
                            status = ("finished" if "finished" in sl
                                      else "aborted" if "aborted" in sl
                                      else "running" if "running" in sl else status)
                        elif su.startswith("# SKIP"):
                            n_skip += 1
                        elif su.startswith("# FAILED"):
                            n_fail += 1
            except Exception:
                pass
            if status == "unknown":
                status = "finished" if vp["pairs"] else "empty"
            out.append({"name": fn, "path": p, "kind": kind, "dir": d,
                        "mtime": st.st_mtime, "size": st.st_size,
                        "entries": len(vp["pairs"]), "ready": vp["ready"],
                        "will_skip": vp["skipped"], "status": status,
                        "skipped_note": n_skip, "failed_note": n_fail})
    out.sort(key=lambda r: r.get("mtime") or 0, reverse=True)
    return out


def default_organize_log():
    return _log_path("organize")


def parse_revert_log(path):
    """Read batch_rename log. Returns [(current, restore)]. Never raises."""
    pairs = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) != 2:
                    continue
                old, new = parts[0].strip(), parts[1].strip()
                if old and new:
                    pairs.append((new, old))
    except Exception:
        return []
    return pairs


def apply_revert(pairs, only_existing=True):
    """Rename current names back. Returns (reverted, skipped)."""
    reverted, skipped = [], []
    for current, restore in pairs or []:
        if os.path.normcase(current) == os.path.normcase(restore):
            continue
        if only_existing and not os.path.lexists(_long_path(current)):
            skipped.append((current, "current file not found"))
            continue
        if os.path.lexists(_long_path(restore)):
            skipped.append((current, "target exists: "
                            + os.path.basename(restore)))
            continue
        try:
            try:
                os.makedirs(_long_path(os.path.dirname(restore)),
                            exist_ok=True)
            except Exception:
                pass
            os.rename(_long_path(current), _long_path(restore))
        except Exception as e:
            skipped.append((current, str(e)))
            continue
        reverted.append((current, restore))
    return reverted, skipped


LIB_EXT = ".gamelibrary"


def save_library(items, dest):
    import base64
    data = {"app": "game-library", "v": 1, "items": []}
    for it in items:
        d = {k: v for k, v in it.items() if k != "cover"}
        cv = it.get("cover") or b""
        if cv:
            try:
                d["cover_b64"] = base64.b64encode(cv).decode("ascii")
            except Exception:
                pass
        data["items"].append(d)
    with open(dest, "w", encoding="utf-8") as fh:
        _json.dump(data, fh)
    return dest


def load_library(path):
    import base64
    with open(path, "r", encoding="utf-8") as fh:
        data = _json.load(fh)
    raw = data.get("items", []) if isinstance(data, dict) else []
    items = []
    for d in raw:
        if not isinstance(d, dict):
            continue
        it = dict(d)
        b64 = it.pop("cover_b64", "")
        try:
            it["cover"] = base64.b64decode(b64) if b64 else b""
        except Exception:
            it["cover"] = b""
        it.setdefault("fmt", "?")
        it.setdefault("fa", False)
        it.setdefault("ptype", "")
        it.setdefault("sig", "")
        it.setdefault("size", 0)
        it.setdefault("size_str", fmt_size(it.get("size", 0)))
        it.setdefault("title", os.path.basename(
            (it.get("path") or "").rstrip("/\\")) or "-")
        it.setdefault("title_id", "-")
        it.setdefault("version", "-")
        items.append(it)
    return items


def export_pdf(items, dest, shop_name=None, theme="light", layout="list"):
    """Customer PDF (English): cover + title/ID/version/format/size.

    layout: "list" (one row per game) or "grid" (cover cards, 3 per row).
    """
    shop_name = SHOP_NAME  # fixed shop branding, not user-changeable
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Image as RLImage, Paragraph, Spacer)
    from reportlab.lib.utils import ImageReader  # noqa: F401 (validates PNGs)
    from datetime import date
    from PIL import Image as PILImage, ImageDraw as PILImageDraw

    dark = (theme or "light").lower() == "dark"
    layout = (layout or "list").strip().lower()
    if layout not in ("grid", "covers"):
        layout = "list"
    page_bg = colors.HexColor("#171717") if dark else colors.white
    body_fg = colors.white if dark else colors.black
    title_fg = colors.white if dark else colors.black
    mono_fg = colors.HexColor("#aab2c5") if dark else colors.HexColor("#333a45")
    sub_fg = colors.HexColor("#8b93a5")
    head_bg = colors.HexColor("#404040") if dark else colors.HexColor("#1a1e26")
    line_col = colors.HexColor("#404040") if dark else colors.HexColor("#d4d9e0")

    styles = getSampleStyleSheet()
    cell = styles["Normal"]
    cell.fontSize = 9
    cell.leading = 11
    cell.textColor = body_fg
    title_cell = styles["Normal"]
    title_cell.fontSize = 10
    title_cell.leading = 12
    title_cell.fontName = "Helvetica-Bold"
    title_cell.textColor = title_fg
    mono = styles["Normal"]
    mono.fontSize = 8.5
    mono.leading = 10.5
    mono.fontName = "Helvetica"
    mono.textColor = mono_fg
    hdr = styles["Heading1"]
    hdr.fontSize = 20
    hdr.spaceAfter = 2
    hdr.textColor = title_fg
    sub = styles["Normal"]
    sub.fontSize = 10
    sub.leading = 13
    sub.textColor = sub_fg
    total_style = styles["Normal"]
    total_style.fontSize = 11
    total_style.leading = 14
    total_style.fontName = "Helvetica-Bold"
    total_style.textColor = title_fg
    total_style.alignment = 2

    tmp = tempfile.mkdtemp(prefix="gamelibrary_")
    tmp_files = []

    def thumb_png(png_bytes, box=(96, 96)):
        try:
            im = PILImage.open(io.BytesIO(png_bytes)).convert("RGB")
            im.thumbnail(box)
            p = os.path.join(tmp, f"cv{len(tmp_files)}.jpg")
            im.save(p, "JPEG", quality=88)
            tmp_files.append(p)
            return p
        except Exception:
            return None

    _ph_rgb = (42, 42, 42) if dark else (233, 237, 242)
    _bg_rgb = (23, 23, 23) if dark else (255, 255, 255)

    def rounded_cover(cv, w_mm, h_mm, rad_mm):
        """Cover cropped to fill w x h, corners rounded onto the page bg."""
        W = 360
        H = max(1, int(round(W * h_mm / w_mm)))
        r = max(0, int(round(rad_mm * W / w_mm)))
        im = None
        if cv:
            try:
                im = PILImage.open(io.BytesIO(cv)).convert("RGB")
            except Exception:
                im = None
        if im is None:
            im = PILImage.new("RGB", (W, H), _ph_rgb)
        else:
            k = max(W / im.width, H / im.height)
            im = im.resize((max(W, int(im.width * k + 0.5)),
                            max(H, int(im.height * k + 0.5))),
                           PILImage.LANCZOS)
            left = (im.width - W) // 2
            top = (im.height - H) // 2
            im = im.crop((left, top, left + W, top + H))
        mask = PILImage.new("L", (W, H), 0)
        PILImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, W - 1, H - 1], radius=r, fill=255)
        out = PILImage.new("RGB", (W, H), _bg_rgb)
        out.paste(im, (0, 0), mask)
        p = os.path.join(tmp, f"rc{len(tmp_files)}.jpg")
        out.save(p, "JPEG", quality=88)
        tmp_files.append(p)
        return RLImage(p, width=w_mm, height=h_mm)

    _edge = 8 * mm if layout == "covers" else 14 * mm
    doc = SimpleDocTemplate(dest, pagesize=A4,
                            leftMargin=_edge, rightMargin=_edge,
                            topMargin=_edge, bottomMargin=_edge,
                            title=shop_name)
    def _bg(canvas, _doc):
        canvas.saveState()
        canvas.setFillColor(page_bg)
        canvas.rect(0, 0, A4[0], A4[1], stroke=0, fill=1)
        canvas.restoreState()
    _logo_file = None
    try:
        import sys as _sys2
        _here2 = os.path.dirname(os.path.abspath(__file__))
        _cands = [os.path.join(os.getcwd(), "assets", "logo.png"),
                  os.path.join(_here2, "assets", "logo.png")]
        if getattr(_sys2, "frozen", False):
            _cands.insert(0, os.path.join(os.path.dirname(_sys2.executable),
                                          "assets", "logo.png"))
            _cands.insert(0, os.path.join(_sys2._MEIPASS, "assets",
                                          "logo.png"))
        for _lp in _cands:
            if os.path.isfile(_lp):
                _lim = PILImage.open(_lp).convert("RGBA")
                _lim.thumbnail((140, 140))
                _bgc = (23, 23, 23, 255) if dark else (255, 255, 255, 255)
                _flat = PILImage.new("RGBA", _lim.size, _bgc)
                _flat.alpha_composite(_lim)
                _logo_file = os.path.join(tmp, "shoplogo.png")
                _flat.convert("RGB").save(_logo_file, "PNG")
                tmp_files.append(_logo_file)
                break
    except Exception:
        _logo_file = None
    _head_left = (RLImage(_logo_file, width=22 * mm, height=22 * mm)
                  if _logo_file else "")
    _head_right = [Paragraph(shop_name, hdr),
                   Paragraph(f"{date.today().isoformat()} · "
                             f"{len(items)} games", sub)]
    _head = Table([[_head_left, _head_right]],
                  colWidths=[28 * mm, 150 * mm])
    _head.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("BACKGROUND", (0, 0), (-1, -1), page_bg),
    ]))
    story = []
    if layout == "covers":
        # Promo wall: covers only, no text at all (poster / advertising).
        per_row = 4
        gap = 3 * mm
        cell_w = (A4[0] - 16 * mm) / per_row
        card_w = cell_w - gap
        rows = []
        for i in range(0, len(items), per_row):
            chunk = items[i:i + per_row]
            cells = [rounded_cover(it.get("cover") or b"", card_w,
                                   card_w, 3 * mm) for it in chunk]
            cells += [""] * (per_row - len(cells))
            rows.append(cells)
        wall = Table(rows, colWidths=[cell_w] * per_row, hAlign="CENTER")
        wall.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), gap / 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), gap / 2),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), gap),
        ]))
        story.append(wall)
    elif layout == "grid":
        story += [_head, Spacer(1, 8)]
        # Cover cards: 3 per row, same header/total as the list layout.
        per_row = 3
        gap = 4 * mm
        pad = 3 * mm
        cell_w = (182 * mm) / per_row
        card_w = cell_w - gap
        inner_w = card_w - 2 * pad
        card_bg = colors.HexColor("#202020") if dark else colors.HexColor("#f7f8fa")
        ph_bg = colors.HexColor("#2a2a2a") if dark else colors.HexColor("#e9edf2")
        gtitle = styles["Normal"]
        gtitle.fontSize = 9.5
        gtitle.leading = 11.5
        gtitle.fontName = "Helvetica-Bold"
        gtitle.textColor = title_fg

        def _cover(cv):
            p = thumb_png(cv, box=(360, 480)) if cv else None
            if not p:
                return Table([[""]], colWidths=[inner_w],
                             rowHeights=[54 * mm],
                             style=[("BACKGROUND", (0, 0), (-1, -1), ph_bg),
                                    ("BOX", (0, 0), (-1, -1), 0.5, line_col)])
            try:
                iw, ih = PILImage.open(p).size
                k = min(inner_w / iw, (54 * mm) / ih)
                return RLImage(p, width=iw * k, height=ih * k)
            except Exception:
                return ""

        def _card(it):
            meta = "%s · v%s" % (it.get("title_id", "-"),
                                 it.get("version", "-"))
            if it.get("fa"):
                meta += ' · <font color="#9efd88"><b>FA</b></font>'
            badge = ('<font color="%s"><b>%s</b></font> · %s'
                     % (fmt_color(it), it.get("fmt", "?"),
                        it.get("size_str", "-")))
            body = Table([[_cover(it.get("cover") or b"")],
                          [Paragraph(it.get("title", "-"), gtitle)],
                          [Paragraph(meta, mono)],
                          [Paragraph(badge, cell)]],
                         colWidths=[inner_w])
            body.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), card_bg),
                ("BOX", (0, 0), (-1, -1), 0.6, line_col),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (0, 0), (0, 0), "CENTER"),
                ("LEFTPADDING", (0, 0), (-1, -1), pad),
                ("RIGHTPADDING", (0, 0), (-1, -1), pad),
                ("TOPPADDING", (0, 0), (0, 0), pad),
                ("BOTTOMPADDING", (0, 0), (0, 0), 2 * mm),
                ("TOPPADDING", (0, 1), (-1, -1), 1.2 * mm),
                ("BOTTOMPADDING", (0, 1), (-1, -1), 0.8 * mm),
            ]))
            return body

        rows = []
        for i in range(0, len(items), per_row):
            chunk = items[i:i + per_row]
            cells = [_card(it) for it in chunk]
            cells += [""] * (per_row - len(cells))
            rows.append(cells)
        grid = Table(rows, colWidths=[cell_w] * per_row, hAlign="CENTER")
        grid.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), gap / 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), gap / 2),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3 * mm),
        ]))
        story.append(grid)
    else:
        story += [_head, Spacer(1, 8)]
        header = ["Cover", "Game", "Format", "Size"]
        data = [header]
        for it in items:
            cv = it.get("cover") or b""
            tp = thumb_png(cv, box=(128, 128)) if cv else None
            cell_img = RLImage(tp, width=17 * mm, height=17 * mm) if tp else ""
            game = [Paragraph(it.get("title", "-"), title_cell),
                    Paragraph(f"{it.get('title_id', '-')} · v{it.get('version', '-')}",
                              mono)]
            if it.get("fa"):
                game.append(Paragraph('<font color="#9efd88"><b>FA subtitle</b></font>',
                                      mono))
            _fc = fmt_color(it)
            data.append([cell_img, game,
                         Paragraph(f'<font color="{_fc}"><b>{it.get("fmt", "?")}</b></font>',
                                   cell),
                         Paragraph(f"<b>{it.get('size_str', '-')}</b>", cell)])
        widths = [24 * mm, 100 * mm, 24 * mm, 28 * mm]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), head_bg),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, 0), 10),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("ALIGN", (2, 0), (3, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LINEBELOW", (0, 0), (-1, 0), 1, head_bg),
            ("LINEBELOW", (0, 1), (-1, -2), 0.5, line_col),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (1, 1), (1, -1), 8),
            ("BACKGROUND", (0, 1), (-1, -1), page_bg),
            ("TEXTCOLOR", (0, 1), (-1, -1), body_fg),
        ]))
        story.append(t)
    if layout != "covers":
        _n = len(items)
        _tot = sum((it.get("size", 0) or 0) for it in items)
        story.append(Spacer(1, 10))
        story.append(Paragraph(
            "Total: %d game%s · %s" % (_n, "" if _n == 1 else "s",
                                       fmt_size(_tot)),
            total_style))
        foot = styles["Normal"]
        foot.fontSize = 8
        foot.leading = 10
        foot.textColor = sub_fg
        foot.alignment = 1
        story.append(Spacer(1, 6))
        story.append(Paragraph(
            'Made with Game Library · <a '
            'href="https://github.com/Loopayeh/game-library" color="#4f8ef7">'
            'github.com/Loopayeh/game-library</a>', foot))
    doc.build(story, onFirstPage=_bg, onLaterPages=_bg)
    for p in tmp_files:
        try:
            os.remove(p)
        except OSError:
            pass
    try:
        os.rmdir(tmp)
    except OSError:
        pass
    return dest


def format_txt(items):
    """Plain-text list of games: one line per game + total line."""
    lines = []
    for i, it in enumerate(items, 1):
        fa = " [FA]" if it.get("fa") else ""
        lines.append(
            "%d. %s | %s | v%s | %s | %s%s"
            % (i, it.get("title", "-"), it.get("title_id", "-"),
               it.get("version", "-"), it.get("fmt", "?"),
               it.get("size_str", "-"), fa))
    _tot = sum((it.get("size", 0) or 0) for it in items)
    lines.append("Total: %d game%s · %s"
                 % (len(items), "" if len(items) == 1 else "s",
                    fmt_size(_tot)))
    return "\n".join(lines) + "\n"


def export_txt(items, dest):
    """Write format_txt() to dest (UTF-8)."""
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(format_txt(items))
    return dest


# ---------------- GUI ----------------
def _local_logo(size=(40, 40)):
    """Load local assets/logo.png if present (gitignored, never committed)."""
    try:
        from PIL import Image as _I
        here = os.path.dirname(os.path.abspath(__file__))
        cands = [os.path.join(os.getcwd(), "assets", "logo.png"),
                 os.path.join(here, "assets", "logo.png")]
        import sys as _sys
        if getattr(_sys, "frozen", False):
            cands.insert(0, os.path.join(os.path.dirname(_sys.executable),
                                         "assets", "logo.png"))
            cands.insert(0, os.path.join(_sys._MEIPASS, "assets",
                                         "logo.png"))
        for p in cands:
            if os.path.isfile(p):
                im = _I.open(p).convert("RGB")
                im.thumbnail(size)
                return im
        return None
    except Exception:
        return None


def _round_logo(size=(38, 38)):
    """Logo itself with rounded corners (sender radius ratio).

    Not a circle badge — just the logo.png with its corners rounded
    so it blends into the dark header. Returns a PIL RGBA image.
    """
    try:
        from PIL import Image as _I, ImageDraw as _D
        here = os.path.dirname(os.path.abspath(__file__))
        cands = [os.path.join(os.getcwd(), "assets", "logo.png"),
                 os.path.join(here, "assets", "logo.png")]
        import sys as _sys
        if getattr(_sys, "frozen", False):
            cands.insert(0, os.path.join(os.path.dirname(_sys.executable),
                                         "assets", "logo.png"))
            try:
                cands.insert(0, os.path.join(_sys._MEIPASS, "assets",
                                             "logo.png"))
            except Exception:
                pass
        src = None
        for p in cands:
            if os.path.isfile(p):
                src = p
                break
        if src is None:
            return None
        w, h = size
        im = _I.open(src).convert("RGBA").resize((w, h), _I.LANCZOS)
        radius = max(4, round(min(w, h) * 0.24))  # sender CornerRadius ratio
        mask = _I.new("L", (w, h), 0)
        _D.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1],
                                        radius=radius, fill=255)
        im.putalpha(mask)
        return im
    except Exception:
        return None
BG, CARD, CARD2, ACCENT = "#171717", "#202020", "#2a2a2a", "#4f8ef7"
TEXT, MUTED = "#f1f3f8", "#8b93a5"
FONT = ("Segoe UI", 10)
FONT_BIG = ("Segoe UI", 18, "bold")
FONT_MID = ("Segoe UI", 11, "bold")
FONT_SMALL = ("Segoe UI", 9)
FONT_BADGE = ("Segoe UI", 9, "bold")

# --- Rounded buttons + pills (same as pkg-viewer, THEME.md) ---
_RBTN_RADIUS = 4
_RBTN_PAD = {"accent": (16, 9), "ghost": (12, 7)}
_RBTN_FACE = {
    "accent": {"face": "#4f8ef7", "hover": "#6fa8ff", "pressed": "#3b70c9",
               "fg": "#171717", "disabled_face": "#2a2a2a",
               "disabled_fg": "#8b93a5"},
    "ghost": {"face": "#404040", "hover": "#2c3342", "pressed": "#333a44",
              "fg": "#f1f3f8", "disabled_face": "#2a2a2a",
              "disabled_fg": "#8b93a5"},
}


def _rbtn_kind_of(style):
    return "ghost" if style and "Ghost" in style else "accent"


def _rbtn_face_image(w, h, radius, color):
    from PIL import Image as _PI, ImageDraw as _PD
    _s = 3
    _img = _PI.new("RGBA", (w * _s, h * _s), (0, 0, 0, 0))
    _PD.Draw(_img).rounded_rectangle([0, 0, w * _s - 1, h * _s - 1],
                                     radius=radius * _s, fill=color)
    return _img.resize((w, h), _PI.LANCZOS)


def mkbtn(parent, text="", style="Accent.TButton", command=None,
          bg="#171717", font=FONT, **kw):
    """Rounded button per THEME.md; falls back to ttk when PIL missing."""
    try:
        import tkinter as _tk
        import tkinter.font as _tkfont
        from PIL import Image as _PI, ImageTk as _PIT
        _kind = _rbtn_kind_of(style)
        _pal, _pad = _RBTN_FACE[_kind], _RBTN_PAD[_kind]
        _f = _tkfont.Font(font=font)
        _btn = _tk.Button(parent, text=text, font=font, fg=_pal["fg"],
                          activeforeground=_pal["fg"], bg=bg,
                          activebackground=bg, borderwidth=0, relief="flat",
                          highlightthickness=0, padx=0, pady=0,
                          cursor="hand2", compound="center",
                          command=command, **kw)
        def _face(_c):
            _tw = _f.measure(text) if text else 0
            _lh = _f.metrics("linespace")
            _w = max(_tw + 2 * _pad[0], 2 * _RBTN_RADIUS + 12)
            _h = _lh + 2 * _pad[1]
            return _PIT.PhotoImage(
                _rbtn_face_image(_w, _h, _RBTN_RADIUS, _c))
        _imgs = {"normal": _face(_pal["face"]),
                 "hover": _face(_pal["hover"]),
                 "pressed": _face(_pal["pressed"])}
        _btn.configure(image=_imgs["normal"], width=_imgs["normal"].width(),
                       height=_imgs["normal"].height())
        _btn._imgs = _imgs
        _btn.bind("<Enter>",
                  lambda _e: _btn.configure(image=_imgs["hover"]))
        _btn.bind("<Leave>",
                  lambda _e: _btn.configure(image=_imgs["normal"]))
        _btn.bind("<ButtonPress-1>",
                  lambda _e: _btn.configure(image=_imgs["pressed"]))
        _btn.bind("<ButtonRelease-1>",
                  lambda _e: _btn.configure(image=_imgs["hover"]))
        return _btn
    except Exception:
        from tkinter import ttk as _ttk
        return _ttk.Button(parent, text=text, style=style,
                           command=command, **kw)


def _dark_titlebar(root):
    """Native dark titlebar; call after deiconify()+update() (THEME.md)."""
    try:
        import ctypes as _ct
        _hwnd = _ct.windll.user32.GetParent(root.winfo_id())
        _dark = _ct.c_int(1)
        if _ct.windll.dwmapi.DwmSetWindowAttribute(
                _hwnd, 20, _ct.byref(_dark), _ct.sizeof(_dark)) != 0:
            _ct.windll.dwmapi.DwmSetWindowAttribute(
                _hwnd, 19, _ct.byref(_dark), _ct.sizeof(_dark))
    except Exception:
        pass


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, ttk
    try:
        from PIL import Image as PILImage, ImageTk
        has_pil = True
    except ImportError:
        has_pil = False

    state = {"items": [], "all_items": [], "photos": [], "folder": "",
             "sort": "size", "fmts": list(FMTS), "pdf_theme": "dark",
             "pdf_layout": "list", "name_pattern": DEFAULT_NAME_TEMPLATE}

    root = tk.Tk()
    try:
        root.withdraw()  # no white flash; show after layout (pkg-viewer)
    except Exception:
        pass
    root.title("Game Library %s  •  PS3 / PS4 / PS5  •  by Loopayeh" % APP_VERSION)
    try:
        import sys as _sys
        _here = os.path.dirname(os.path.abspath(__file__))
        _icocands = [os.path.join(_here, "assets", "logo.ico"),
                     os.path.join(os.getcwd(), "assets", "logo.ico")]
        if getattr(_sys, "frozen", False):
            _exedir = os.path.dirname(_sys.executable)
            _icocands[1:1] = [os.path.join(_exedir, "assets", "logo.ico")]
            try:
                _icocands.insert(0, os.path.join(_sys._MEIPASS, "assets",
                                                 "logo.ico"))
            except Exception:
                pass
        for _ic in _icocands:
            if os.path.isfile(_ic):
                root.iconbitmap(_ic)
                break
        else:
            raise FileNotFoundError("no ico")
    except Exception:
        try:  # PNG fallback (also fixes taskbar icon without .ico)
            _lg = _local_logo((48, 48))
            if _lg is not None:
                from PIL import ImageTk as _ITk2
                _iph = _ITk2.PhotoImage(_lg)
                root.iconphoto(True, _iph)
                state["icon_photo"] = _iph
        except Exception:
            pass
    root.geometry("1360x720")
    root.configure(bg=BG)
    root.minsize(1216, 816)
    # hard lock: never let the window (or a restore) go below minimum
    def _lock_min(_e=None):
        try:
            if root.winfo_width() < 1216 or root.winfo_height() < 816:
                root.geometry("1216x816")
        except Exception:
            pass
    root.bind("<Configure>", lambda _e: _lock_min(), add="+")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("Card2.TFrame", background=CARD2)
    style.configure("TLabel", background=BG, foreground=TEXT, font=FONT)
    style.configure("Card.TLabel", background=CARD, foreground=TEXT, font=FONT)
    style.configure("Title.Card.TLabel", background=CARD, foreground=TEXT,
                    font=FONT_BIG)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT_SMALL)
    style.configure("Muted.Card.TLabel", background=CARD, foreground=MUTED,
                    font=FONT_SMALL)
    style.configure("Accent.TButton", background=ACCENT, foreground="#171717",
                    font=FONT, borderwidth=0, padding=(16, 9))
    style.map("Accent.TButton", background=[("active", "#6fa8ff")])
    style.configure("Ghost.TButton", background="#404040", foreground=TEXT,
                    font=FONT, borderwidth=0, padding=(12, 7))
    style.map("Ghost.TButton", background=[("active", "#2c3342")])
    style.configure("Drive.TButton", background="#b693f1", foreground="#171717",
                    font=FONT, borderwidth=0, padding=(12, 7))
    style.map("Drive.TButton", background=[("active", "#a17fe8")])
    style.configure("Treeview", background=CARD, fieldbackground=CARD,
                    foreground=TEXT, font=FONT, rowheight=26, borderwidth=0,
                    relief="flat", lightcolor=CARD, darkcolor=CARD,
                    bordercolor=CARD)
    style.configure("Treeview.Heading", background=CARD2, foreground=MUTED,
                    font=FONT_SMALL, relief="flat", borderwidth=0,
                    lightcolor=CARD2, darkcolor=CARD2)
    style.configure("TCombobox", fieldbackground=CARD2, background=CARD2,
                    foreground=TEXT, arrowcolor=MUTED)
    style.map("TCombobox",
              fieldbackground=[("readonly", CARD2)],
              foreground=[("readonly", TEXT)],
              background=[("readonly", CARD2)],
              selectbackground=[("readonly", ACCENT)],
              selectforeground=[("readonly", "#171717")])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#171717")
    root.option_add("*TCombobox*Entry.background", CARD2)
    root.option_add("*TCombobox*Entry.foreground", TEXT)
    root.option_add("*TCombobox*Entry.selectBackground", ACCENT)
    root.option_add("*TCombobox*Entry.selectForeground", "#171717")
    root.option_add("*TCombobox*Entry.insertBackground", TEXT)
    style.map("Treeview.Heading", background=[("active", CARD2)])
    style.map("Treeview", background=[("selected", ACCENT)],
              foreground=[("selected", "#171717")])
    style.configure("Vertical.TScrollbar", background=CARD2, troughcolor=BG,
                    bordercolor=BG, lightcolor=CARD2, darkcolor=CARD2,
                    arrowcolor=MUTED, relief="flat", borderwidth=0,
                    arrowsize=13)

    # header: slim toolbar (pkg-viewer style)
    toolbar = ttk.Frame(root, padding=(16, 12))
    toolbar.pack(fill="x")
    header = toolbar
    try:
        _lg = _round_logo((38, 38))
        if _lg is not None:
            from PIL import ImageTk as _ITk
            _lph = _ITk.PhotoImage(_lg)
            state["logo_photo"] = _lph
            tk.Label(header, image=_lph, bg=BG).pack(side="left",
                                                     padx=(0, 12))
    except Exception:
        pass
    ttk.Label(header, text="Scan:", style="Muted.TLabel").pack(side="left")
    mkbtn(header, text="Browse...", style="Ghost.TButton",
          command=lambda: browse()).pack(side="left", padx=(6, 0))
    mkbtn(header, text="Scan", style="Ghost.TButton",
          command=lambda: scan_now()).pack(side="left", padx=(8, 0))
    ttk.Separator(header, orient="vertical").pack(side="left", fill="y",
                                                  padx=(12, 6), pady=2)
    mkbtn(header, text="Drives...", style="Accent.TButton", font=FONT_MID,
          command=lambda: scan_drives()).pack(side="left", padx=(2, 0))
    ttk.Separator(header, orient="vertical").pack(side="left", fill="y",
                                                  padx=(12, 6), pady=2)
    ttk.Label(header, text="PDF:", style="Muted.TLabel").pack(side="left")
    mkbtn(header, text="Export PDF", style="Ghost.TButton",
          command=lambda: export()).pack(side="left", padx=(6, 0))
    mkbtn(header, text="TXT", style="Ghost.TButton",
          command=lambda: export_txt_ui()).pack(side="left", padx=(6, 0))
    mkbtn(header, text="Copy", style="Ghost.TButton",
          command=lambda: copy_txt_ui()).pack(side="left", padx=(6, 0))
    themevar = tk.StringVar(value="dark")
    themebox = ttk.Combobox(header, textvariable=themevar, state="readonly",
                            width=7, values=["dark", "light"])
    themebox.pack(side="left", padx=(8, 0))
    themebox.set("dark")
    def _on_theme(_e):
        state["pdf_theme"] = themevar.get()
    themebox.bind("<<ComboboxSelected>>", _on_theme)
    ttk.Label(header, text="Layout:", style="Muted.TLabel").pack(
        side="left", padx=(10, 0))
    layoutvar = tk.StringVar(value="list")
    layoutbox = ttk.Combobox(header, textvariable=layoutvar, state="readonly",
                             width=7, values=["list", "grid", "covers"])
    layoutbox.pack(side="left", padx=(6, 0))
    layoutbox.set("list")
    def _on_layout(_e):
        state["pdf_layout"] = layoutvar.get()
    layoutbox.bind("<<ComboboxSelected>>", _on_layout)
    ttk.Separator(header, orient="vertical").pack(side="left", fill="y",
                                                  padx=(12, 6), pady=2)
    ttk.Label(header, text="Library:", style="Muted.TLabel").pack(
        side="left")
    mkbtn(header, text="Save lib", style="Ghost.TButton",
          command=lambda: save_lib()).pack(side="left", padx=(6, 0))
    mkbtn(header, text="Open lib", style="Ghost.TButton",
          command=lambda: open_lib()).pack(side="left", padx=(8, 0))
    # filter row: plain BG so checkbuttons/labels blend (no patch behind)
    filterbar = ttk.Frame(root, padding=(16, 10))
    filterbar.pack(fill="x")
    header = filterbar
    ttk.Label(header, text="Sort:", style="Muted.TLabel").pack(side="left")
    sortvar = tk.StringVar(value="size")
    sortbox = ttk.Combobox(header, textvariable=sortvar, state="readonly",
                           width=18, values=[f"{k} — {lbl}" for k, (lbl, _)
                                             in SORTS.items()])
    sortbox.set(f"size — {SORTS['size'][0]}")
    sortbox.pack(side="left", padx=(6, 0))
    def _on_sort(_e):
        state["sort"] = sortvar.get().split(" — ")[0].split(" ")[0]
        refresh()
    sortbox.bind("<<ComboboxSelected>>", _on_sort)
    ttk.Separator(header, orient="vertical").pack(side="left", fill="y",
                                                  padx=(10, 6), pady=2)
    ttk.Label(header, text="Format:", style="Muted.TLabel").pack(
        side="left")
    fmtbtns = {}
    for _f in FMTS:
        _v = tk.BooleanVar(value=True)
        _cb = tk.Checkbutton(header, text=_f, variable=_v, bg=BG, fg=TEXT,
                             selectcolor=CARD2, activebackground=BG,
                             activeforeground=TEXT, font=FONT_SMALL,
                             command=lambda: refresh())
        _cb.pack(side="left", padx=(4, 0))
        fmtbtns[_f] = _v
    state["fmtbtns"] = fmtbtns
    ttk.Separator(header, orient="vertical").pack(side="left", fill="y",
                                                  padx=(10, 6), pady=2)
    _fav = tk.BooleanVar(value=False)
    tk.Checkbutton(header, text="Farsi only", variable=_fav, bg=BG, fg="#9efd88",
                   selectcolor=CARD2, activebackground=BG,
                   activeforeground="#9efd88", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(8, 0))
    _ps3v = tk.BooleanVar(value=True)
    tk.Checkbutton(header, text="PS3", variable=_ps3v, bg=BG, fg="#e8a34c",
                   selectcolor=CARD2, activebackground=BG,
                   activeforeground="#e8a34c", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(8, 0))
    _ps4v = tk.BooleanVar(value=True)
    tk.Checkbutton(header, text="PS4", variable=_ps4v, bg=BG, fg="#8fd694",
                   selectcolor=CARD2, activebackground=BG,
                   activeforeground="#8fd694", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(8, 0))
    _ps5v = tk.BooleanVar(value=True)
    tk.Checkbutton(header, text="PS5", variable=_ps5v, bg=BG, fg="#91c8f6",
                   selectcolor=CARD2, activebackground=BG,
                   activeforeground="#91c8f6", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(4, 0))
    state["ps3var"] = _ps3v
    state["ps4var"] = _ps4v
    state["ps5var"] = _ps5v
    state["farsivar"] = _fav
    _dlcv = tk.BooleanVar(value=False)
    tk.Checkbutton(header, text="Hide DLC", variable=_dlcv, bg=BG,
                   fg="#e17b7b", selectcolor=CARD2, activebackground=BG,
                   activeforeground="#e17b7b", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(8, 0))
    state["dlcvar"] = _dlcv
    _updv = tk.BooleanVar(value=False)
    tk.Checkbutton(header, text="Hide updates", variable=_updv, bg=BG,
                   fg="#e17b7b", selectcolor=CARD2, activebackground=BG,
                   activeforeground="#e17b7b", font=FONT_SMALL,
                   command=lambda: refresh()).pack(side="left", padx=(8, 0))
    state["hideupdvar"] = _updv
    pathrow = ttk.Frame(root, padding=(16, 0, 16, 2))
    pathrow.pack(fill="x")
    pathvar = tk.StringVar(value="Browse a folder (or Drives...), then press Scan")
    ttk.Label(pathrow, textvariable=pathvar,
              style="Muted.TLabel").pack(side="left")

    searchframe = ttk.Frame(pathrow)
    searchframe.pack(side="right")
    mkbtn(searchframe, text="Select all", style="Ghost.TButton",
          command=lambda: select_all()).pack(side="left", padx=(0, 6))
    mkbtn(searchframe, text="Deselect", style="Ghost.TButton",
          command=lambda: deselect_all()).pack(side="left", padx=(0, 12))
    ttk.Label(searchframe, text="Search:", style="Muted.TLabel").pack(
        side="left")
    searchvar = tk.StringVar(value="")
    # sender-style field: CARD2 flat box, ACCENT focus border, watermark
    searchbox = tk.Entry(searchframe, textvariable=searchvar, width=26,
                         bg=CARD2, fg=TEXT, font=FONT, relief="flat",
                         highlightthickness=1, highlightbackground=CARD2,
                         highlightcolor=ACCENT, insertbackground=TEXT)
    searchbox.pack(side="left", padx=(6, 0), ipady=4)
    _SEARCH_HINT = "Title or Title ID..."
    _hint_on = [True]

    def _hint_show():
        _hint_on[0] = True
        searchbox.config(fg=MUTED)
        if not searchvar.get():
            searchbox.delete(0, "end")
            searchbox.insert(0, _SEARCH_HINT)

    def _hint_hide(_e=None):
        if _hint_on[0]:
            _hint_on[0] = False
            searchbox.delete(0, "end")
            searchbox.config(fg=TEXT)

    _hint_show()
    searchbox.bind("<FocusIn>", _hint_hide)
    searchbox.bind("<FocusOut>",
                   lambda _e: _hint_show() if not searchvar.get().strip()
                   or searchvar.get() == _SEARCH_HINT else None)

    def _clear_search():
        searchvar.set("")
        _hint_show()
        refresh()
        try:
            searchbox.focus_set()
        except Exception:
            pass
    mkbtn(searchframe, text="\u00d7", style="Ghost.TButton",
          command=_clear_search).pack(side="left", padx=(4, 0))

    def _on_search_key(_e):
        if searchvar.get() == _SEARCH_HINT:
            return
        refresh()
    searchbox.bind("<KeyRelease>", _on_search_key)
    state["searchvar"] = searchvar
    state["_search_hint"] = _SEARCH_HINT

    # drive bar: checkbox per scanned drive (multi-select, no re-scan).
    # Empty until the first scan fills it via rebuild_drives().
    driverow = ttk.Frame(root, padding=(16, 4, 16, 2))
    driverow.pack(fill="x")
    tk.Label(driverow, text="Drives:", bg=BG, fg=MUTED,
             font=FONT_SMALL).pack(side="left")
    driveframe = tk.Frame(driverow, bg=BG)
    driveframe.pack(side="left", fill="x", expand=True)
    state["driveframe"] = driveframe
    state["drivevars"] = {}
    state["_drive_hint"] = tk.Label(driveframe, text="scan first",
                                    bg=BG, fg=MUTED, font=FONT_SMALL)
    state["_drive_hint"].pack(side="left", padx=(8, 0))

    body = ttk.Frame(root, padding=(16, 4))
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)

    left = ttk.Frame(body, style="Card.TFrame", padding=18)
    left.grid(row=0, column=0, sticky="ns", padx=(0, 14))
    # fixed cover box: image/no-cover text swap must NOT resize the column
    _coverbox = tk.Frame(left, bg=CARD, width=260, height=200)
    _coverbox.pack()
    _coverbox.pack_propagate(False)
    covervar = tk.Label(_coverbox, bg=CARD, fg=MUTED, text="No selection",
                        font=FONT, justify="center", wraplength=240)
    covervar.pack(expand=True)
    titlevar = tk.StringVar(value="—")
    tk.Label(left, textvariable=titlevar, bg=CARD, fg=TEXT,
             font=("Segoe UI", 12, "bold"), wraplength=260,
             justify="left", height=2, anchor="nw").pack(pady=(8, 0),
                                                        anchor="w", fill="x")
    countvar = tk.StringVar(value="")
    _countlbl = tk.Label(left, textvariable=countvar, bg=CARD, fg=MUTED,
                         font=FONT_SMALL, wraplength=260, justify="left",
                         height=1, anchor="w")
    selvar = tk.StringVar(value="")
    _sellbl = tk.Label(left, textvariable=selvar, bg=CARD, fg=ACCENT,
                       font=("Segoe UI", 10, "bold"),
                       wraplength=260, justify="left", height=1, anchor="w")
    pickvar = tk.StringVar(value="")
    _picklbl = tk.Label(left, textvariable=pickvar, bg=CARD, fg="#9efd88",
                        font=("Segoe UI", 10, "bold"),
                        wraplength=260, justify="left", height=1, anchor="w")
    # action buttons FIRST (right under title) so they never get
    # pushed below the fold; status lines go underneath.
    # grouped with muted headers so each action's place is obvious.
    btnframe = tk.Frame(left, bg=CARD)
    btnframe.pack(anchor="w", pady=(10, 0), fill="x")

    def _btngroup(title, buttons, first=False):
        if not first:
            sep = tk.Frame(btnframe, bg=CARD2, height=1)
            sep.pack(fill="x", pady=(4, 2))
        tk.Label(btnframe, text=title, bg=CARD, fg=MUTED,
                 font=FONT_SMALL).pack(anchor="w", pady=(0, 2))
        grid = tk.Frame(btnframe, bg=CARD)
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        for i, (txt, style, cmd) in enumerate(buttons):
            b = mkbtn(grid, text=txt, style=style, bg=CARD, command=cmd)
            b.grid(row=i // 2, column=i % 2,
                   padx=(0, 4) if i % 2 == 0 else (0, 0),
                   pady=(0, 2), sticky="ew")
            yield b

    _renbtns = list(_btngroup("Rename", [
        ("Rename", "Ghost.TButton", lambda: show_rename()),
        ("Batch", "Ghost.TButton", lambda: show_batch()),
        ("Fix official", "Ghost.TButton", lambda: fix_official_ui()),
        ("Revert...", "Ghost.TButton", lambda: show_revert()),
        ("Undo", "Ghost.TButton", lambda: undo_last_rename()),
    ], first=True))
    renamebtn, batchbtn, fixbtn, revertbtn, undobtn = _renbtns
    _orgbtns = list(_btngroup("Folders", [
        ("Organize", "Accent.TButton", lambda: organize_ui()),
        ("Revert org", "Ghost.TButton", lambda: revert_organize_ui()),
    ]))
    try:
        undobtn.config(state="disabled")
    except Exception:
        pass
    _countlbl.pack(anchor="w", pady=(10, 0))
    _sellbl.pack(anchor="w", pady=(6, 0))
    _picklbl.pack(anchor="w")
    state["renamebtn"] = renamebtn
    state["undobtn"] = undobtn
    state["undo_stack"] = []
    state["last_batch_log"] = ""
    state["checked"] = set()
    state["pick_order"] = []
    state["pending"] = ""

    right = ttk.Frame(body)
    right.grid(row=0, column=1, sticky="nsew")
    right.rowconfigure(0, weight=1)
    right.columnconfigure(0, weight=1)
    tree = ttk.Treeview(right, columns=("pick", "ptype", "titleid", "fmt",
                                        "version", "size", "modified",
                                        "file"),
                        show="tree headings", selectmode="extended")
    tree.heading("#0", text="Title", anchor="w")
    tree.heading("pick", text="\u2713", anchor="center",
                 command=lambda: toggle_all())
    tree.heading("ptype", text="Type", anchor="center")
    tree.heading("titleid", text="Title ID", anchor="w")
    tree.heading("fmt", text="Format", anchor="center")
    tree.heading("version", text="Version", anchor="center")
    tree.heading("size", text="Size", anchor="center")
    tree.heading("modified", text="Modified", anchor="center")
    tree.heading("file", text="File", anchor="w")
    tree.column("#0", width=300, minwidth=200, stretch=True)
    tree.column("pick", width=48, minwidth=46, anchor="center",
                stretch=False)
    tree.column("ptype", width=80, minwidth=70, anchor="center",
                stretch=False)
    tree.column("titleid", width=110, minwidth=100, anchor="w",
                stretch=False)
    tree.column("fmt", width=80, minwidth=70, anchor="center",
                stretch=False)
    tree.column("version", width=90, minwidth=80, anchor="center",
                stretch=False)
    tree.column("size", width=110, minwidth=100, anchor="center",
                stretch=False)
    tree.column("modified", width=130, minwidth=120, anchor="center",
                stretch=False)
    tree.column("file", width=220, minwidth=140, anchor="w",
                stretch=True)
    for _tag, _col in FMT_COLORS.items():
        try:
            tree.tag_configure(_tag, foreground=_col)
        except Exception:
            pass
    for _pt, _col in PTYPE_COLORS.items():
        try:
            tree.tag_configure("ptype-" + _pt, foreground=_col)
        except Exception:
            pass
    try:
        tree.tag_configure("sep", foreground="#6b7280")
        tree.tag_configure("flash", background="#4f8ef7",
                           foreground="#171717")
        tree.tag_configure("picked-row", background="#2c3342",
                             foreground=TEXT)
    except Exception:
        pass
    sb = ttk.Scrollbar(right, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    # grid (not pack): guarantees the tree absorbs ALL extra width
    # in fullscreen — pack+expand left a dead strip on wide windows
    right.rowconfigure(0, weight=1)
    right.columnconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky="nsew")
    sb.grid(row=0, column=1, sticky="ns")
    hintbar = tk.Label(right, text="Tip: click the \u2713 box (or press Space) "
                                   "to pick games — Export / Organize use "
                                   "the picked ones",
                       bg=BG, fg=MUTED, font=FONT_SMALL, anchor="w",
                       padx=8, pady=3)
    hintbar.grid(row=1, column=0, columnspan=2, sticky="ew")

    bottombar = ttk.Frame(root, style="Card.TFrame", padding=(8, 4))
    bottombar.pack(fill="x", side="bottom")
    statusvar = tk.StringVar(value="Ready")
    tk.Label(bottombar, textvariable=statusvar, bg=CARD, fg=MUTED,
             font=FONT_SMALL, anchor="w", padx=12, pady=6).pack(
                 side="left", fill="x", expand=True)
    mkbtn(bottombar, text="Check updates", style="Ghost.TButton", bg=CARD,
          command=lambda: check_updates(manual=True)).pack(
              side="right", padx=(0, 12), pady=4)
    mkbtn(bottombar, text="About", style="Ghost.TButton", bg=CARD,
               command=lambda: show_about()).pack(
                   side="right", padx=(0, 8), pady=4)
    # slim library stats (own style, one line, no layout shift).
    # Packed right-to-left so they read BASE UPD DLC TOT left-to-right.
    state["stat_labels"] = {}
    for _key, _cap, _col in (("total", "TOT", TEXT),
                             ("dlc", "DLC", "#e8a34c"),
                             ("patch", "UPD", "#91c8f6"),
                             ("game", "BASE", "#8fd694")):
        _sl = tk.Label(bottombar, text="%s 0" % _cap, bg=CARD, fg=_col,
                       font=FONT_SMALL)
        _sl.pack(side="right", padx=(10, 0), pady=4)
        state["stat_labels"][_key] = (_sl, _cap)
    # footer priority: dock it before the expanding body so Check
    # updates / About never get pushed out of the window
    try:
        body.pack_forget()
        bottombar.pack_forget()
        bottombar.pack(fill="x", side="bottom")
        body.pack(fill="both", expand=True)
    except Exception:
        pass

    def _center_on_root(dlg, w=None, h=None):
        try:
            dlg.update_idletasks()
            try:
                root.update_idletasks()
                rx, ry = root.winfo_rootx(), root.winfo_rooty()
                rw, rh = root.winfo_width(), root.winfo_height()
            except Exception:
                rx, ry, rw, rh = 0, 0, 0, 0
            dw = w or dlg.winfo_reqwidth()
            dh = h or dlg.winfo_reqheight()
            if rw > 1 and rh > 1:
                x = rx + max(0, (rw - dw) // 2)
                y = ry + max(0, (rh - dh) // 2)
            else:
                x = max(0, (dlg.winfo_screenwidth() - dw) // 2)
                y = max(0, (dlg.winfo_screenheight() - dh) // 2)
            if w and h:
                dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
            else:
                dlg.geometry("+%d+%d" % (x, y))
        except Exception:
            pass

    def show_about():
        import webbrowser as _wb
        _ab = tk.Toplevel(root)
        _ab.title("About Game Library")
        _ab.configure(bg=CARD)
        _ab.transient(root)
        _ab.grab_set()
        _ab.resizable(False, False)
        try:
            _ab.lift()
            _ab.focus_force()
        except Exception:
            pass
        _logo = None
        try:
            from PIL import Image as _Img, ImageTk as _ImgTk
            import os as _os
            _base = getattr(sys, "_MEIPASS", _os.path.dirname(
                _os.path.abspath(__file__)))
            _cands = [_os.path.join(_base, "assets_about.png"),
                      _os.path.join(_base, "assets", "assets_about.png"),
                      _os.path.join(_os.getcwd(), "assets",
                                    "assets_about.png")]
            _p = next((_c for _c in _cands if _os.path.exists(_c)), None)
            if _p is not None:
                _im = _Img.open(_p).convert("L")
                # crop to the dark mark, drop the white page background
                _bbox = _im.point(lambda v: 255 if v < 128 else 0).getbbox()
                if _bbox:
                    _im = _im.crop(_bbox)
                # dark mark -> near-white, background -> transparent (dark dialog)
                _a = _im.point(lambda v: 255 - v)
                _im = _Img.merge("RGBA", (_Img.new("L", _im.size, 0xf1),
                                          _Img.new("L", _im.size, 0xf3),
                                          _Img.new("L", _im.size, 0xf8), _a))
                _w = 190
                _h = max(1, round(_im.size[1] * _w / _im.size[0]))
                _logo = _ImgTk.PhotoImage(_im.resize((_w, _h), _Img.LANCZOS))
        except Exception:
            _logo = None
        if _logo is not None:
            tk.Label(_ab, image=_logo, bg=CARD).pack(padx=36, pady=(20, 0))
            _ab._logo_ref = _logo
        tk.Label(_ab, text="Game Library %s" % APP_VERSION,
                 bg=CARD, fg=TEXT, font=FONT).pack(padx=36, pady=(12, 0))
        tk.Label(_ab, text="by Loopayeh",
                 bg=CARD, fg=MUTED, font=FONT_SMALL).pack(pady=(2, 0))
        tk.Label(_ab, text="Browse your PS3 / PS4 / PS5 game archive.",
                 bg=CARD, fg=TEXT, font=FONT_SMALL).pack(padx=36,
                                                         pady=(12, 0))
        tk.Label(_ab, text="If you enjoy what I build and want to support my work,\n"
                              "you can donate",
                 bg=CARD, fg=TEXT, font=FONT_SMALL, justify="center").pack(padx=36,
                                                                          pady=(12, 0))
        tk.Label(_ab, text="Every bit of support means a lot.\U0001F499",
                 bg=CARD, fg=TEXT, font=FONT_SMALL).pack(pady=(2, 0))
        tk.Label(_ab, text="USDT (BEP-20) — click address to copy:",
                 bg=CARD, fg=MUTED, font=FONT_SMALL).pack(pady=(8, 0))
        _addr = tk.Label(_ab, text=SUPPORT_ADDR,
                         bg=CARD, fg=TEXT, font=FONT_SMALL, cursor="hand2")
        _addr.pack(pady=(2, 0))

        def _copy_addr(_e=None):
            try:
                _ab.clipboard_clear()
                _ab.clipboard_append(SUPPORT_ADDR)
                _addr.config(text="copied ✓")
                _ab.after(1200, lambda: _addr.config(text=SUPPORT_ADDR))
            except Exception:
                pass
        _addr.bind("<Button-1>", _copy_addr)
        _links = ttk.Frame(_ab, style="Card.TFrame")
        _links.pack(pady=(14, 0))
        mkbtn(_links, text="Links  ↗", style="Ghost.TButton", bg=CARD,
               command=lambda: _wb.open(
                   "https://loopayeh.github.io/")).pack(side="left", ipadx=10, ipady=4)
        mkbtn(_links, text="Support  ↗", style="Ghost.TButton", bg=CARD,
               command=lambda: _wb.open(SUPPORT_URL)).pack(side="left", ipadx=10, ipady=4)
        mkbtn(_links, text="☕ حمایت تومانی  ↗", style="Ghost.TButton", bg=CARD,
               command=lambda: _wb.open(
                   "https://coffeebede.com/loopayeh")).pack(side="left", ipadx=10, ipady=4)
        mkbtn(_ab, text="Close", style="Accent.TButton", bg=CARD,
               command=_ab.destroy).pack(pady=(16, 20))
        # center over main window instead of top-left corner
        try:
            _ab.update_idletasks()
            _rx, _ry = root.winfo_x(), root.winfo_y()
            _rw, _rh = root.winfo_width(), root.winfo_height()
            _aw, _ah = _ab.winfo_width(), _ab.winfo_height()
            _ab.geometry("+%d+%d" % (_rx + (_rw - _aw) // 2,
                                     _ry + (_rh - _ah) // 2))
        except Exception:
            pass
        # stay on top of the just-opened main window (first-run case)
        try:
            _ab.lift()
            _ab.after(100, _ab.lift)
        except Exception:
            pass

    def check_updates(manual=False):
        """Check GitHub releases for a newer build (stdlib only)."""
        try:
            import updater as _up
        except Exception as e:
            if manual:
                statusvar.set("Update check failed: %s" % e)
            return
        if manual:
            statusvar.set("Checking for updates...")

        def _done(info):
            def _ui():
                if not info:
                    if manual:
                        statusvar.set("No releases found (or offline)")
                    return
                try:
                    newer = _up.is_newer(info.get("tag", ""), APP_VERSION)
                except Exception:
                    newer = False
                if newer:
                    _show_update_dialog(info)
                elif manual:
                    statusvar.set("Up to date (%s)" % APP_VERSION)
            try:
                root.after(0, _ui)
            except Exception:
                pass
        _settings = _web_settings()
        _repo = _up.resolve_update_repo(UPDATE_REPO,
                                        _settings.get("update_repo", ""))
        _up.check_in_background(_repo, _done)

    def _show_update_dialog(info):
        try:
            import updater as _up
        except Exception:
            return
        tag = info.get("tag", "")
        dlg = tk.Toplevel(root)
        dlg.title("Update available")
        dlg.configure(bg=BG)
        try:
            dlg.transient(root)
            dlg.grab_set()
        except Exception:
            pass
        try:
            _center_on_root(dlg)
        except NameError:
            pass
        tk.Label(dlg, text="A new version is available:", bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(dlg, text="%s  (you have %s)" % (info.get("name", tag),
                                                  APP_VERSION),
                 bg=BG, fg=TEXT, font=FONT).pack(anchor="w", padx=16)
        _body = (info.get("body", "") or "").strip().split("\n")
        _notes = "\n".join(_body[:12])
        if _notes:
            _tx = tk.Text(dlg, bg=CARD, fg=TEXT, font=FONT_SMALL,
                          wrap="word", borderwidth=0, padx=10, pady=10,
                          height=8, width=60)
            _tx.pack(fill="both", expand=True, padx=16, pady=(10, 0))
            _tx.insert("end", _notes)
            _tx.config(state="disabled")
        _prog = tk.StringVar(value="")
        tk.Label(dlg, textvariable=_prog, bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(anchor="w", padx=16, pady=(6, 0))
        _btns = tk.Frame(dlg, bg=BG)
        _btns.pack(fill="x", padx=16, pady=14)

        def _dl():
            _asset = _up.pick_exe_asset(info, (UPDATE_EXE,))
            if not _asset:
                _prog.set("No .exe found in this release")
                return
            _prog.set("Downloading %s..." % _asset["name"])
            for _b in _btns.winfo_children():
                try:
                    _b.config(state="disabled")
                except Exception:
                    pass

            def _work():
                try:
                    import tempfile as _tf
                    _tmp = _tf.mkdtemp(prefix="update_")
                    _dest = os.path.join(_tmp, _asset["name"])

                    def _pg(got, total):
                        if total:
                            root.after(0, _prog.set,
                                       "Downloading... %d%%"
                                       % (got * 100 // total))
                    _up.download(_asset["url"], _dest, progress=_pg)
                except Exception as e:
                    root.after(0, _prog.set, "Download failed: %s" % e)
                    return

                def _fin():
                    try:
                        if _up.stage_and_restart(_dest):
                            try:
                                dlg.destroy()
                            except Exception:
                                pass
                            root.after(300, root.destroy)
                        else:
                            _prog.set("Saved to %s (dev mode)" % _dest)
                    except Exception as e:
                        _prog.set("Update failed: %s" % e)
                root.after(0, _fin)
            import threading as _th
            _th.Thread(target=_work, daemon=True).start()
        ttk.Button(_btns, text="Download + Restart",
                   style="Accent.TButton", command=_dl).pack(side="left")
        ttk.Button(_btns, text="Later", style="Ghost.TButton",
                   command=dlg.destroy).pack(side="left", padx=(8, 0))

    def browse():
        d = filedialog.askdirectory(title="Select folder of games")
        if d:
            state["pending"] = d
            pathvar.set(d + "  -  press Scan")
            statusvar.set("Folder selected - press Scan to start")

    def _depth():
        # 6 reaches PS4|PS5/<kind>/DLC/<Game>/ files from a drive root
        # (the I: standard layout is 6 levels deep); shallower roots
        # simply finish faster.
        return 6

    def scan_drives():
        import shutil
        drives = list_drives(include_system=True)
        if not drives:
            statusvar.set("No drives found")
            return
        dlg = tk.Toplevel(root)
        dlg.title("Choose drives to scan")
        dlg.configure(bg=BG)
        dlg.transient(root)
        dlg.grab_set()
        try:
            _center_on_root(dlg)
        except NameError:
            pass
        ttk.Label(dlg, text="Tick the drives to scan:",
                  style="Muted.TLabel").pack(anchor="w", padx=16,
                                             pady=(14, 6))
        _vars = []
        for _d in drives:
            try:
                _u = shutil.disk_usage(_d)
                _info = "%s  (%s free of %s)" % (
                    _d, fmt_size(_u.free), fmt_size(_u.total))
            except Exception:
                _info = _d
            _v = tk.BooleanVar(value=(_d.upper() != "C:/"))
            tk.Checkbutton(dlg, text=_info, variable=_v, bg=BG, fg=TEXT,
                           selectcolor=CARD2, activebackground=BG,
                           activeforeground=TEXT, font=FONT).pack(
                               anchor="w", padx=16)
            _vars.append((_d, _v))
        _btns = ttk.Frame(dlg)
        _btns.pack(fill="x", padx=16, pady=14)
        def _ok():
            sel = [_d for _d, _v in _vars if _v.get()]
            dlg.destroy()
            if not sel:
                statusvar.set("No drives ticked")
                return
            load(sel, _depth())
        ttk.Button(_btns, text="Scan", style="Accent.TButton",
                   command=_ok).pack(side="left")
        ttk.Button(_btns, text="Cancel", style="Ghost.TButton",
                   command=dlg.destroy).pack(side="left", padx=(8, 0))

    def scan_now():
        d = state.get("pending") or state.get("folder")
        if not d:
            browse()
            return
        load(d, _depth())

    def refresh(focus="__keep__"):
        """Re-sort + re-filter the loaded items without re-scanning.

        focus: path to focus after rebuild, or "__keep__" (default) to
        keep the currently focused row so keyboard control never drops.
        """
        all_items = state.get("all_items", [])
        _chk = state.get("checked", set())
        # picked games are exempt from filters - they always stay visible.
        # they rejoin the SAME sorted list (no teleport to top): pick_order
        # drives export order, so the display never reorders on pick.
        exempt = [it for it in all_items if it.get("path") in _chk]
        items = [it for it in all_items if it.get("path") not in _chk]
        want = {f for f, v in state.get("fmtbtns", {}).items()
                if v.get()} if state.get("fmtbtns") else set(FMTS)
        items = [it for it in items if it.get("fmt", "?") in want]
        _fav = state.get("farsivar")
        if _fav is not None and _fav.get():
            items = [it for it in items if it.get("fa")]
        _p3 = state.get("ps3var")
        _p4 = state.get("ps4var")
        _p5 = state.get("ps5var")
        if _p3 is not None and _p4 is not None and _p5 is not None and not (
                _p3.get() and _p4.get() and _p5.get()):
            items = [it for it in items
                     if (_p3.get() and console_of(it) == "ps3")
                     or (_p4.get() and console_of(it) == "ps4")
                     or (_p5.get() and console_of(it) == "ps5")]
        _sv = state.get("searchvar")
        if _sv is not None:
            _q = _sv.get().strip().lower()
            if _q == (state.get("_search_hint") or "").lower():
                _q = ""  # watermark text is not a real query
            if _q:
                items = [it for it in items
                         if _q in (it.get("title") or "").lower()
                         or _q in (it.get("title_id") or "").lower()]
        _dlc_hidden = 0
        _upd_hidden = 0
        _dlcv = state.get("dlcvar")
        if _dlcv is not None and _dlcv.get():
            _before = len(items)
            items = [it for it in items if not is_dlc(it)]
            _dlc_hidden = _before - len(items)
        _updv = state.get("hideupdvar")
        if _updv is not None and _updv.get():
            _before = len(items)
            items = [it for it in items if not is_patch(it)]
            _upd_hidden = _before - len(items)
        _drvs = state.get("drivevars") or {}
        _on = {d for d, v in _drvs.items()
               if v.get()} if _drvs else None
        if _on is not None:
            items = [it for it in items if drive_of(it) in _on]
        # slim library stats over the whole scanned library
        try:
            _counts = {"game": 0, "patch": 0, "dlc": 0}
            for it in all_items:
                _p = ptype_of(it)
                if _p in _counts:
                    _counts[_p] += 1
            _counts["total"] = len(all_items)
            for _key, (_sl, _cap) in (state.get("stat_labels") or {}).items():
                _sl.config(text="%s %d" % (_cap, _counts.get(_key, 0)))
        except Exception:
            pass
        key_fn = SORTS.get(state.get("sort", "size"), SORTS["size"])[1]
        items = exempt + items
        items.sort(key=key_fn)
        _explicit_focus = focus != "__keep__"
        if focus == "__keep__":
            try:
                _fs = tree.selection()
                focus = (_row_path(_fs[0]) if _fs else None)
            except Exception:
                focus = None
        state["items"] = items
        state["_sep"] = None
        tree.delete(*tree.get_children())
        _rowmap, _rowrev = {}, {}
        for _i, it in enumerate(items):
            _is_pick = it.get("path") in _chk
            _mark = "\u2611" if _is_pick else "\u2610"
            _pt = ptype_of(it)
            try:
                _mt = it.get("mtime") or it.get("ctime") or 0
                import datetime as _dtm
                _mod = (_dtm.datetime.fromtimestamp(_mt)
                        .strftime("%Y-%m-%d %H:%M") if _mt else "-")
            except Exception:
                _mod = "-"
            try:
                _fn = os.path.basename((it.get("path") or "").rstrip("/\\"))
                _fn = (_fn[:42] + "...") if len(_fn) > 45 else _fn
            except Exception:
                _fn = "-"
            _rid = tree.insert("", "end", text=it["title"][:80],
                        values=(_mark, PTYPE_LABEL.get(_pt, "?"),
                                it["title_id"], it.get("fmt", ""),
                                it["version"], it["size_str"], _mod, _fn),
                        tags=(("picked-row",) if _is_pick else ())
                        + (fmt_tag(it), "ptype-" + _pt))
            _rowmap[_rid] = _i
            _rowrev[_i] = _rid
        state["_rowmap"] = _rowmap
        state["_rowrev"] = _rowrev

        if focus:
            for _i, _it in enumerate(items):
                if _it.get("path") == focus:
                    _rid = state.get("_rowrev", {}).get(_i)
                    if _rid:
                        tree.focus(_rid)
                        tree.selection_set(_rid)
                        # auto-scroll only for explicit jumps (keyboard nav):
                        # on reload/scan/sort the view must NOT jump back
                        # down to a stale bottom selection
                        if _explicit_focus:
                            tree.see(_rid)
                    break
        update_pick()
        _tot = sum((it.get("size", 0) or 0) for it in items)
        _n = len(items)
        _cnt = "%d game%s · %s" % (_n, "" if _n == 1 else "s",
                                   fmt_size(_tot))
        if _dlc_hidden or _upd_hidden:
            _hid = []
            if _dlc_hidden:
                _hid.append("%d DLC" % _dlc_hidden)
            if _upd_hidden:
                _hid.append("%d updates" % _upd_hidden)
            _cnt += " (%s hidden)" % ", ".join(_hid)
        countvar.set(_cnt)
        selvar.set("")
        if items:
            show_cover(0)

    def load(folder, depth=2, fresh=False):
        state["folder"] = folder
        state["pending"] = folder if isinstance(folder, str) else ""
        if isinstance(folder, str):
            pathvar.set((os.path.basename(folder) or folder)
                        + f"  (depth {depth})")
        else:
            pathvar.set("All drives (%d)  (depth %d)"
                        % (len(folder), depth))
        statusvar.set(("Refreshing (depth %d, fresh)..." if fresh
                       else "Scanning (depth %d)...") % depth)
        # progress bar row (created once)
        try:
            bar = state.get("bar")
            if bar is None:
                bar = ttk.Progressbar(right, mode="determinate", maximum=100)
                bar.pack(side="bottom", fill="x", pady=(4, 0))
                state["bar"] = bar
            bar["value"] = 0
        except Exception:
            bar = None
        t0 = _time.time()

        def prog(n, total, _nm):
            def _ui():
                try:
                    if bar is not None:
                        bar["value"] = 100.0 * n / max(1, total)
                    statusvar.set(f"Scanning {n}/{total}...")
                except Exception:
                    pass
            try:
                root.after(0, _ui)
            except Exception:
                pass

        def work():
            items, errors = scan_folder(folder, progress=prog, depth=depth,
                                          fresh=fresh)
            def _done():
                state["all_items"] = items
                state["checked"] = set()
                state["pick_order"] = []
                state["hist"] = []
                rebuild_drives()
                refresh()
                dt = _time.time() - t0
                base = f"OK - {len(items)} games in {dt:.0f}s"
                statusvar.set(base + (f", {len(errors)} skipped" if errors else ""))
                try:
                    if bar is not None:
                        bar["value"] = 100
                except Exception:
                    pass
            try:
                root.after(0, _done)
            except Exception:
                pass
        _th.Thread(target=work, daemon=True).start()

    def checked_items():
        _chk = state.get("checked", set())
        _ord = state.get("pick_order", [])
        _pos = {p: i for i, p in enumerate(_ord)}
        got = [it for it in state["items"] if it.get("path") in _chk]
        got.sort(key=lambda it: _pos.get(it.get("path"), 10 ** 9))
        return got

    def update_pick():
        pick = checked_items()
        if pick:
            _st = sum((it.get("size", 0) or 0) for it in pick)
            pickvar.set("\u2611 %d picked \u00b7 %s"
                        % (len(pick), fmt_size(_st)))
        else:
            pickvar.set("")

    def _flip(idx):
        items = state["items"]
        if idx < 0 or idx >= len(items):
            return None
        key = items[idx].get("path")
        _chk = state.setdefault("checked", set())
        _ord = state.setdefault("pick_order", [])
        if key in _chk:
            _chk.discard(key)
            try:
                _ord.remove(key)
            except ValueError:
                pass
        else:
            _chk.add(key)
            if key not in _ord:
                _ord.append(key)
        return key

    def _focus_path(path, fallback=0):
        items = state["items"]
        idx = fallback
        for i, it in enumerate(items):
            if it.get("path") == path:
                idx = i
                break
        rowid = state.get("_rowrev", {}).get(idx)
        if rowid:
            tree.focus(rowid)
            tree.selection_set(rowid)
            tree.see(rowid)

    def _push_hist():
        _h = state.setdefault("hist", [])
        _h.append((set(state.get("checked", set())),
                   list(state.get("pick_order", []))))
        if len(_h) > 50:
            del _h[0]

    def on_undo(_e=None):
        _h = state.get("hist", [])
        if not _h:
            statusvar.set("Nothing to undo")
            return "break"
        _c, _o = _h.pop()
        if isinstance(_c, set):  # old entries stored set only
            _o = [p for p in state.get("pick_order", []) if p in _c]
            _o += [p for p in _c if p not in _o]
        state["checked"] = set(_c)
        state["pick_order"] = list(_o)
        _first = _o[0] if _o else None
        refresh(_first)
        try:
            tree.focus_set()
        except Exception:
            pass
        _n = len(state.get("checked", set()))
        statusvar.set("Undone - %d picked" % _n)
        return "break"

    def _flash_path(path, ms=350):
        """Brief accent flash on a row (pick feedback animation)."""
        try:
            items = state.get("items", [])
            idx = next((i for i, it in enumerate(items)
                        if it.get("path") == path), None)
            if idx is None:
                return
            rowid = state.get("_rowrev", {}).get(idx)
            if not rowid or not tree.exists(rowid):
                return
            it = items[idx]
            base_tags = (("picked-row",) if it.get("path") in state.get(
                "checked", set()) else ()) + (fmt_tag(it),
                                              "ptype-" + ptype_of(it))
            tree.item(rowid, tags=("flash",) + base_tags)

            def _unflash(_r=rowid, _bt=base_tags):
                try:
                    if tree.exists(_r):
                        tree.item(_r, tags=_bt)
                except Exception:
                    pass
            root.after(ms, _unflash)
        except Exception:
            pass

    def toggle_row(rowid):
        idx = _item_index(rowid)
        if idx is None:
            return
        _push_hist()
        key = _flip(idx)
        if key is None:
            return
        refresh(key)
        _flash_path(key)

    def _passes_filters(it):
        """True if it matches the current filter row (ignores pick-exempt)."""
        want = {f for f, v in state.get("fmtbtns", {}).items()
                if v.get()} if state.get("fmtbtns") else set(FMTS)
        if it.get("fmt", "?") not in want:
            return False
        _fav = state.get("farsivar")
        if _fav is not None and _fav.get() and not it.get("fa"):
            return False
        _p3 = state.get("ps3var")
        _p4 = state.get("ps4var")
        _p5 = state.get("ps5var")
        if _p3 is not None and _p4 is not None and _p5 is not None and not (
                _p3.get() and _p4.get() and _p5.get()):
            if not ((_p3.get() and console_of(it) == "ps3")
                    or (_p4.get() and console_of(it) == "ps4")
                    or (_p5.get() and console_of(it) == "ps5")):
                return False
        _sv = state.get("searchvar")
        if _sv is not None:
            _q = _sv.get().strip().lower()
            if _q == (state.get("_search_hint") or "").lower():
                _q = ""
            if _q and _q not in (it.get("title") or "").lower() \
                    and _q not in (it.get("title_id") or "").lower():
                return False
        _dlcv = state.get("dlcvar")
        if _dlcv is not None and _dlcv.get() and is_dlc(it):
            return False
        _updv = state.get("hideupdvar")
        if _updv is not None and _updv.get() and is_patch(it):
            return False
        _drv = state.get("drivevars") or {}
        _on = {d for d, v in _drv.items() if v.get()} if _drv else None
        if _on is not None and drive_of(it) not in _on:
            return False
        return True

    def rebuild_drives():
        """Refill the drive checkbox bar from the scanned library."""
        try:
            _frame = state.get("driveframe")
            if _frame is None:
                return
            for _w in list(_frame.winfo_children()):
                try:
                    _w.destroy()
                except Exception:
                    pass
            _dvars = {}
            _drvs = sorted({drive_of(it)
                            for it in state.get("all_items", [])})
            if not _drvs:
                _hint = tk.Label(_frame, text="scan first", bg=BG, fg=MUTED,
                                 font=FONT_SMALL)
                _hint.pack(side="left", padx=(8, 0))
                state["_drive_hint"] = _hint
            for _d in _drvs:
                _v = tk.BooleanVar(value=True)
                tk.Checkbutton(_frame, text=_d, variable=_v, bg=BG, fg=TEXT,
                               selectcolor=CARD2, activebackground=BG,
                               activeforeground=TEXT, font=FONT_SMALL,
                               command=lambda: refresh()).pack(side="left",
                                                               padx=(8, 0))
                _dvars[_d] = _v
            state["drivevars"] = _dvars
        except Exception:
            pass

    def toggle_all():
        items = state["items"]
        if not items:
            return
        _push_hist()
        _chk = state.setdefault("checked", set())
        _ord = state.setdefault("pick_order", [])
        vis = [it.get("path") for it in items if _passes_filters(it)]
        if all(k in _chk for k in vis):
            for k in vis:
                _chk.discard(k)
                try:
                    _ord.remove(k)
                except ValueError:
                    pass
        else:
            for k in vis:
                if k not in _chk:
                    _chk.add(k)
                    _ord.append(k)
        refresh()

    def select_all():
        items = [it for it in state.get("items", []) if _passes_filters(it)]
        if not items:
            return
        _push_hist()
        _chk = state.setdefault("checked", set())
        _ord = state.setdefault("pick_order", [])
        for it in items:
            k = it.get("path")
            if k and k not in _chk:
                _chk.add(k)
                _ord.append(k)
        refresh()
        statusvar.set("%d picked" % len(_chk))

    def deselect_all():
        if not state.get("checked"):
            return
        _push_hist()
        state["checked"] = set()
        state["pick_order"] = []
        refresh()
        statusvar.set("Pick cleared")

    def _item_index(rowid):
        if not rowid:
            return None
        try:
            return state.get("_rowmap", {}).get(rowid)
        except Exception:
            return None

    def _row_path(rowid):
        try:
            _ix = _item_index(rowid)
            if _ix is None:
                return None
            return state["items"][_ix].get("path")
        except Exception:
            return None

    def _drop_move(src, target_rowid):
        _chk = state.get("checked", set())
        _ord = state.get("pick_order", [])
        if not src or src not in _chk or src not in _ord:
            return
        tgt = _row_path(target_rowid)
        if target_rowid and target_rowid == state.get("_sep"):
            _push_hist()
            _ord.remove(src)
            _ord.append(src)
            refresh(src)
            statusvar.set("Moved to #%d of picked" % (_ord.index(src) + 1))
            return
        _push_hist()
        _i = _ord.index(src)
        _ord.remove(src)
        if tgt and tgt in _ord:
            _ord.insert(_ord.index(tgt), src)
        elif tgt == src or tgt is None:
            _ord.insert(min(_i, len(_ord)), src)
        else:
            _ord.append(src)
        refresh(src)
        statusvar.set("Moved to #%d of picked" % (_ord.index(src) + 1))

    def on_press(e):
        state["_drag"] = {"x": e.x, "y": e.y, "moved": False,
                          "src": _row_path(tree.identify_row(e.y))}

    def on_motion(e):
        _d = state.get("_drag")
        if not _d or not _d.get("src"):
            return
        if (not _d["moved"]
                and abs(e.x - _d["x"]) + abs(e.y - _d["y"]) < 6):
            return
        _d["moved"] = True
        _chk = state.get("checked", set())
        if _d["src"] not in _chk:
            return
        _tgt = _row_path(tree.identify_row(e.y))
        _ord = state.get("pick_order", [])
        if _tgt and _tgt in _ord:
            statusvar.set("Drop to move to #%d of picked"
                          % (_ord.index(_tgt) + 1))
        else:
            statusvar.set("Drop to move to end of picked")

    def on_release(e):
        _d = state.get("_drag") or {}
        state["_drag"] = None
        rowid = tree.identify_row(e.y)
        if _d.get("moved") and _d.get("src"):
            _drop_move(_d["src"], rowid)
            return
        if tree.identify_column(e.x) == "#1" and rowid:
            toggle_row(rowid)

    def on_space(_e):
        sel = tree.selection()
        if not sel:
            return
        idxs = []
        for rowid in sel:
            _ix = _item_index(rowid)
            if _ix is not None:
                idxs.append(_ix)
        if not idxs:
            return "break"
        _push_hist()
        before = state["items"]
        _last = max(idxs)
        nxt_path = (before[_last + 1].get("path")
                    if _last + 1 < len(before) else None)
        for _ix in idxs:
            try:
                _flip(_ix)
            except Exception:
                pass
        _flashed = [before[i].get("path") for i in idxs
                    if 0 <= i < len(before)]
        if nxt_path is not None:
            refresh(nxt_path)
        else:
            refresh()
            items = state["items"]
            if items:
                _focus_path(items[-1].get("path"), len(items) - 1)
        for _fp in _flashed:
            _flash_path(_fp)
        return "break"

    def on_arrow(_e, step):
        cur = tree.focus() or (tree.selection() or [""])[0]
        nxt = tree.next(cur) if step > 0 else tree.prev(cur)
        while nxt and _item_index(nxt) is None:
            nxt = tree.next(nxt) if step > 0 else tree.prev(nxt)
        if nxt:
            tree.focus(nxt)
            tree.selection_set(nxt)
            tree.see(nxt)
        return "break"

    def on_move(_e, step):
        sel = tree.selection()
        if not sel:
            return "break"
        try:
            _mix = _item_index(sel[0])
            if _mix is None:
                return "break"
            it = state["items"][_mix]
        except Exception:
            return "break"
        key = it.get("path")
        _ord = state.get("pick_order", [])
        if key not in state.get("checked", set()) or key not in _ord:
            return "break"
        i = _ord.index(key)
        j = i + step
        if 0 <= j < len(_ord):
            _push_hist()
            _ord[i], _ord[j] = _ord[j], _ord[i]
            refresh(key)
            statusvar.set("Moved to #%d of picked" % (j + 1))
        return "break"

    def on_double(e):
        if tree.identify_column(e.x) == "#1":
            return
        rowid = tree.identify_row(e.y)
        if rowid:
            tree.focus(rowid)
            tree.selection_set(rowid)
            open_folder()

    tree.bind("<ButtonPress-1>", on_press)
    tree.bind("<B1-Motion>", on_motion)
    tree.bind("<ButtonRelease-1>", on_release)
    tree.bind("<Double-1>", on_double)

    def on_hover(e):
        # hand cursor over the pick (✓) column — discoverability
        try:
            tree.config(cursor="hand2"
                        if tree.identify_column(e.x) == "#1" else "")
        except Exception:
            pass
    tree.bind("<Motion>", on_hover, add="+")
    # Ctrl+Z is handled ONLY by _undo_press below (single handler, no
    # <Control-z> bindings anywhere) so one keypress = one undo step.
    # Ctrl+Z must win even when focus is in the search box (Entry eats
    # <Control-z> for its own text-undo) and on Persian layout (keysym
    # differs, physical keycode is the same). Widget-level KeyPress runs
    # before the Entry class binding, so returning "break" blocks it.
    def _undo_press(_e):
        try:
            if (_e.state & 0x4) and (_e.keycode == 90 or (_e.keysym or "").lower() == "z"):
                return on_undo(_e)
        except Exception:
            pass
        return None
    for _w in (searchbox, themebox, layoutbox, sortbox, tree):
        try:
            _w.bind("<KeyPress>", _undo_press, add="+")
        except Exception:
            pass
    try:
        root.bind_all("<KeyPress>", _undo_press, add="+")
    except Exception:
        pass
    tree.bind("<space>", on_space)
    tree.bind("<Down>", lambda e: on_arrow(e, 1))
    tree.bind("<Up>", lambda e: on_arrow(e, -1))
    tree.bind("<Alt-Up>", lambda e: on_move(e, -1))
    tree.bind("<Alt-Down>", lambda e: on_move(e, 1))

    def open_folder():
        sel = tree.selection()
        items = state["items"]
        if not sel or not items:
            statusvar.set("Select a game first")
            return
        try:
            _oix = _item_index(sel[0])
            if _oix is None:
                return
            it = items[_oix]
        except Exception:
            return
        p = it.get("path", "")
        if not p:
            return
        target = p if os.path.isdir(p) else (os.path.dirname(p) or p)
        try:
            os.startfile(target)
            statusvar.set("Opened " + target)
        except Exception as e:
            statusvar.set(f"Open failed: {e}")

    def show_cover(idx):
        items = state["items"]
        if not items or idx < 0 or idx >= len(items):
            return
        it = items[idx]
        titlevar.set(it["title"])
        if not has_pil:
            covervar.config(text="(Pillow not installed)", image="")
            return
        cv = it.get("cover") or b""
        if not cv:
            covervar.config(text="(no cover)", image="")
            return
        try:
            im = PILImage.open(io.BytesIO(cv)).convert("RGB")
            im.thumbnail((190, 190))
            ph = ImageTk.PhotoImage(im)
            state["photos"] = [ph]
            covervar.config(image=ph, text="")
            covervar.image = ph
        except Exception:
            covervar.config(text="(bad cover)", image="")

    def on_select(_e):
        sel = tree.selection()
        if state.get("_sep") and state["_sep"] in sel:
            tree.selection_remove(state["_sep"])
            sel = tree.selection()
        if sel:
            _six = _item_index(sel[0])
            if _six is not None:
                show_cover(_six)
            idxs = sorted(_ix for _ix in
                          (_item_index(i) for i in sel)
                          if _ix is not None)
            pick = [state["items"][i] for i in idxs
                    if 0 <= i < len(state["items"])]
            _st = sum((it.get("size", 0) or 0) for it in pick)
            selvar.set("%d selected · %s" % (len(pick), fmt_size(_st)))
        else:
            selvar.set("")

    tree.bind("<<TreeviewSelect>>", on_select)

    def sel_or_all():
        pick = checked_items()
        if pick:
            return pick, "%d picked" % len(pick)
        sel = tree.selection()
        if sel:
            idxs = sorted(_ix for _ix in
                          (_item_index(i) for i in sel)
                          if _ix is not None)
            got = [state["items"][i] for i in idxs
                   if 0 <= i < len(state["items"])]
            return got, "%d selected" % len(got)
        return state["items"], ""

    def export():
        items, tag = sel_or_all()
        if not items:
            statusvar.set("Nothing to export - open a folder first")
            return
        dest = filedialog.asksaveasfilename(
            title="Export customer PDF", defaultextension=".pdf",
            initialfile="game-library.pdf",
            filetypes=[("PDF", "*.pdf"), ("all", "*.*")])
        if not dest:
            return
        statusvar.set("Writing PDF...")
        root.update_idletasks()
        try:
            theme = state.get("pdf_theme", "dark")
            layout = state.get("pdf_layout", "list")
            export_pdf(items, dest, theme=theme, layout=layout)
            _st = sum((it.get("size", 0) or 0) for it in items)
            extra = " (%s)" % tag if tag else ""
            statusvar.set("Saved %s - %d games · %s%s"
                          % (os.path.basename(dest), len(items),
                             fmt_size(_st), extra))
        except Exception as e:
            statusvar.set(f"PDF failed: {e}")

    def export_txt_ui():
        items, tag = sel_or_all()
        if not items:
            statusvar.set("Nothing to export - open a folder first")
            return
        dest = filedialog.asksaveasfilename(
            title="Export TXT list", defaultextension=".txt",
            initialfile="game-library.txt",
            filetypes=[("Text", "*.txt"), ("all", "*.*")])
        if not dest:
            return
        try:
            export_txt(items, dest)
            extra = " (%s)" % tag if tag else ""
            statusvar.set("Saved %s - %d games%s"
                          % (os.path.basename(dest), len(items), extra))
        except Exception as e:
            statusvar.set(f"TXT failed: {e}")

    def copy_txt_ui():
        items, tag = sel_or_all()
        if not items:
            statusvar.set("Nothing to copy - open a folder first")
            return
        try:
            txt = format_txt(items)
            root.clipboard_clear()
            root.clipboard_append(txt)
            root.update_idletasks()
            extra = " (%s)" % tag if tag else ""
            statusvar.set("Copied %d games%s - paste anywhere (Ctrl+V)"
                          % (len(items), extra))
        except Exception as e:
            statusvar.set(f"Copy failed: {e}")

    def save_lib():
        items = state["all_items"]
        if not items:
            statusvar.set("Nothing to save - open a folder first")
            return
        dest = filedialog.asksaveasfilename(
            title="Save library snapshot", defaultextension=LIB_EXT,
            initialfile="my-games" + LIB_EXT,
            filetypes=[("Game list", "*" + LIB_EXT), ("all", "*.*")])
        if not dest:
            return
        try:
            save_library(items, dest)
            statusvar.set("Library saved - %d games (%s)"
                          % (len(items), os.path.basename(dest)))
        except Exception as e:
            statusvar.set(f"Save failed: {e}")

    def open_lib():
        src = filedialog.askopenfilename(
            title="Open library snapshot",
            filetypes=[("Game list", "*" + LIB_EXT),
                       ("JSON", "*.json"), ("all", "*.*")])
        if not src:
            return
        try:
            items = load_library(src)
        except Exception as e:
            statusvar.set(f"Open failed: {e}")
            return
        key_fn = SORTS.get(state.get("sort", "size"), SORTS["size"])[1]
        items.sort(key=key_fn)
        state["all_items"] = items
        state["checked"] = set()
        state["pick_order"] = []
        state["hist"] = []
        state["folder"] = ""
        pathvar.set(os.path.basename(src) + " (library)")
        refresh()
        _st = sum((it.get("size", 0) or 0) for it in items)
        statusvar.set("Library - %d games · %s (no HDD needed)"
                      % (len(items), fmt_size(_st)))

    # ---------- Rename (pkg-viewer style) + Undo/return ----------
    def _set_undo_enabled(on):
        try:
            state.get("undobtn").config(state="normal" if on else "disabled")
        except Exception:
            pass

    def _apply_path_move(old, new):
        for _lst in (state.get("all_items", []), state.get("items", [])):
            for _it in _lst:
                if os.path.normcase(_it.get("path") or "") == \
                        os.path.normcase(old):
                    _it["path"] = new
        _chk = state.get("checked", set())
        if old in _chk:
            _chk.discard(old)
            _chk.add(new)
        _ord = state.get("pick_order", [])
        for _i, _p in enumerate(_ord):
            if os.path.normcase(_p) == os.path.normcase(old):
                _ord[_i] = new

    def _focused_item():
        try:
            sel = tree.selection()
            if sel:
                ix = _item_index(sel[0])
                if ix is not None:
                    return state["items"][ix]
        except Exception:
            pass
        items = state.get("items", [])
        return items[0] if items else None

    def show_rename():
        it = _focused_item()
        if not it:
            statusvar.set("Select a game first")
            return
        old_path = it.get("path") or ""
        if not old_path or not os.path.exists(old_path):
            statusvar.set("Original file not found")
            return
        if is_official_pkg(it):
            # Retail pkgs keep their content-ID names: the device only
            # accepts a split set (_0.._N) when every part shares one
            # stem. Never rename; use Fix official to repair bad names.
            statusvar.set("Official packages are never renamed "
                          "(device requires original names)")
            return
        base = build_clean_name_from_item(it)
        if not base:
            statusvar.set("Not enough info to build a name")
            return
        is_dir = os.path.isdir(old_path)
        _r, ext = os.path.splitext(os.path.basename(old_path)) \
            if not is_dir else ("", "")
        dlg = tk.Toplevel(root)
        dlg.title("Rename")
        dlg.configure(bg=BG)
        dlg.transient(root)
        dlg.grab_set()
        dlg.resizable(False, False)
        tk.Label(dlg, text="Old name:", bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(fill="x", padx=14,
                                                   pady=(12, 0))
        tk.Label(dlg, text=os.path.basename(old_path), bg=BG, fg=TEXT,
                 font=FONT, anchor="w", wraplength=420,
                 justify="left").pack(fill="x", padx=14)
        tk.Label(dlg, text="New name:", bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(fill="x", padx=14,
                                                   pady=(10, 0))
        namevar = tk.StringVar(value=base + ext)
        entry = tk.Entry(dlg, textvariable=namevar, bg=CARD2, fg=TEXT,
                         font=FONT_MID, width=52, insertbackground=TEXT,
                         relief="flat")
        entry.pack(fill="x", padx=14, pady=(2, 4))
        partframe = tk.Frame(dlg, bg=BG)
        partframe.pack(fill="x", padx=14, pady=(2, 0))
        tk.Label(partframe, text="Include:", bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(side="left")
        _pvars = {}

        def _parts_now():
            return {k: _pvars[k].get() for k, _ in NAME_PARTS}

        def _refresh_name(*_a):
            _b = build_clean_name_from_item(it, parts=_parts_now())
            if _b:
                namevar.set(_b + ext)
            else:
                msgvar.set("Tick at least one part")
        for _k, _lbl in NAME_PARTS:
            _v = tk.BooleanVar(value=True)
            _pvars[_k] = _v
            tk.Checkbutton(partframe, text=_lbl, variable=_v, bg=BG,
                           fg=TEXT, selectcolor=CARD2, activebackground=BG,
                           activeforeground=TEXT, font=FONT_SMALL,
                           command=_refresh_name).pack(side="left",
                                                       padx=(8, 0))
        entry.focus_set()
        entry.select_range(0, "end")
        msgvar = tk.StringVar(value="")
        tk.Label(dlg, textvariable=msgvar, bg=BG, fg="#e17b7b",
                 font=FONT_SMALL, anchor="w").pack(fill="x", padx=14)

        def _do_rename():
            new_name = sanitize_filename_part(namevar.get(), limit=200)
            if not new_name:
                msgvar.set("Name is empty")
                return
            if not is_dir and "." not in new_name and ext:
                new_name += ext
            new_path = os.path.join(os.path.dirname(old_path), new_name)
            if os.path.normcase(new_path) == os.path.normcase(old_path):
                msgvar.set("Name unchanged")
                return
            if os.path.exists(new_path):
                msgvar.set("A file with this name already exists")
                return
            try:
                os.rename(old_path, new_path)
            except Exception as ex:
                msgvar.set(f"Error: {ex}")
                return
            _apply_path_move(old_path, new_path)
            state.setdefault("undo_stack", []).append(
                (old_path, new_path))
            _set_undo_enabled(True)
            refresh(new_path)
            statusvar.set("Renamed to " + os.path.basename(new_path))
            dlg.destroy()

        btns = tk.Frame(dlg, bg=BG)
        btns.pack(fill="x", padx=14, pady=(6, 14))
        mkbtn(btns, text="Rename", style="Accent.TButton",
              command=_do_rename).pack(side="left")
        mkbtn(btns, text="Batch (picked)", style="Ghost.TButton",
              command=lambda: (dlg.destroy(), show_batch())).pack(
                  side="left", padx=(8, 0))
        mkbtn(btns, text="Cancel", style="Ghost.TButton",
              command=dlg.destroy).pack(side="right")
        dlg.bind("<Return>", lambda _e: _do_rename())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        _center_on_root(dlg)

    def show_batch():
        cands = checked_items()
        if not cands:
            try:
                sel = tree.selection()
                idxs = sorted(_ix for _ix in
                              (_item_index(i) for i in sel)
                              if _ix is not None)
                cands = [state["items"][i] for i in idxs
                         if 0 <= i < len(state["items"])]
            except Exception:
                cands = []
        if not cands:
            cands = list(state.get("items", []))
        if not cands:
            statusvar.set("Nothing to rename")
            return
        plan = []
        stat = {}

        def _build_plan(pattern, parts):
            del plan[:]
            for _k in ("official", "missing", "empty", "same", "exists"):
                stat[_k] = 0
            for _it in cands:
                _old = _it.get("path") or ""
                if is_official_pkg(_it):
                    stat["official"] += 1
                    continue
                _base = build_name_from_template(_it, pattern, parts)
                if not _old or not os.path.exists(_old):
                    stat["missing"] += 1
                    continue
                if not _base:
                    stat["empty"] += 1
                    continue
                _isd = os.path.isdir(_old)
                _ext = "" if _isd else os.path.splitext(
                    os.path.basename(_old))[1]
                _new = os.path.join(os.path.dirname(_old), _base + _ext)
                if os.path.normcase(_old) == os.path.normcase(_new):
                    stat["same"] += 1
                    continue
                if os.path.exists(_new):
                    stat["exists"] += 1
                    continue
                plan.append((_it, _old, _new))

        def _stat_note():
            bits = []
            if stat.get("same"):
                bits.append("%d already match this pattern" % stat["same"])
            if stat.get("exists"):
                bits.append("%d target names already exist"
                            % stat["exists"])
            if stat.get("empty"):
                bits.append("%d would get an empty name" % stat["empty"])
            if stat.get("official"):
                bits.append("%d official package%s skipped (never renamed)"
                            % (stat["official"],
                               "" if stat["official"] == 1 else "s"))
            if stat.get("missing"):
                bits.append("%d not found on disk" % stat["missing"])
            return " · ".join(bits)

        _build_plan(state.get("name_pattern") or DEFAULT_NAME_TEMPLATE,
                    {k: True for k, _ in NAME_PARTS})
        dlg = tk.Toplevel(root)
        dlg.title(f"Batch rename ({len(plan)} items)")
        dlg.configure(bg=BG)
        dlg.transient(root)
        dlg.grab_set()
        dlg.geometry("760x480")
        _center_on_root(dlg, 760, 480)
        dlg.minsize(620, 380)
        btns = tk.Frame(dlg, bg=BG)
        btns.pack(side="bottom", fill="x", padx=14, pady=(6, 14))
        msgvar = tk.StringVar(value="Double-click a row to exclude it.")
        tk.Label(dlg, textvariable=msgvar, bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(side="bottom", fill="x",
                                                   padx=14)
        incframe = tk.Frame(dlg, bg=BG)
        incframe.pack(side="top", fill="x", padx=12, pady=(12, 0))
        tk.Label(incframe, text="Include:", bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(side="left")
        _pvars = {}
        for _k, _lbl in NAME_PARTS:
            _v = tk.BooleanVar(value=True)
            _pvars[_k] = _v
            tk.Checkbutton(incframe, text=_lbl, variable=_v, bg=BG,
                           fg=TEXT, selectcolor=CARD2, activebackground=BG,
                           activeforeground=TEXT, font=FONT_SMALL,
                           command=lambda: _apply_pattern()).pack(
                               side="left", padx=(8, 0))
        partframe = tk.Frame(dlg, bg=BG)
        partframe.pack(side="top", fill="x", padx=12, pady=(8, 0))
        tk.Label(partframe, text="Pattern:", bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(side="left")
        patvar = tk.StringVar(value=state.get("name_pattern")
                              or DEFAULT_NAME_TEMPLATE)
        patentry = ttk.Entry(partframe, textvariable=patvar)
        patentry.pack(side="left", fill="x", expand=True, padx=(6, 0))
        tk.Label(dlg, text="tokens: " + NAME_TOKENS_HINT
                 + "   (unticked parts are dropped)", bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(side="top", fill="x",
                                                   padx=14, pady=(2, 0))
        tv = ttk.Treeview(dlg, columns=("use", "old", "new"),
                          show="headings", height=14)
        tv.heading("use", text="\u2713")
        tv.heading("old", text="current name")
        tv.heading("new", text="new name")
        tv.column("use", width=36, anchor="center")
        tv.column("old", width=260)
        tv.column("new", width=260)
        sb = ttk.Scrollbar(dlg, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="top", fill="both", expand=True, padx=12, pady=(12, 6))
        on = set(range(len(plan)))

        def _msg():
            note = _stat_note()
            if not plan:
                return ("Nothing to rename with this pattern"
                        + (" — " + note if note else "")
                        + ". Edit the pattern above.")
            return ("Double-click a row to exclude it."
                    + (" — " + note if note else ""))

        def _fill():
            for _iid in list(tv.get_children()):
                tv.delete(_iid)
            for _i, (_it, _o, _n) in enumerate(plan):
                tv.insert("", "end", iid=str(_i),
                          values=("\u2713" if _i in on else "",
                                  os.path.basename(_o),
                                  os.path.basename(_n)))
            msgvar.set(_msg())

        _pat_job = [None]

        def _apply_pattern():
            _pat_job[0] = None
            state["name_pattern"] = patvar.get()
            _parts = {k: _pvars[k].get() for k, _ in NAME_PARTS}
            _build_plan(patvar.get(), _parts)
            on.clear()
            on.update(range(len(plan)))
            try:
                dlg.title(f"Batch rename ({len(plan)} items)")
            except Exception:
                pass
            _fill()

        def _on_pattern(_e=None):
            if _pat_job[0] is not None:
                try:
                    dlg.after_cancel(_pat_job[0])
                except Exception:
                    pass
            _pat_job[0] = dlg.after(250, _apply_pattern)

        patentry.bind("<KeyRelease>", _on_pattern)
        patentry.bind("<FocusOut>", lambda _e: _apply_pattern())

        _fill()

        def _toggle(_e=None):
            sel = tv.selection()
            if not sel:
                return
            try:
                i = int(str(sel[0]))
            except Exception:
                return
            if i in on:
                on.discard(i)
            else:
                on.add(i)
            _fill()

        tv.bind("<Double-Button-1>", _toggle)

        def _do():
            sel = sorted(on)
            if not sel:
                msgvar.set("Nothing selected")
                return
            import datetime as _dt
            lines = [f"# game-library batch rename "
                     f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S}"]
            n = 0
            for _i in sel:
                _it, _o, _n = plan[_i]
                try:
                    os.rename(_long_path(_o), _long_path(_n))
                except Exception as ex:
                    lines.append(f"# FAIL {_o}\t{_n}\t{ex}")
                    continue
                _apply_path_move(_o, _n)
                state.setdefault("undo_stack", []).append((_o, _n))
                lines.append(f"{_o}\t{_n}")
                n += 1
            lp = default_batch_log()
            try:
                with open(lp, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
                state["last_batch_log"] = lp
            except Exception:
                pass
            if n:
                _set_undo_enabled(True)
                refresh()
                statusvar.set(f"Batch: renamed {n} — log: "
                              f"{os.path.basename(lp)}")
                dlg.destroy()
            else:
                msgvar.set("Nothing renamed "
                           f"(log: {os.path.basename(lp)})")

        mkbtn(btns, text="Rename selected", style="Accent.TButton",
              command=_do).pack(side="left")
        mkbtn(btns, text="Revert...", style="Ghost.TButton",
              command=lambda: show_revert()).pack(side="left", padx=(8, 0))
        mkbtn(btns, text="Close", style="Ghost.TButton",
              command=dlg.destroy).pack(side="right")

    def fix_official_ui():
        """Repair wrong official names (checked -> selected -> all).

        Finds split sets whose _0 was renamed to a pretty name and
        restores the original stem (..._0.pkg), proven by the file's
        own retail header. Unprovable cases are reported, never
        touched. Logged like a batch rename, so Revert... undoes it.
        """
        cands = checked_items()
        if not cands:
            try:
                sel = tree.selection()
                idxs = sorted(_ix for _ix in
                              (_item_index(i) for i in sel)
                              if _ix is not None)
                cands = [state["items"][i] for i in idxs
                         if 0 <= i < len(state["items"])]
            except Exception:
                cands = []
        if not cands:
            cands = list(state.get("items", []))
        if not cands:
            statusvar.set("Nothing to check - scan first")
            return
        _dirs, _seen = [], set()
        for _it in cands:
            _p = _it.get("path") or ""
            if not _p.lower().endswith(".pkg"):
                continue
            try:
                _dd = os.path.abspath(os.path.dirname(_p))
            except Exception:
                continue
            if _dd not in _seen:
                _seen.add(_dd)
                _dirs.append(_dd)
        pairs, notes = official_rename_repairs(_dirs)
        if not pairs:
            statusvar.set("Official names OK"
                          + (" (%d unfixable)" % len(notes)
                             if notes else ""))
            return
        from tkinter import messagebox as _mb
        _preview = "\n".join(
            "%s -> %s" % (os.path.basename(a), os.path.basename(b))
            for a, b in pairs[:10])
        if not _mb.askyesno(
                "Fix official names",
                "Restore original _0 names for %d file(s)?\n\n"
                % len(pairs) + _preview
                + ("\n..." if len(pairs) > 10 else "")
                + "\n\nProven by each file's own retail header."):
            return
        import datetime as _dt
        lines = [f"# game-library official fix "
                 f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S}"]
        n = 0
        for _o, _n in pairs:
            try:
                os.rename(_long_path(_o), _long_path(_n))
            except Exception as ex:
                lines.append(f"# FAIL {_o}\t{_n}\t{ex}")
                continue
            _apply_path_move(_o, _n)
            state.setdefault("undo_stack", []).append((_o, _n))
            lines.append(f"{_o}\t{_n}")
            n += 1
        lp = default_batch_log()
        try:
            with open(lp, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            state["last_batch_log"] = lp
        except Exception:
            pass
        if n:
            _set_undo_enabled(True)
            refresh()
        statusvar.set(f"Fixed {n} official name(s) - log: "
                      f"{os.path.basename(lp)}")

    def organize_ui():
        """Move scanned games into 'Game Library/<Game>/' subfolders.

        Single-folder scan -> Game Library is created inside that folder.
        All-drives scan -> one Game Library per drive (files stay on
        their own drive, never copied across drives).
        """
        # candidates: highlighted selection first (explicit choice),
        # then ticked picks, else the whole list.
        cands = []
        try:
            sel = tree.selection()
            idxs = sorted(_ix for _ix in
                          (_item_index(i) for i in sel)
                          if _ix is not None)
            cands = [state["items"][i] for i in idxs
                     if 0 <= i < len(state["items"])]
        except Exception:
            cands = []
        if not cands:
            cands = checked_items()
        if not cands:
            statusvar.set("Select items first - nothing organized")
            return
        _all = list(state.get("items", []))
        folder = state.get("folder", "")
        by_root = {}
        for it in cands:
            p = it.get("path") or ""
            if isinstance(folder, str) and folder:
                try:
                    if os.path.normcase(os.path.abspath(p)).startswith(
                            os.path.normcase(os.path.abspath(folder))):
                        by_root.setdefault(os.path.abspath(folder),
                                           []).append(it)
                        continue
                except Exception:
                    pass
            drv, _ = os.path.splitdrive(os.path.abspath(p))
            _dest = (drv + os.sep) if drv else os.path.dirname(p)
            by_root.setdefault(_dest, []).append(it)
        _preview = []
        for _rt, _its in by_root.items():
            _groups = {}
            for _it in _its:
                _groups.setdefault(_organize_group_key(_it), []).append(_it)
            _preview.append("%s -> Game Library/ (%d games, %d folders)"
                            % (_rt, len(_its), len(_groups)))
        # confirm + pick the layout in one dialog
        _odlg = tk.Toplevel(root)
        _odlg.title("Organize to folders")
        _odlg.configure(bg=BG)
        _odlg.transient(root)
        _odlg.grab_set()
        _odlg.resizable(False, False)
        tk.Label(_odlg,
                 text="Move these into 'Game Library/<Game>/' folders?",
                 bg=BG, fg=TEXT, font=FONT_MID, anchor="w").pack(
                     fill="x", padx=16, pady=(14, 6))
        tk.Label(_odlg, text="\n".join(_preview[:10])
                 + ("\n..." if len(_preview) > 10 else ""),
                 bg=BG, fg=MUTED, font=FONT_SMALL, justify="left",
                 anchor="w").pack(fill="x", padx=16)
        tk.Label(_odlg,
                 text="Only the %d selected item(s) will be moved."
                 % len(cands), bg=BG, fg=MUTED, font=FONT_SMALL,
                 anchor="w").pack(fill="x", padx=16, pady=(6, 10))
        tk.Label(_odlg, text="Layout:", bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(fill="x", padx=16)
        _modevar = tk.StringVar(value=normalize_organize_preset(
            state.get("organize_mode", DEFAULT_ORGANIZE_PRESET)))
        for _val, _txt in (
                ("per_game", "Per Game (default): <Console>/<Game>/<Kind>/ "
                             "(Updates and DLC inside; Official != FPKG)"),
                ("by_kind", "By Kind: <Console>/<Kind>/<Game>/"),
                ("by_type", "By Type: Games / Updates / DLC, DLC under <Game>"),
                ("shelf", "A-Z Shelf: <Console>/<Letter>/<Game>/<Kind>/"),
                ("flat", "Flat by Console: <Console>/<Kind>/ (flat files)")):
            tk.Radiobutton(_odlg, text=_txt, variable=_modevar, value=_val,
                           bg=BG, fg=TEXT, selectcolor=CARD2,
                           activebackground=BG, activeforeground=TEXT,
                           font=FONT_SMALL, anchor="w").pack(
                               fill="x", padx=28)
        _res = {"mode": None}
        _obtns = tk.Frame(_odlg, bg=BG)
        _obtns.pack(fill="x", padx=16, pady=14)

        def _org_ok():
            _res["mode"] = _modevar.get()
            _odlg.destroy()
        mkbtn(_obtns, text="Organize", style="Accent.TButton",
              command=_org_ok).pack(side="left")
        mkbtn(_obtns, text="Cancel", style="Ghost.TButton",
              command=_odlg.destroy).pack(side="left", padx=(8, 0))
        try:
            _center_on_root(_odlg)
        except Exception:
            pass
        _odlg.wait_window()
        if not _res["mode"]:
            return
        _mode = _res["mode"]
        state["organize_mode"] = _mode
        statusvar.set("Organizing...")
        root.update_idletasks()
        # progress popup: always-on-top so minimizing the main window
        # can NOT hide an in-flight organize (non-modal, no cancel:
        # moves are atomic per item, aborting mid-run would strand files)
        _orgdlg = tk.Toplevel(root)
        _orgdlg.title("Organizing...")
        try:
            _orgdlg.transient(root)
            _orgdlg.attributes("-topmost", True)
            _orgdlg.resizable(False, False)
            _orgdlg.protocol("WM_DELETE_WINDOW", lambda: None)
        except Exception:
            pass
        _orglbl = ttk.Label(_orgdlg, text="Preparing...",
                            font=("Segoe UI", 10))
        _orglbl.pack(padx=18, pady=(14, 6), anchor="w")
        _orgbar = ttk.Progressbar(_orgdlg, mode="determinate",
                                  maximum=100, length=360)
        _orgbar.pack(padx=18, pady=(0, 16))
        _orgbar["value"] = 0
        try:
            _orgdlg.update_idletasks()
            _ox = root.winfo_rootx() + (root.winfo_width() - 400) // 2
            _oy = root.winfo_rooty() + (root.winfo_height() - 120) // 2
            _orgdlg.geometry("+%d+%d" % (max(0, _ox), max(0, _oy)))
        except Exception:
            pass

        def _work():
            try:
                _moved_all, _skip_all = [], []

                def _prog(n, total, _nm):
                    def _ui():
                        try:
                            _orgbar["value"] = 100.0 * n / max(1, total)
                            _orglbl.config(
                                text=f"Organizing {n}/{total} — {_nm}")
                        except Exception:
                            pass
                        statusvar.set(f"Organizing {n}/{total}...")
                    try:
                        root.after(0, _ui)
                    except Exception:
                        pass
                for _rt, _its in by_root.items():
                    _m, _s = organize_by_game(_its, _rt, progress=_prog,
                                              mode=_mode)
                    _moved_all.extend(_m)
                    _skip_all.extend(_s)
                    for _o, _n in _m:
                        _apply_path_move(_o, _n)
            except Exception as _ex:
                import traceback as _tb
                try:
                    with open(os.path.join(_app_dir(),
                                           "organize_error.log"), "a",
                              encoding="utf-8") as _fh:
                        _fh.write(_tb.format_exc() + "\n")
                except Exception:
                    pass
                # Never lose moves: a crash must still leave a move log
                # behind, otherwise moved files can not be reverted.
                try:
                    import datetime as _dt3
                    _plp = os.path.join(
                        _app_dir(),
                        "organize_%s_PARTIAL.log"
                        % _dt3.datetime.now().strftime("%Y%m%d_%H%M%S"))
                    with open(_plp, "w", encoding="utf-8") as _fh:
                        _ts = _dt3.datetime.now().strftime(
                            "%Y-%m-%d %H:%M:%S")
                        _fh.write(f"# game-library organize PARTIAL "
                                  f"(crashed: {_ex}) {_ts}\n")
                        for _o, _n in _moved_all:
                            _fh.write(f"{_o}\t{_n}\n")
                    state["last_organize_log"] = _plp
                except Exception:
                    pass

                def _fail():
                    try:
                        _orgdlg.destroy()
                    except Exception:
                        pass
                    statusvar.set(
                        "Organize failed: %s (see organize_error.log)"
                        % _ex)
                try:
                    root.after(0, _fail)
                except Exception:
                    pass
                return

            def _done():
                try:
                    _orgdlg.destroy()
                except Exception:
                    pass
                refresh()
                _msg = ("Organized %d into folders"
                        % len(_moved_all))
                if _skip_all:
                    _msg += ", %d skipped" % len(_skip_all)
                try:
                    import datetime as _dt2
                    _lp = default_organize_log()
                    with open(_lp, "w", encoding="utf-8") as _fh:
                        _fh.write(f"# game-library organize "
                                  f"{_dt2.datetime.now():%Y-%m-%d %H:%M:%S}\n")
                        for _o, _n in _moved_all:
                            _fh.write(f"{_o}\t{_n}\n")
                        for _o, _r in _skip_all:
                            _fh.write(f"# SKIP {_o}\t{_r}\n")
                    state["last_organize_log"] = _lp
                    _msg += " (log: %s)" % os.path.basename(_lp)
                except Exception:
                    pass
                statusvar.set(_msg)
            try:
                root.after(0, _done)
            except Exception:
                pass
        _th.Thread(target=_work, daemon=True).start()

    def revert_organize_ui(log_path=None):
        """Move organized games back to their original places (log-based)."""
        if not log_path:
            _init = os.path.dirname(
                state.get("last_organize_log") or "") or "."
            log_path = filedialog.askopenfilename(
                title="Select organize log", initialdir=_init,
                filetypes=[("Organize log", "organize_*.log"),
                           ("Rename log", "batch_rename_*.log"),
                           ("Log files", "*.log"),
                           ("All files", "*.*")])
            if not log_path:
                return
        pairs = parse_revert_log(log_path)
        if not pairs:
            statusvar.set("Revert: no valid entries in "
                          + os.path.basename(log_path))
            return
        # shallowest first: a parent folder must move back before the
        # child that originally lived inside it
        pairs = sorted(pairs, key=lambda p: len(
            os.path.abspath(p[0]).split(os.sep)))
        rev, skip = apply_revert(pairs)
        for cur, rst in rev:
            _apply_path_move(cur, rst)
        # best-effort: remove emptied 'Game Library' subfolders
        _emptied = sorted({os.path.dirname(cur) for cur, _ in rev},
                          key=len, reverse=True)
        for _d in _emptied:
            try:
                os.rmdir(_long_path(_d))
            except Exception:
                pass
        refresh()
        statusvar.set(f"Un-organized {len(rev)}, skipped {len(skip)} "
                      f"({os.path.basename(log_path)})")

    def undo_last_rename():
        st = state.get("undo_stack", [])
        if not st:
            statusvar.set("Nothing to undo")
            return
        old_path, new_path = st.pop()
        if not os.path.exists(new_path):
            statusvar.set("Undo failed: renamed file not found")
            _set_undo_enabled(bool(st))
            return
        if os.path.exists(old_path):
            statusvar.set("Undo failed: original name is taken")
            st.append((old_path, new_path))
            return
        try:
            os.rename(new_path, old_path)
        except Exception as ex:
            statusvar.set(f"Undo failed: {ex}")
            st.append((old_path, new_path))
            return
        _apply_path_move(new_path, old_path)
        _set_undo_enabled(bool(st))
        refresh(old_path)
        statusvar.set("Undone: back to " + os.path.basename(old_path))

    def show_revert(log_path=None):
        if not log_path:
            _init = os.path.dirname(
                state.get("last_batch_log") or "") or "."
            log_path = filedialog.askopenfilename(
                title="Select revert log", initialdir=_init,
                filetypes=[("Revert log", "batch_rename_*.log"),
                           ("Log files", "*.log"),
                           ("All files", "*.*")])
            if not log_path:
                return
        pairs = parse_revert_log(log_path)
        if not pairs:
            statusvar.set("Revert: no valid entries in "
                          + os.path.basename(log_path))
            return
        rev, skip = apply_revert(pairs)
        for cur, rst in rev:
            _apply_path_move(cur, rst)
        refresh()
        statusvar.set(f"Reverted {len(rev)}, skipped {len(skip)} "
                      f"({os.path.basename(log_path)})")

    try:
        root.update_idletasks()
        root.deiconify()
        root.update()
        _dark_titlebar(root)
    except Exception:
        pass

    def _first_run_about():
        # First launch: pop the About (support links) on top, once.
        try:
            import pathlib as _pl
            _flag = (_pl.Path(os.path.expandvars("%APPDATA%"))
                     / "Loopayeh" / "GameLibrary" / "about_shown")
            if not _flag.exists():
                show_about()
                try:
                    _flag.parent.mkdir(parents=True, exist_ok=True)
                    _flag.write_text("1", encoding="utf-8")
                except Exception:
                    pass
        except Exception:
            pass
    try:
        root.after(400, _first_run_about)
    except Exception:
        pass
    root.mainloop()


def cli_main(argv=None):
    """Command-line mode (--scan ...). Returns an exit code, or None when
    there is no CLI request (the caller then opens the GUI)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("--help", "-h"):
        print("Game Library — CLI\n"
              "  GameLibrary.exe --scan <folder|ALL> [options] [out.pdf|out.txt]\n"
              "    --sort=size|title|added   --fmt=pkg,folder   --depth=1..8\n"
              "    --console=ps5,ps4,ps3     --search=text       --farsi\n"
              "    --hide-dlc --hide-updates --fresh            --theme=light|dark\n"
              "    --layout=list|grid|covers                    --lib=<snapshot>\n"
              "    --save-lib=<snapshot>     --organize [--organize-mode=per_game|by_kind|by_type|shelf|flat|custom]\n"
              "                              [--organize-pattern='{console}/{game}/{kind}']")
        return 0
    # A windowed exe has no attached stdout: borrow the caller's console for CLI output.
    if getattr(sys, "frozen", False):
        try:
            import ctypes
            if ctypes.windll.kernel32.AttachConsole(-1):
                for _nm in ("stdout", "stderr"):
                    try:
                        setattr(sys, _nm, open("CONOUT$", "w", encoding="utf-8",
                                               errors="replace"))
                    except Exception:
                        pass
        except Exception:
            pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if len(argv) >= 2 and argv[0] == "--scan":
        folder = argv[1]
        sort = "size"
        fmts = None
        depth = 6
        fresh = False
        consoles = None
        search_q = ""
        hide_dlc = False
        hide_updates = False
        theme = "light"
        layout = "list"
        farsi_only = False
        lib = None
        save_lib_path = None
        out = None
        organize = False
        organize_mode = "per_game"
        organize_pattern = ""
        for a in argv[2:]:
            if a.startswith("--sort="):
                sort = a.split("=", 1)[1]
            elif a.startswith("--fmt="):
                fmts = [f.strip() for f in a.split("=", 1)[1].split(",") if f.strip()]
            elif a.startswith("--theme="):
                theme = a.split("=", 1)[1]
            elif a.startswith("--layout="):
                layout = a.split("=", 1)[1]
            elif a.startswith("--lib="):
                lib = a.split("=", 1)[1]
            elif a.startswith("--save-lib="):
                save_lib_path = a.split("=", 1)[1]
            elif a == "--farsi":
                farsi_only = True
            elif a == "--hide-dlc":
                hide_dlc = True
            elif a == "--hide-updates":
                hide_updates = True
            elif a == "--fresh":
                fresh = True
            elif a == "--organize":
                organize = True
            elif a.startswith("--organize-mode="):
                organize_mode = (a.split("=", 1)[1].strip().lower()
                                 .replace("-", "_"))
            elif a.startswith("--organize-pattern="):
                organize_pattern = a.split("=", 1)[1].strip()
            elif a.startswith("--console="):
                consoles = set(
                    c.strip() for c in a.split("=", 1)[1].split(",")
                    if c.strip())
            elif a.startswith("--search="):
                search_q = a.split("=", 1)[1].strip().lower()
            elif a.startswith("--depth="):
                try:
                    depth = max(1, min(8, int(a.split("=", 1)[1])))
                except Exception:
                    pass
            elif a.endswith(".pdf") or a.endswith(".txt"):
                out = a
        def _console_filter(lst):
            if consoles:
                lst = [it for it in lst if console_of(it) in consoles]
            if hide_dlc:
                lst = [it for it in lst if not is_dlc(it)]
            if hide_updates:
                lst = [it for it in lst if not is_patch(it)]
            if search_q:
                lst = [it for it in lst
                       if search_q in (it.get("title") or "").lower()
                       or search_q in (it.get("title_id") or "").lower()]
            return lst

        if lib:
            items = load_library(lib)
            if fmts:
                want = set(f.lower() for f in fmts)
                items = [it for it in items
                         if (it.get("fmt", "?") or "?").lower() in want]
            if farsi_only:
                items = [it for it in items if it.get("fa")]
            items = _console_filter(items)
            items.sort(key=SORTS.get(sort, SORTS["size"])[1])
            errors = []
        else:
            roots = (list_drives()
                     if folder.upper() in ("ALL", "ALL-DRIVES", "DRIVES")
                     else folder)
            items, errors = scan_folder(roots, sort=sort, fmts=fmts,
                                        farsi_only=farsi_only, depth=depth,
                                        fresh=fresh)
            items = _console_filter(items)
            if save_lib_path and items:
                save_library(items, save_lib_path)
                print("LIB:", save_lib_path,
                      os.path.getsize(save_lib_path), "bytes")
        _allt = sum((it.get("size", 0) or 0) for it in items)
        print("games: %d  skipped: %d  total: %s"
              % (len(items), len(errors), fmt_size(_allt)))
        if organize and items and not lib:
            by_root = {}
            for it in items:
                p = it.get("path") or ""
                if isinstance(roots, str):
                    by_root.setdefault(os.path.abspath(roots),
                                       []).append(it)
                else:
                    drv, _ = os.path.splitdrive(os.path.abspath(p))
                    by_root.setdefault(
                        (drv + os.sep) if drv else os.path.dirname(p),
                        []).append(it)
            for _rt, _its in by_root.items():
                _m, _s = organize_by_game(_its, _rt, mode=organize_mode,
                                          pattern=organize_pattern or None)
                print("ORGANIZED in %s: moved %d, skipped %d"
                      % (_rt, len(_m), len(_s)))
                for _o, _n in _m[:20]:
                    print(f"  {os.path.basename(_o)} -> "
                          f"{os.path.basename(os.path.dirname(_n))}/")
                for _o, _r in _s[:10]:
                    print("  SKIP:", os.path.basename(_o)[:80], "-", _r[:80])
        for it in items:
            print(f"  {it['title_id']} | {it['title'][:60]} | {it['region']} | "
                  f"{it['version']} | {it['size_str']} | {it.get('fmt','?')}")
        for e in errors[:10]:
            print("  SKIP:", e[:160])
        if out and items:
            if out.lower().endswith(".txt"):
                export_txt(items, out)
                print("TXT:", out, os.path.getsize(out), "bytes")
            else:
                export_pdf(items, out, theme=theme, layout=layout)
                print("PDF:", out, os.path.getsize(out), "bytes",
                      f"[{theme}/{layout}]")
        return 0
    return None


if __name__ == "__main__":
    _rc = cli_main()
    if _rc is None:
        run_gui()
