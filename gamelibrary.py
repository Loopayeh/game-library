#!/usr/bin/env python3
"""Game Library — scan a folder of PS3/PS4/PS5 games, show a table, export customer PDF.

Parse engine is imported from pkg-viewer (no copy): D:/OpenCode/pkg-viewer/pkgviewer.py
(same copy the frozen exe bundles, so source runs behave identically).
"""
import concurrent.futures as _fut
import hashlib as _hl
import io
import json as _json
import os
import sys
import tempfile
import threading as _th
import time as _time

sys.path.insert(0, os.path.join("D:", os.sep, "OpenCode", "pkg-viewer"))
from pkgviewer import (parse_pkg, read_entry_bytes, fmt_size,  # noqa: E402
                       _ps3_folder_base)

SUPPORTED_EXTS = (".pkg", ".exfat", ".ffpfsc", ".ffpkg")

SORTS = {
    "size": ("Size ↓", lambda s: (-(s.get("size", 0) or 0),
                                  (s.get("title") or "").lower())),
    "title": ("Title A–Z", lambda s: ((s.get("title") or "").lower(),)),
    "added": ("Newest added", lambda s: (-(s.get("ctime", 0) or 0),
                                         (s.get("title") or "").lower())),
}

FMTS = ("pkg", "exfat", "ffpfsc", "ffpkg", "folder")

FA_WORD = "farsi"

SHOP_NAME = "Loopayeh"

APP_VERSION = "v1.0.5"  # bump on every release — the updater compares this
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


# Same colors as the pkg-viewer format badge.
FMT_COLORS = {
    "exfat": "#e2f985",
    "ffpfsc": "#b693f1",
    "ffpkg": "#e17b7b",
    "folder": "#b8c4d8",
    "pkg-ps3": "#e8a34c",
    "pkg-ps5": "#91c8f6",
    "pkg-ps4": "#8fd694",
}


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


def resolve_ptype(raw_type, path, content_id=""):
    """Final game/dlc/patch decision for one file. Never raises.

    The PKG header Type wins, with evidence-based exceptions that
    only ever demote game -> dlc (never touch patch/dlc):
    - content-ID keywords (unlock/upgrade/bonus/...) and filename
      hints (dlc/unlock/backport/...): backports, unlockers and DLC
      dumps are add-ons even when built as Application containers
      (FULLGAMEUNLOCK00) or scene-renamed;
    - when the header is missing/unknown, a parent folder literally
      named 'DLC' also decides (a base game never lives directly in
      one, verified on the library drive).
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


# TYPE badge: same idea as the PKG-manager pills (green base, gold DLC).
PTYPE_LABEL = {"game": "BASE", "patch": "UPDATE", "dlc": "DLC"}
PTYPE_COLORS = {"game": "#8fd694", "patch": "#91c8f6", "dlc": "#e8a34c"}


def ptype_of(it):
    p = (it.get("ptype") or "").lower()
    return p if p in PTYPE_LABEL else "?"


def fmt_tag(it):
    """Color tag for an item: pkg splits into ps3/ps4/ps5 via platform."""
    f = (it.get("fmt") or "?").lower()
    if f == "pkg":
        pl = (it.get("platform") or "").lower()
        if "ps3" in pl:
            return "pkg-ps3"
        if "ps4" in pl or "cnt" in pl:
            return "pkg-ps4"
        if "ps5" in pl:
            return "pkg-ps5"
        return "pkg-" + console_of(it)
    return f if f in FMT_COLORS else "?"


def fmt_color(it):
    return FMT_COLORS.get(fmt_tag(it), "#6b7280")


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


# Cache: single JSON file next to the game-library repo.
# Key = abspath + size + mtime. Everything scan needs lives here:
# parsed title/id/region/version + cover path on disk. Cover PNGs are
# written once to the cache dir, so a re-scan never re-reads the image.
_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          ".gamelibrary_cache")
_CACHE_FILE = os.path.join(_CACHE_DIR, "cache.json")
_CACHE_LOCK = _th.Lock()


def _cache_load():
    try:
        with open(_CACHE_FILE, "r", encoding="utf-8") as fh:
            return _json.load(fh)
    except Exception:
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
    try:
        st = os.stat(path) if not os.path.isdir(path) else None
        if st is not None:
            return f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"
        # app folder: key on param.json mtime + total file count
        pj = os.path.join(path, "sce_sys", "param.json")
        pst = os.stat(pj)
        n = sum(len(fns) for _, _, fns in os.walk(path))
        return f"{os.path.abspath(path)}|dir:{n}|{int(pst.st_mtime)}"
    except OSError:
        return f"{os.path.abspath(path)}|unknown"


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
                "ptype": resolve_ptype("", path),
                "cover": b""}
    except Exception:
        return None


def summarize(path, cache=None, save_cover=True):
    """Parse one game path -> dict for the list. Never raises.

    cache: dict from _cache_load() (shared, lock-protected on write).
    On a cache hit this returns in milliseconds without touching the image.
    """
    key = _cache_key(path)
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
                                   d.get("content_id", ""))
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
                                  rd.get("Content ID", "")),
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
               "game list"}


def _collect_targets(root, depth, want):
    """Find games under root, searching *depth* folder levels.

    depth=1: top level only. depth=2: + one level of subfolders, etc.
    System folders (Windows, Program Files, ...) are never descended into.
    """
    targets, seen = [], set()

    def _add(nm, full):
        ap = os.path.abspath(full).lower()
        if ap not in seen:
            seen.add(ap)
            targets.append((nm, full))

    stack = [(root, max(1, depth))]
    while stack:
        cur, d = stack.pop()
        try:
            names = os.listdir(cur)
        except OSError:
            continue
        for nm in names:
            full = os.path.join(cur, nm)
            try:
                if os.path.isfile(full):
                    if not nm.lower().endswith(SUPPORTED_EXTS):
                        continue
                    if (want and os.path.splitext(nm)[1].lower()
                            .lstrip(".") not in want):
                        continue
                    _add(nm, full)
                elif os.path.isdir(full):
                    if nm.lower() in _SKIP_DIRS:
                        continue
                    if is_game_dir(full):
                        if want and "folder" not in want:
                            continue
                        _add(nm, full)
                        # nested games: a DLC/update folder living inside
                        # its base folder (one level, no deeper)
                        try:
                            for _cn in os.listdir(full):
                                _cf = os.path.join(full, _cn)
                                if (os.path.isdir(_cf)
                                        and _cn.lower() not in _SKIP_DIRS
                                        and is_game_dir(_cf)):
                                    _add(_cn, _cf)
                        except OSError:
                            pass
                    elif d > 1:
                        stack.append((full, d - 1))
            except OSError:
                continue
    return targets


def scan_folder(root, workers=8, progress=None, cache=None, save=True,
                sort="size", fmts=None, farsi_only=False, depth=3,
                fresh=False):
    """Scan for games: supported files + app-folder dirs. Parallel + cached.

    root: one folder path, or a list of them (e.g. all drives).
    workers: parallel parses (I/O-bound, threads are fine).
    progress(done, total, name): called from worker threads after each item.
    cache: shared dict (loads its own if None). save: persist cache at end.
    sort: key into SORTS (size / title / added).
    fmts: iterable of format tags to keep (pkg/exfat/ffpfsc/ffpkg/folder),
          or None for all.
    farsi_only: keep only items whose file/folder name contains 'Farsi'.
    depth: folder levels to search (1 = top level, 2 = + subfolders, ...).
    fresh: ignore the disk cache and re-parse everything (dead entries
      for deleted games are pruned from the cache file).
    Returns (items, errors).
    """
    items, errors = [], []
    want = set(f.lower() for f in fmts) if fmts else None
    roots = [root] if isinstance(root, str) else list(root)
    targets = []
    for _rt in roots:
        if not _rt or not os.path.isdir(_rt):
            errors.append(f"{_rt}: folder not found")
            continue
        targets.extend(_collect_targets(_rt, max(1, depth), want))
    total = len(targets)
    if cache is None:
        cache = {} if fresh else _cache_load()
    done = [0]
    lock = _th.Lock()

    def one(pair):
        nm, full = pair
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
        for nm, s in ex.map(one, targets):
            if "error" in s and "title" not in s:
                errors.append(f"{nm}: {s['error']}")
            elif farsi_only and not s.get("fa"):
                continue
            else:
                items.append(s)
    key_fn = SORTS.get(sort, SORTS["size"])[1]
    items.sort(key=key_fn)
    if save:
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
    return os.path.join(
        _app_dir(),
        f"{prefix}_{_dt.datetime.now():%Y%m%d_%H%M%S}.log")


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
    title = _re.sub(r"\.(pkg|exfat|ffpfsc|ffpkg)$", "", title, flags=_re.I)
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

IMAGE_FMTS = ("exfat", "ffpfsc", "ffpkg", "folder")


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
    """Find provable official _0 renames under *dirs*.

    Returns (pairs, notes): pairs = [(old, new)] safe to rename,
    notes = human-readable lines for everything left alone.
    A split set is broken when stem _1.. exist but _0 is missing and a
    pretty-named .pkg in the same folder carries the same content ID
    (read from its own PKG header, retail signature verified) with a
    matching role: base stem <-> game header, -A..-V.. stem <-> patch
    header. Anything unprovable is reported, never touched.
    """
    import re as _re
    pairs, notes = [], []
    _seen_dirs = set()
    for _d in dirs or []:
        try:
            _ad = os.path.abspath(_d)
        except Exception:
            continue
        if not _ad or _ad in _seen_dirs:
            continue
        _seen_dirs.add(_ad)
        if not os.path.isdir(_ad):
            continue
        try:
            _files = [f for f in os.listdir(_ad)
                      if f.lower().endswith(".pkg")]
        except OSError:
            continue
        _stems, _singles = {}, []
        for _fn in _files:
            _m = _re.match(r"^(.*)_(\d+)\.pkg$", _fn, _re.I)
            if _m:
                try:
                    _stems.setdefault(_m.group(1), []).append(
                        int(_m.group(2)))
                except Exception:
                    pass
            elif not _re.search(r"-A\d+-V\d+", _fn, _re.I):
                # full-descriptor singles (updates, -DP deltas) already
                # carry original names — only pretty names are suspects
                _singles.append(_fn)
        _missing = {s: sorted(ns) for s, ns in _stems.items()
                    if 0 not in ns}
        if not _missing or not _singles:
            continue
        for _fn in sorted(_singles):
            _p = os.path.join(_ad, _fn)
            try:
                _r = parse_pkg(_p)
                _rows = dict(_r.get("rows", [])) \
                    if isinstance(_r, dict) else {}
                _cid = ((_rows.get("Content ID", "") or "").strip())
                _tid = ((_rows.get("Title ID", "") or "").strip())
                _role = norm_ptype(_rows.get("Type", ""))
                _sig = pkg_signature(_p)
            except Exception:
                notes.append("%s: unreadable, left alone" % _fn)
                continue
            if _sig != "official" or not _cid or not _tid:
                continue
            _cands = []
            for _stem in _missing:
                if _tid not in _stem or not _stem.startswith(_cid):
                    continue
                _want_patch = bool(_re.search(r"-A\d+-V\d+$", _stem,
                                              _re.I))
                if (_role == "patch") != _want_patch:
                    continue
                _cands.append(_stem)
            if len(_cands) != 1:
                if not _cands and _role == "game":
                    # lone full-chunk base _0 (its set was never
                    # downloaded): retail always names the first/only
                    # chunk <content-id>_0.pkg, proven by header + size
                    try:
                        _sz = os.path.getsize(_p)
                    except OSError:
                        _sz = -1
                    if _sz == 4294967296:
                        _new = os.path.join(_ad, _cid + "_0.pkg")
                        if not os.path.lexists(_new):
                            pairs.append((_p, _new))
                            continue
                notes.append(
                    "%s: %s, left alone"
                    % (_fn, "no matching set" if not _cands
                       else "ambiguous (%d sets)" % len(_cands)))
                continue
            _new = os.path.join(_ad, _cands[0] + "_0.pkg")
            if os.path.lexists(_new):
                notes.append("%s: target exists, left alone" % _fn)
                continue
            pairs.append((_p, _new))
            del _missing[_cands[0]]
    return pairs, notes


def _organize_fmt_dir(fmt):
    """Image-level subfolder for non-pkg formats ('' for pkg/unknown)."""
    _f = (fmt or "").lower()
    if _f in IMAGE_FMTS:
        return _f.upper()
    return ""


def organize_by_game(items, dest_root, folder_name="Game Library",
                     progress=None):
    """Move scanned games into dest_root/<folder_name>/ folders.

    Layout (mirrors the I: drive standard), console first:
      PS4|PS5/FPKG/ flat (base+update together), DLC -> FPKG/DLC/<Game>/
      PS4|PS5/Images/ flat, DLC -> Images/DLC/<Game>/
      PS4|PS5/Official PKG/<Game>/ (base+update together), DLC -> <Game>/DLC/
    Groups base + DLC + updates by title ID (fallback: title).
    Handles Windows long paths (\\\\?\\) and nested sources (a DLC
    folder inside its base folder rides along with the parent).
    Never raises on a single item: collisions / missing files are
    collected into skipped. Updates item['path'] in place.
    Returns (moved, skipped) as [(old, new)] / [(old, reason)].
    """
    import shutil
    moved, skipped = [], []
    if not items:
        return moved, skipped
    base_root = os.path.join(dest_root, folder_name)
    try:
        os.makedirs(_long_path(base_root), exist_ok=True)
    except Exception as e:
        return moved, [((it.get("path") or ""), str(e)) for it in items]
    groups = {}
    for it in items:
        groups.setdefault(_organize_group_key(it), []).append(it)
    # unique subfolder names (two different games could sanitize equal)
    total = len(items)
    done = [0]
    # deepest paths first: a DLC folder nested inside its base folder
    # must be processed before the parent moves away beneath it
    flat = sorted(items,
                  key=lambda it: len(os.path.abspath(
                      it.get("path") or "").split(os.sep)),
                  reverse=True)
    # game folder name per group (dedup happens per kind at move time)
    group_dir = {}
    for key in sorted(groups, key=lambda k: _organize_folder_name(
            groups[k]).lower()):
        group_dir[key] = _organize_folder_name(groups[key])
    used_kind = {}
    # old dir -> new dir for already-moved parents (nested ride-along)
    moved_dirs = {}
    for it in flat:
        old = it.get("path") or ""
        done[0] += 1
        if progress:
            try:
                progress(done[0], total,
                         os.path.basename(old.rstrip("/\\")))
            except Exception:
                pass
        # nested inside an already-moved parent? just re-point the path
        _relocated = False
        try:
            _old_abs = os.path.abspath(old)
            for _po, _pn in moved_dirs.items():
                if _old_abs.startswith(_po + os.sep):
                    it["path"] = _pn + _old_abs[len(_po):]
                    moved.append((old, it["path"]))
                    _relocated = True
                    break
        except Exception:
            pass
        if _relocated:
            continue
        if not old or not os.path.lexists(_long_path(old)):
            skipped.append((old, "file not found"))
            continue
        key = _organize_group_key(it)
        _parts = [base_root]
        _img = _organize_fmt_dir(it.get("fmt"))
        _is_dlc = (it.get("ptype") or "") == "dlc"
        _cons = console_of(it).upper()  # PS3 / PS4 / PS5
        # game folder name, unique per (kind, group)
        _want = group_dir.get(key, "Unknown Game")
        def _unique_gname(_kind_tuple):
            _gk = (_kind_tuple, key)
            if _gk in used_kind:
                return used_kind[_gk]
            _gname, _i = _want, 2
            _taken = {_nm.lower() for (_kk, _kkey), _nm
                      in used_kind.items() if _kk == _kind_tuple}
            while _gname.lower() in _taken:
                _gname = f"{_want} ({_i})"
                _i += 1
            used_kind[_gk] = _gname
            return _gname
        if _img:
            # PSx/Images/: base files flat, DLC -> Images/DLC/<Game>/
            if _is_dlc:
                _gname = _unique_gname((_cons, IMAGE_KIND))
                target_dir = os.path.join(base_root, _cons,
                                          IMAGE_KIND, "DLC", _gname)
            else:
                target_dir = os.path.join(base_root, _cons,
                                          IMAGE_KIND)
        else:
            _sig = it.get("sig") or (pkg_signature(old)
                                     if os.path.isfile(_long_path(old)) else "")
            if _sig:
                it["sig"] = _sig
            if _sig == "official":
                # PSx/Official PKG/<Game>/ (base+update together),
                # DLC -> <Game>/DLC/
                _kind = (SIG_LABEL.get("official"),)
                _gname = _unique_gname((_cons,) + _kind)
                if _is_dlc:
                    target_dir = os.path.join(base_root, _cons,
                                              _kind[0], _gname, "DLC")
                else:
                    target_dir = os.path.join(base_root, _cons,
                                              _kind[0], _gname)
            else:
                # PSx/FPKG/: base+update flat, DLC -> FPKG/DLC/<Game>/
                if _sig and _sig != "fpkg":
                    it["sig"] = "fpkg"
                _kind = (SIG_LABEL.get("fpkg"),)
                _gname = _unique_gname((_cons,) + _kind)
                if _is_dlc:
                    target_dir = os.path.join(base_root, _cons,
                                              _kind[0], "DLC", _gname)
                else:
                    target_dir = os.path.join(base_root, _cons,
                                              _kind[0])
        try:
            os.makedirs(_long_path(target_dir), exist_ok=True)
        except Exception as e:
            skipped.append((old, str(e)))
            continue
        # already inside its own target dir -> skip
        try:
            if os.path.normcase(os.path.abspath(
                    os.path.dirname(old.rstrip("/\\")))) == os.path.normcase(
                    os.path.abspath(target_dir)):
                skipped.append((old, "already organized"))
                continue
        except Exception:
            pass
        new = os.path.join(target_dir, os.path.basename(old.rstrip("/\\")))
        if os.path.normcase(os.path.abspath(old)) == os.path.normcase(
                os.path.abspath(new)):
            skipped.append((old, "already organized"))
            continue
        if os.path.lexists(_long_path(new)):
            skipped.append((old, "target exists: "
                            + os.path.basename(new)))
            continue
        try:
            shutil.move(_long_path(old), _long_path(new))
        except Exception as e:
            skipped.append((old, str(e)))
            continue
        moved.append((old, new))
        it["path"] = new
        if os.path.isdir(_long_path(new)):
            try:
                moved_dirs[os.path.abspath(old)] = os.path.abspath(new)
            except Exception:
                pass
    return moved, skipped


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


def export_pdf(items, dest, shop_name=None, theme="light"):
    """Customer PDF (English): cover + title/ID/version/format/size."""
    shop_name = SHOP_NAME  # fixed shop branding, not user-changeable
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Image as RLImage, Paragraph, Spacer)
    from reportlab.lib.utils import ImageReader  # noqa: F401 (validates PNGs)
    from datetime import date
    from PIL import Image as PILImage

    dark = (theme or "light").lower() == "dark"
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
            p = os.path.join(tmp, f"cv{len(tmp_files)}.png")
            im.save(p, "PNG")
            tmp_files.append(p)
            return p
        except Exception:
            return None

    doc = SimpleDocTemplate(dest, pagesize=A4,
                            leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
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
                _lim = PILImage.open(_lp).convert("RGB")
                _lim.thumbnail((140, 140))
                _logo_file = os.path.join(tmp, "shoplogo.png")
                _lim.save(_logo_file, "PNG")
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
    story = [_head, Spacer(1, 8)]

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
    _n = len(items)
    _tot = sum((it.get("size", 0) or 0) for it in items)
    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "Total: %d game%s · %s" % (_n, "" if _n == 1 else "s", fmt_size(_tot)),
        total_style))
    foot = styles["Normal"]
    foot.fontSize = 8
    foot.leading = 10
    foot.textColor = sub_fg
    foot.alignment = 1
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        'Made with Game Library · <a '
        'href="https://github.com/Loopayeh/game-library" color="#91c8f6">'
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
             "sort": "size", "fmts": list(FMTS), "pdf_theme": "dark"}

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
        _up.check_in_background(UPDATE_REPO, _done)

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
    for _w in (searchbox, themebox, sortbox, tree):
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
            export_pdf(items, dest, theme=theme)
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
        offskip = [0]

        def _build_plan(inc):
            del plan[:]
            offskip[0] = 0
            for _it in cands:
                _old = _it.get("path") or ""
                if is_official_pkg(_it):
                    offskip[0] += 1
                    continue
                _base = build_clean_name_from_item(_it, parts=inc)
                if not _old or not _base or not os.path.exists(_old):
                    continue
                _isd = os.path.isdir(_old)
                _ext = "" if _isd else os.path.splitext(
                    os.path.basename(_old))[1]
                _new = os.path.join(os.path.dirname(_old), _base + _ext)
                if os.path.normcase(_old) == os.path.normcase(_new):
                    continue
                if os.path.exists(_new):
                    continue
                plan.append((_it, _old, _new))

        _build_plan({k: True for k, _ in NAME_PARTS})
        if not plan:
            if offskip[0]:
                statusvar.set(
                    "Nothing to rename (%d official skipped - "
                    "never renamed)" % offskip[0])
            else:
                statusvar.set("Nothing to rename (names already clean)")
            return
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
        msgvar = tk.StringVar(value="Double-click a row to exclude it."
                              + (" %d official skipped (never renamed)."
                                 % offskip[0] if offskip[0] else ""))
        tk.Label(dlg, textvariable=msgvar, bg=BG, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(side="bottom", fill="x",
                                                   padx=14)
        partframe = tk.Frame(dlg, bg=BG)
        partframe.pack(side="top", fill="x", padx=12, pady=(12, 0))
        tk.Label(partframe, text="Include:", bg=BG, fg=MUTED,
                 font=FONT_SMALL).pack(side="left")
        _pvars = {}
        for _k, _lbl in NAME_PARTS:
            _v = tk.BooleanVar(value=True)
            _pvars[_k] = _v
            tk.Checkbutton(partframe, text=_lbl, variable=_v, bg=BG,
                           fg=TEXT, selectcolor=CARD2, activebackground=BG,
                           activeforeground=TEXT, font=FONT_SMALL,
                           command=lambda: _on_parts()).pack(side="left",
                                                             padx=(8, 0))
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

        def _on_parts():
            _build_plan({k: _pvars[k].get() for k, _ in NAME_PARTS})
            on.clear()
            on.update(range(len(plan)))
            try:
                dlg.title(f"Batch rename ({len(plan)} items)")
            except Exception:
                pass
            if not plan:
                msgvar.set("Nothing to rename with these parts")
            _fill()

        def _fill():
            for _iid in list(tv.get_children()):
                tv.delete(_iid)
            for _i, (_it, _o, _n) in enumerate(plan):
                tv.insert("", "end", iid=str(_i),
                          values=("\u2713" if _i in on else "",
                                  os.path.basename(_o),
                                  os.path.basename(_n)))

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
        from tkinter import messagebox as _mb
        _preview = []
        for _rt, _its in by_root.items():
            _groups = {}
            for _it in _its:
                _groups.setdefault(_organize_group_key(_it), []).append(_it)
            _preview.append("%s -> Game Library/ (%d games, %d folders)"
                            % (_rt, len(_its), len(_groups)))
        if not _mb.askyesno(
                "Organize to folders",
                "Move these into 'Game Library/<Game>/' subfolders?\n\n"
                + "\n".join(_preview[:10])
                + ("\n..." if len(_preview) > 10 else "")
                + "\n\nOnly the %d selected item(s) will be moved. "
                  "Layout per console: PS4|PS5/FPKG/ flat "
                  "(DLC in FPKG/DLC/<Game>/), PS4|PS5/Images/ flat "
                  "(DLC in Images/DLC/<Game>/), PS4|PS5/Official PKG/<Game>/ "
                  "(base+update together, DLC inside)." % len(cands)):
            return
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
                    _m, _s = organize_by_game(_its, _rt, progress=_prog)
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


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if len(sys.argv) >= 3 and sys.argv[1] == "--scan":
        folder = sys.argv[2]
        sort = "size"
        fmts = None
        depth = 6
        fresh = False
        consoles = None
        search_q = ""
        hide_dlc = False
        hide_updates = False
        theme = "light"
        farsi_only = False
        lib = None
        save_lib_path = None
        out = None
        organize = False
        for a in sys.argv[3:]:
            if a.startswith("--sort="):
                sort = a.split("=", 1)[1]
            elif a.startswith("--fmt="):
                fmts = [f.strip() for f in a.split("=", 1)[1].split(",") if f.strip()]
            elif a.startswith("--theme="):
                theme = a.split("=", 1)[1]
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
                _m, _s = organize_by_game(_its, _rt)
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
                export_pdf(items, out, theme=theme)
                print("PDF:", out, os.path.getsize(out), "bytes", f"[{theme}]")
    else:
        run_gui()
