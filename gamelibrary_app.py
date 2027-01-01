#!/usr/bin/env python3
"""Game Library — application entry point (web UI in a native window).

UI: HTML/CSS/JS (web/) rendered in an Edge WebView2 window via pywebview.
Core: gamelibrary.py (scanning, parsing, PDF/TXT export, snapshots, rename /
organize tools). All heavy work stays in Python; the frontend talks to it
through the pywebview JS bridge.

Run:  python gamelibrary_app.py          (new UI)
      python gamelibrary_app.py --classic  (old Tk UI)
      python gamelibrary.py --scan ...     (CLI, unchanged)
"""
import base64
import io
import os
import subprocess
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gamelibrary as core  # noqa: E402
import webbundle  # noqa: E402

APP_TITLE = "Game Library  •  PS3 / PS4 / PS5  •  by Loopayeh"


def _res_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return HERE


def _settings_path():
    return os.path.join(core._user_data_dir(), "settings.json")


def _last_lib_path():
    """Auto-saved snapshot of the last scanned library (restored on launch)."""
    return os.path.join(core._user_data_dir(), "last-library.gamelibrary")


def _save_last_library(items):
    try:
        if not items:
            return False
        os.makedirs(core._user_data_dir(), exist_ok=True)
        core.save_library(list(items), _last_lib_path())
        return True
    except Exception:
        return False


def _titles(n):
    return f"{n} title" if n == 1 else f"{n} titles"


def _win_clipboard(text):
    """Put text on the Windows clipboard (CF_UNICODETEXT). Works inside WebView2 without permissions."""
    try:
        import ctypes
        from ctypes import wintypes as wt
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
        data = (str(text) + "\x00").encode("utf-16-le")
        opened = False
        for _ in range(10):
            if u32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.04)
        if not opened:
            return False
        try:
            u32.EmptyClipboard()
            h = k32.GlobalAlloc(0x0002, len(data))
            if not h:
                return False
            p = k32.GlobalLock(h)
            if not p:
                return False
            ctypes.memmove(p, data, len(data))
            k32.GlobalUnlock(h)
            return bool(u32.SetClipboardData(13, h))
        finally:
            u32.CloseClipboard()
    except Exception:
        return False


class Api:
    """Methods exposed to JS as window.pywebview.api.<name>(...)."""

    def __init__(self):
        self._window = None   # underscore: never exposed/traversed by pywebview's JS bridge
        self.lock = threading.RLock()
        self.items = []
        self.by_path = {}
        self.covers = {}
        self.undo_stack = []
        self.last_batch_log = ""
        self.last_organize_log = ""
        self.scan = {"running": False, "token": 0, "done": 0, "total": 0,
                     "phase": "idle", "current": "", "started": 0.0}
        self.scan_token = 0
        self._cancel_ev = None
        self.last_roots = []
        self.settings = self._load_settings()

    # ---------------- settings / boot ----------------
    def _load_settings(self):
        try:
            import json
            with open(_settings_path(), "r", encoding="utf-8") as fh:
                d = json.load(fh)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def get_boot(self):
        restored, restored_mtime = False, 0
        if not self.items:
            lp = _last_lib_path()
            if os.path.isfile(lp):
                try:
                    its = core.load_library(lp)
                    if its:
                        self.items = its
                        self.by_path = {it.get("path"): it for it in its}
                        restored = True
                        restored_mtime = os.path.getmtime(lp)
                except Exception:
                    restored = False
        roots = list(self.last_roots or self.settings.get("last_roots") or [])
        with self.lock:
            return {"version": core.APP_VERSION, "settings": self.settings,
                    "title": APP_TITLE, "has_items": bool(self.items),
                    "restored": restored, "restored_mtime": restored_mtime,
                    "last_roots": roots,
                    "logs_dir": os.path.join(core._user_data_dir(), "logs")}

    def save_settings(self, data):
        try:
            if isinstance(data, dict):
                self.settings.update(data)
                import json
                os.makedirs(core._user_data_dir(), exist_ok=True)
                with open(_settings_path(), "w", encoding="utf-8") as fh:
                    json.dump(self.settings, fh)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------------- dialogs / shell ----------------
    def _dialog(self, kind, **kw):
        try:
            res = self._window.create_file_dialog(kind, **kw)
            if isinstance(res, (list, tuple)):
                return res[0] if res else None
            return res
        except Exception:
            return None

    def pick_folder(self):
        import webview
        p = self._dialog(webview.FOLDER_DIALOG, directory=self.settings.get("last_dir") or "")
        if p:
            self.save_settings({"last_dir": p})
        return p

    def get_drives(self):
        import shutil
        out = []
        for d in core.list_drives(include_system=True):
            try:
                du = shutil.disk_usage(d)
                total, free = du.total, du.free
            except Exception:
                total, free = 0, 0
            out.append({"path": d, "letter": d.rstrip("/\\").rstrip(":"),
                        "total": total, "free": free,
                        "total_str": core.fmt_size(total) if total else "",
                        "free_str": core.fmt_size(free) if free else ""})
        return out

    def open_folder(self, path):
        try:
            p = os.path.normpath(path or "")
            if not p or not os.path.lexists(core._long_path(p)):
                return {"ok": False, "error": "Path not found"}
            if os.path.isdir(p):
                os.startfile(p)
            else:
                subprocess.Popen('explorer /select,"%s"' % p)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_url(self, url):
        try:
            webbrowser.open(url)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------------- scan ----------------
    def start_scan(self, roots, fresh=False):
        if isinstance(roots, str):
            roots = [roots]
        roots = [os.path.normpath(r) for r in (roots or []) if r and os.path.isdir(r)]
        with self.lock:
            if self.scan.get("running"):
                return {"ok": False, "error": "A scan is already running."}
            if not roots:
                return {"ok": False, "error": "No valid folder selected."}
            self.scan_token += 1
            tok = self.scan_token
            ev = threading.Event()
            self._cancel_ev = ev
            self.scan = {"running": True, "token": tok, "done": 0, "total": 0,
                         "phase": "find", "current": "", "started": time.time(),
                         "cancelled": False}
            self.last_roots = list(roots)

        def prog(done, total, name):
            if tok != self.scan_token:
                return
            with self.lock:
                s = self.scan
                if total == 0:
                    s["phase"] = "find"
                    s["done"] = done
                    s["current"] = name
                else:
                    s["phase"] = "parse"
                    s["total"] = total
                    s["done"] = done
                    s["current"] = name

        def work():
            t0 = time.time()
            try:
                items, errors = core.scan_folder(roots, depth=6, fresh=fresh,
                                                 cancel=ev, progress=prog)
            except Exception as ex:
                items, errors = [], [f"scan error: {ex}"]
            cancelled = ev.is_set()
            accepted = False
            with self.lock:
                if tok != self.scan_token:
                    return
                accepted = True
                self.items = items
                self.by_path = {it.get("path"): it for it in items}
                self.covers.clear()
                self.undo_stack = []
                tot = sum((it.get("size", 0) or 0) for it in items)
                self.scan = {
                    "running": False, "token": tok, "phase": "done",
                    "done": len(items), "total": len(items), "current": "",
                    "started": t0, "elapsed": time.time() - t0,
                    "cancelled": cancelled, "ok": True,
                    "count": len(items), "errors": len(errors),
                    "error_samples": errors[:5],
                    "total_size": tot, "total_size_str": core.fmt_size(tot),
                    "split_groups": sum(1 for it in items if (it.get("part_count") or 0) > 1),
                    "roots": roots,
                }
            # Auto-save the scanned library so the archive is there on next launch
            if accepted and items and not cancelled:
                try:
                    _save_last_library(list(items))
                except Exception:
                    pass

        # remember the sources for Rescan / Sync
        try:
            self.save_settings({"last_roots": roots})
        except Exception:
            pass
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "token": tok}

    def scan_status(self):
        with self.lock:
            return dict(self.scan)

    def cancel_scan(self):
        with self.lock:
            ev = self._cancel_ev
            if ev is not None and self.scan.get("running"):
                ev.set()
                self.scan["cancelled"] = True
                return {"ok": True}
        return {"ok": False}

    def _slim(self, it):
        cv = it.get("cover") or b""
        return {
            "path": it.get("path") or "",
            "title": it.get("title") or "-",
            "title_id": it.get("title_id") or "-",
            "region": it.get("region") or "-",
            "version": it.get("version") or "-",
            "size": int(it.get("size") or 0),
            "size_str": it.get("size_str") or core.fmt_size(it.get("size") or 0),
            "platform": it.get("platform") or "-",
            "ctime": it.get("ctime") or 0,
            "mtime": it.get("mtime") or 0,
            "added": it.get("added") or "-",
            "fmt": it.get("fmt") or "?",
            "fa": bool(it.get("fa")),
            "ptype": core.ptype_of(it),
            "content_id": it.get("content_id") or "",
            "sig": it.get("sig") or "",
            "parts_count": len(it.get("parts") or []) or 1,
            "console": core.console_of(it),
            "drive": core.drive_of(it),
            "has_cover": bool(cv),
            "cover_sig": core._hl.md5(cv[:4096]).hexdigest()[:10] if cv else "",
            "filename": os.path.basename((it.get("path") or "").rstrip("/\\")),
        }

    def get_items(self):
        with self.lock:
            return [self._slim(it) for it in self.items]

    def get_cover(self, path, size=320):
        size = max(96, min(512, int(size or 320)))
        key = (path, size)
        with self.lock:
            it = self.by_path.get(path)
            if not it:
                return None
            if key in self.covers:
                return self.covers[key]
            cvb = it.get("cover") or b""
            if not cvb:
                self.covers[key] = None
                return None
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(cvb)).convert("RGB")
            w, h = im.size
            k = min(w, h)
            left, top = (w - k) // 2, (h - k) // 2
            im = im.crop((left, top, left + k, top + k)).resize((size, size), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88, optimize=True)
            url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            url = None
        with self.lock:
            if len(self.covers) > 800:
                self.covers.clear()
            self.covers[key] = url
        return url

    # ---------------- snapshots ----------------
    def save_library(self):
        import webview
        with self.lock:
            if not self.items:
                return {"ok": False, "error": "Nothing to save — scan or open a library first."}
            items = list(self.items)
        dest = self._dialog(webview.SAVE_DIALOG, save_filename="my-games.gamelibrary",
                            file_types=("Game library snapshot (*.gamelibrary)", "All files (*.*)"))
        if not dest:
            return {"ok": False, "cancelled": True}
        if not str(dest).lower().endswith(core.LIB_EXT):
            dest = str(dest) + core.LIB_EXT
        try:
            core.save_library(items, dest)
            sz = core.fmt_size(os.path.getsize(dest))
            return {"ok": True, "path": dest, "msg": f"Library saved — {_titles(len(items))} ({sz})"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_library(self):
        import webview
        src = self._dialog(webview.OPEN_DIALOG, allow_multiple=False,
                           file_types=("Game library snapshot (*.gamelibrary)", "All files (*.*)"))
        if not src:
            return {"ok": False, "cancelled": True}
        try:
            items = core.load_library(src)
        except Exception as e:
            return {"ok": False, "error": f"Open failed: {e}"}
        with self.lock:
            self.items = items
            self.by_path = {it.get("path"): it for it in items}
            self.covers.clear()
            self.undo_stack = []
        tot = sum((it.get("size", 0) or 0) for it in items)
        return {"ok": True, "count": len(items), "total_size_str": core.fmt_size(tot),
                "name": os.path.basename(src),
                "msg": f"Opened {os.path.basename(src)} — {_titles(len(items))} · {core.fmt_size(tot)}"}

    # ---------------- export ----------------
    def _items_for(self, paths):
        out = []
        with self.lock:
            for p in paths or []:
                it = self.by_path.get(p)
                if it is not None:
                    out.append(it)
        return out

    def export_pdf(self, paths, theme="dark", layout="list"):
        import webview
        items = self._items_for(paths)
        if not items:
            return {"ok": False, "error": "Nothing to export — pick or select games first."}
        dest = self._dialog(webview.SAVE_DIALOG, save_filename="game-library.pdf",
                            file_types=("PDF document (*.pdf)", "All files (*.*)"))
        if not dest:
            return {"ok": False, "cancelled": True}
        if not str(dest).lower().endswith(".pdf"):
            dest = str(dest) + ".pdf"
        try:
            core.export_pdf(items, dest, theme=theme, layout=layout)
            st = sum((it.get("size", 0) or 0) for it in items)
            return {"ok": True, "path": dest,
                    "msg": f"PDF saved — {_titles(len(items))} · {core.fmt_size(st)} → {os.path.basename(dest)}"}
        except Exception as e:
            return {"ok": False, "error": f"PDF failed: {e}"}

    def export_txt(self, paths):
        import webview
        items = self._items_for(paths)
        if not items:
            return {"ok": False, "error": "Nothing to export — pick or select games first."}
        dest = self._dialog(webview.SAVE_DIALOG, save_filename="game-library.txt",
                            file_types=("Text file (*.txt)", "All files (*.*)"))
        if not dest:
            return {"ok": False, "cancelled": True}
        if not str(dest).lower().endswith(".txt"):
            dest = str(dest) + ".txt"
        try:
            core.export_txt(items, dest)
            return {"ok": True, "path": dest,
                    "msg": f"TXT saved — {_titles(len(items))} → {os.path.basename(dest)}"}
        except Exception as e:
            return {"ok": False, "error": f"TXT failed: {e}"}

    def copy_text(self, paths):
        items = self._items_for(paths)
        if not items:
            return {"ok": False, "error": "Nothing to copy — pick or select games first."}
        try:
            return {"ok": True, "text": core.format_txt(items), "count": len(items)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def copy_to_clipboard(self, text=""):
        return {"ok": _win_clipboard(text)}

    # ---------------- path moves / undo ----------------
    def _apply_move(self, old, new):
        no, nn = os.path.normcase(old), os.path.normcase(new)
        for it in self.items:
            if os.path.normcase(it.get("path") or "") == no:
                it["path"] = new
            parts = it.get("parts")
            if parts:
                it["parts"] = [new if os.path.normcase(p or "") == no else p for p in parts]
        self.by_path = {it.get("path"): it for it in self.items}

    def _apply_moves(self, moves):
        for o, n in moves:
            self._apply_move(o, n)

    def _attach_split_parts(self, moves):
        """After official-name repair, add restored split parts to their set."""
        for old, new in moves or []:
            info = core._split_part_info(os.path.basename(new))
            if not info:
                continue
            stem, idx = info
            ndir = os.path.normcase(os.path.abspath(os.path.dirname(new)))
            for it in self.items:
                parts = it.get("parts")
                if not parts:
                    continue
                p0 = parts[0]
                if os.path.normcase(os.path.abspath(os.path.dirname(p0))) != ndir:
                    continue
                i0 = core._split_part_info(os.path.basename(p0))
                if not i0 or i0[0].lower() != stem.lower():
                    continue
                nabs = os.path.normcase(os.path.abspath(new))
                if any(os.path.normcase(os.path.abspath(x)) == nabs for x in parts):
                    break
                parts = list(parts) + [new]
                def _pidx(pp):
                    inf = core._split_part_info(os.path.basename(pp))
                    return inf[1] if inf else 0
                parts.sort(key=_pidx)
                it["parts"] = parts
                it["part_count"] = len(parts)
                sz = 0
                for pp in parts:
                    try:
                        sz += os.path.getsize(core._long_path(pp))
                    except OSError:
                        pass
                if sz:
                    it["size"] = sz
                    it["size_str"] = core.fmt_size(sz)
                break
        self.by_path = {it.get("path"): it for it in self.items}

    def undo_rename(self):
        with self.lock:
            if not self.undo_stack:
                return {"ok": False, "error": "Nothing to undo."}
            moves = self.undo_stack[-1]
            for old, new in moves:
                if not os.path.exists(core._long_path(new)):
                    return {"ok": False, "error": "Undo failed: renamed file not found."}
                if os.path.exists(core._long_path(old)):
                    return {"ok": False, "error": "Undo failed: the old name is taken."}
            done = []
            for old, new in reversed(moves):
                try:
                    os.rename(core._long_path(new), core._long_path(old))
                except Exception as ex:
                    return {"ok": False, "error": f"Undo failed: {ex}", "moves": done}
                self._apply_move(new, old)
                done.append([new, old])
            self.undo_stack.pop()
        return {"ok": True, "moves": done,
                "msg": "Undone — back to " + os.path.basename(moves[0][0])}

    # ---------------- rename / batch / fix official ----------------
    def _plan_moves(self, it, new_base):
        old_primary = it.get("path") or ""
        if not old_primary or not os.path.lexists(core._long_path(old_primary)):
            return [], "file not found"
        if core.is_official_pkg(it):
            return [], "official package — device requires the original name"
        base = core.sanitize_filename_part(new_base, limit=200)
        if not base:
            return [], "name is empty"
        dirn = os.path.dirname(old_primary)
        if os.path.isdir(old_primary):
            np = os.path.join(dirn, base)
            if os.path.normcase(os.path.abspath(np)) == os.path.normcase(os.path.abspath(old_primary)):
                return [], "name unchanged"
            if os.path.lexists(core._long_path(np)):
                return [], "target name already exists"
            return [(old_primary, np)], ""
        parts = list(it.get("parts") or [old_primary])
        info0 = core._split_part_info(os.path.basename(old_primary))
        ext = os.path.splitext(old_primary)[1]
        moves = []
        if info0 or len(parts) > 1:
            stem = base[:-4] if base.lower().endswith(".pkg") else base
            for pp in parts:
                inf = core._split_part_info(os.path.basename(pp))
                idx = inf[1] if inf else 0
                moves.append((pp, os.path.join(dirn, f"{stem}_{idx}.pkg")))
        else:
            # always keep the original extension (a version token like "v1.02" has dots!)
            if ext and base.lower().endswith(ext.lower()) and len(base) > len(ext):
                nm = base
            else:
                nm = base + ext
            moves.append((old_primary, os.path.join(dirn, nm)))
        eff = []
        for o, n in moves:
            if os.path.normcase(os.path.abspath(o)) == os.path.normcase(os.path.abspath(n)):
                continue
            if os.path.lexists(core._long_path(n)):
                return [], f"target already exists: {os.path.basename(n)}"
            eff.append((o, n))
        if not eff:
            return [], "name unchanged"
        return eff, ""

    def suggest_name(self, path, pattern=None, parts=None):
        with self.lock:
            it = self.by_path.get(path)
        if not it:
            return {"ok": False, "base": ""}
        try:
            base = core.build_name_from_template(it, pattern, parts)
            return {"ok": True, "base": base,
                    "official": core.is_official_pkg(it),
                    "parts_count": len(it.get("parts") or []) or 1}
        except Exception as e:
            return {"ok": False, "base": "", "error": str(e)}

    def rename_item(self, path, new_base):
        import datetime as _dt
        with self.lock:
            it = self.by_path.get(path)
            if not it:
                return {"ok": False, "error": "Item not found — rescan?"}
            moves, err = self._plan_moves(it, new_base)
            if err:
                return {"ok": False, "error": err}
            # write-ahead log: even a crash mid-rename leaves a revertible record
            lp = ""
            try:
                lp = core.default_batch_log()
                with open(lp, "w", encoding="utf-8") as fh:
                    fh.write("# game-library rename %s\n# STATUS running\n"
                             % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                    for o, n in moves:
                        fh.write(f"{o}\t{n}\n")
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except Exception:
                        pass
            except Exception:
                lp = ""
            done, aborted = [], ""
            for o, n in moves:
                try:
                    if not os.path.lexists(core._long_path(o)):
                        aborted = "source vanished: " + os.path.basename(o)
                        break
                    if os.path.lexists(core._long_path(n)):
                        aborted = "target exists: " + os.path.basename(n)
                        break
                    os.rename(core._long_path(o), core._long_path(n))
                except Exception as ex:
                    aborted = f"Rename failed: {ex}"
                    break
                done.append((o, n))
                if not os.path.lexists(core._long_path(n)):
                    aborted = "verification failed: " + os.path.basename(n)
                    break
            if aborted:
                # roll back the parts renamed so far so a split set never breaks in half
                for ro, rn in reversed(done):
                    try:
                        if os.path.lexists(core._long_path(rn)) and not os.path.lexists(core._long_path(ro)):
                            os.rename(core._long_path(rn), core._long_path(ro))
                    except Exception:
                        pass
                if lp:
                    try:
                        with open(lp + ".tmp", "w", encoding="utf-8") as fh:
                            fh.write("# game-library rename %s\n# STATUS aborted (rolled back)\n# FAILED %s\t%s\n"
                                     % (_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), path, aborted))
                        os.replace(lp + ".tmp", lp)
                    except Exception:
                        pass
                return {"ok": False, "error": aborted}
            self._apply_moves(done)
            self.undo_stack.append(done)
            new_primary = it.get("path")
            if lp:
                try:
                    with open(lp + ".tmp", "w", encoding="utf-8") as fh:
                        fh.write("# game-library rename %s\n# STATUS finished\n"
                                 % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                        for o, n in done:
                            fh.write(f"{o}\t{n}\n")
                    os.replace(lp + ".tmp", lp)
                    self.last_batch_log = lp
                except Exception:
                    lp = ""
        return {"ok": True, "moves": [[o, n] for o, n in done],
                "new_path": new_primary, "log": lp,
                "msg": "Renamed to " + os.path.basename(new_primary or "")}

    def batch_preview(self, paths, pattern=None, parts=None):
        rows = []
        stats = {"ok": 0, "same": 0, "exists": 0, "empty": 0, "official": 0,
                 "missing": 0, "other": 0}
        with self.lock:
            items = [self.by_path.get(p) for p in (paths or [])]
        for it in items:
            if it is None:
                stats["missing"] += 1
                continue
            old = it.get("path") or ""
            row = {"path": old, "old": os.path.basename(old.rstrip("/\\")),
                   "new": "", "ok": False, "note": "", "parts_count": len(it.get("parts") or []) or 1}
            if core.is_official_pkg(it):
                stats["official"] += 1
                row["note"] = "official package skipped"
                rows.append(row)
                continue
            if not old or not os.path.lexists(core._long_path(old)):
                stats["missing"] += 1
                row["note"] = "not found on disk"
                rows.append(row)
                continue
            base = core.build_name_from_template(it, pattern, parts)
            if not base:
                stats["empty"] += 1
                row["note"] = "empty name"
                rows.append(row)
                continue
            moves, err = self._plan_moves(it, base)
            if err == "name unchanged":
                stats["same"] += 1
                row["note"] = "already matches"
                row["new"] = row["old"]
                rows.append(row)
                continue
            if err:
                if err.startswith("target already exists"):
                    stats["exists"] += 1
                else:
                    stats["other"] += 1
                row["note"] = err
                rows.append(row)
                continue
            stats["ok"] += 1
            row["ok"] = True
            row["base"] = base
            np = moves[0][1]
            row["new"] = os.path.basename(np)
            rows.append(row)
        return {"rows": rows, "stats": stats, "total": len(rows)}

    def batch_apply(self, paths, pattern=None, parts=None):
        """Batch rename with a write-ahead log: every planned rename is on
        disk before the first file moves, each item is all-or-nothing
        (failed parts are rolled back), and the log is rewritten cleanly at
        the end so "Revert renames" can undo it later."""
        import datetime as _dt
        with self.lock:
            items = [self.by_path.get(p) for p in (paths or [])]
        planned, skipped = [], []
        for it in items:
            if it is None:
                continue
            old = it.get("path") or ""
            if core.is_official_pkg(it):
                skipped.append(["official package skipped", os.path.basename(old)])
                continue
            base = core.build_name_from_template(it, pattern, parts)
            moves, err = self._plan_moves(it, base) if base else ([], "empty name")
            if err:
                if err != "name unchanged":
                    skipped.append([os.path.basename(old), err])
                continue
            if moves:
                planned.append((it, moves))
        header = ("# game-library batch rename %s"
                  % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        lp = ""
        if planned:
            try:
                lp = core.default_batch_log()
                with open(lp, "w", encoding="utf-8") as fh:
                    fh.write(header + "\n# STATUS running\n")
                    for _it, moves in planned:
                        for o, n in moves:
                            fh.write(f"{o}\t{n}\n")
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except Exception:
                        pass
            except Exception:
                lp = ""
        lines, renamed, all_moves = [header], 0, []
        for it, moves in planned:
            done, item_lines = [], []
            for o, n in moves:
                try:
                    if not os.path.lexists(core._long_path(o)):
                        raise FileNotFoundError("source vanished: " + os.path.basename(o))
                    if os.path.lexists(core._long_path(n)):
                        raise FileExistsError("target exists: " + os.path.basename(n))
                    os.rename(core._long_path(o), core._long_path(n))
                except Exception as ex:
                    lines.append(f"# FAIL {o}\t{n}\t{ex}")
                    skipped.append([os.path.basename(o), str(ex)])
                    for ro, rn in reversed(done):
                        try:
                            if os.path.lexists(core._long_path(rn)) and not os.path.lexists(core._long_path(ro)):
                                os.rename(core._long_path(rn), core._long_path(ro))
                        except Exception:
                            pass
                    done = []
                    break
                done.append((o, n))
                item_lines.append(f"{o}\t{n}")
            if done:
                lines.extend(item_lines)
                self._apply_moves(done)
                self.undo_stack.append(done)
                all_moves.extend([[o, n] for o, n in done])
                renamed += 1
        if lp:
            try:
                with open(lp + ".tmp", "w", encoding="utf-8") as fh:
                    fh.write(header + "\n")
                    fh.write("# STATUS finished  renamed=%d  skipped=%d\n" % (renamed, len(skipped)))
                    if len(lines) > 1:
                        fh.write("\n".join(lines[1:]) + "\n")
                    for nm, rs in skipped:
                        fh.write("# SKIP %s\t%s\n" % (nm, rs))
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except Exception:
                        pass
                os.replace(lp + ".tmp", lp)
                self.last_batch_log = lp
            except Exception:
                pass
        return {"ok": renamed > 0, "renamed": renamed, "skipped": skipped,
                "moves": all_moves, "log": lp,
                "msg": (f"Batch renamed {renamed} item(s)" if renamed else "Nothing renamed")
                       + (f" · {len(skipped)} skipped" if skipped else "")
                       + (f" · log {os.path.basename(lp)}" if lp else "")}

    def official_preview(self, paths):
        dirs, seen = [], set()
        with self.lock:
            items = [self.by_path.get(p) for p in (paths or [])]
        for it in items:
            if not it:
                continue
            p = it.get("path") or ""
            if not p.lower().endswith(".pkg"):
                continue
            dd = os.path.abspath(os.path.dirname(p))
            if dd not in seen:
                seen.add(dd)
                dirs.append(dd)
        pairs, notes = core.official_rename_repairs(dirs)
        return {"pairs": [[a, b] for a, b in pairs], "notes": notes}

    def official_apply(self, pairs):
        """Restore official content-ID names with a write-ahead log, strict
        no-overwrite checks and per-file verification."""
        import datetime as _dt
        header = ("# game-library official fix %s"
                  % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        planned, skipped, seen = [], [], set()
        for pair in pairs or []:
            try:
                old, new = pair[0], pair[1]
            except Exception:
                continue
            if not old or not new:
                continue
            no = os.path.normcase(os.path.abspath(old))
            if no in seen:
                continue
            seen.add(no)
            if not os.path.lexists(core._long_path(old)):
                skipped.append([os.path.basename(old), "missing"])
                continue
            if os.path.lexists(core._long_path(new)):
                skipped.append([os.path.basename(old), "target exists"])
                continue
            planned.append((old, new))
        lp = ""
        if planned:
            try:
                lp = core.default_batch_log()
                with open(lp, "w", encoding="utf-8") as fh:
                    fh.write(header + "\n# STATUS running\n")
                    for o, n in planned:
                        fh.write(f"{o}\t{n}\n")
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except Exception:
                        pass
            except Exception:
                lp = ""
        lines, done_all = [header], []
        for old, new in planned:
            try:
                if not os.path.lexists(core._long_path(old)):
                    raise FileNotFoundError("source vanished")
                if os.path.lexists(core._long_path(new)):
                    raise FileExistsError("target exists")
                os.rename(core._long_path(old), core._long_path(new))
                if not os.path.lexists(core._long_path(new)):
                    raise OSError("verification failed")
            except Exception as ex:
                lines.append(f"# FAIL {old}\t{new}\t{ex}")
                skipped.append([os.path.basename(old), str(ex)])
                continue
            lines.append(f"{old}\t{new}")
            done_all.append((old, new))
        if done_all:
            self._apply_moves(done_all)
            # a repaired stray part (e.g. renamed …_4.pkg) may not have been in
            # the item's parts list yet — attach it so the title shows all parts
            try:
                self._attach_split_parts(done_all)
            except Exception:
                pass
            self.undo_stack.append(done_all)
        if lp:
            try:
                with open(lp + ".tmp", "w", encoding="utf-8") as fh:
                    fh.write(header + "\n")
                    fh.write("# STATUS finished  fixed=%d  skipped=%d\n" % (len(done_all), len(skipped)))
                    if len(lines) > 1:
                        fh.write("\n".join(lines[1:]) + "\n")
                    for nm, rs in skipped:
                        fh.write("# SKIP %s\t%s\n" % (nm, rs))
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except Exception:
                        pass
                os.replace(lp + ".tmp", lp)
                self.last_batch_log = lp
            except Exception:
                pass
        return {"ok": bool(done_all), "fixed": len(done_all), "skipped": skipped,
                "moves": [[o, n] for o, n in done_all], "log": lp,
                "msg": f"Restored {len(done_all)} official name(s)"
                       + (f" · {len(skipped)} skipped" if skipped else "")}

    # ---------------- organize / revert / sync / health ----------------
    def tool_status(self):
        """What the Library tools modal can offer right now."""
        with self.lock:
            uc = len(self.undo_stack)
        org_logs = [l for l in core.list_revert_logs("organize") if l.get("entries")]
        ren_logs = [l for l in core.list_revert_logs("batch_rename") if l.get("entries")]
        return {"can_undo": uc > 0, "undo_count": uc,
                "rename_logs": len(ren_logs), "organize_logs": len(org_logs),
                "latest_rename": ren_logs[0] if ren_logs else None,
                "latest_organize": org_logs[0] if org_logs else None}

    def list_revert_logs(self, kind="organize"):
        """Saved rename/organize logs (newest first) for the Revert browser."""
        rows = core.list_revert_logs("organize" if kind == "organize" else "batch_rename")
        return [r for r in rows if r.get("entries")]

    def _organize_roots(self, paths):
        cands = self._items_for(paths)
        by_root = {}
        for it in cands:
            p = it.get("path") or ""
            if not p:
                continue
            drv, _ = os.path.splitdrive(os.path.abspath(p))
            rt = (drv + os.sep) if drv else os.path.dirname(p)
            by_root.setdefault(rt, []).append(it)
        return by_root

    def _organize_opts(self, mode, opts):
        o = opts if isinstance(opts, dict) else {}
        return core.organize_layout_spec(
            mode, pattern=o.get("pattern"),
            folder_name=o.get("folder_name"))

    def organize_preview(self, paths, mode="per_game", opts=None):
        """Dry run: exact folders, file moves and conflicts — touches nothing."""
        try:
            spec = self._organize_opts(mode, opts)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        by_root = self._organize_roots(paths)
        if not by_root:
            return {"ok": False, "error": "Select or pick the games you want to organize first."}
        roots, items = [], []
        totals = {"total": 0, "ready": 0, "same": 0, "conflict": 0, "missing": 0,
                  "files": 0, "bytes": 0, "groups": 0}
        for rt in sorted(by_root):
            plan = core.organize_plan(
                by_root[rt], rt, folder_name=spec["folder_name"],
                mode=spec["preset"],
                pattern=spec["pattern"] if spec["preset"] == "custom" else None)
            sm = plan["summary"]
            gmap = {}
            for e in plan["items"]:
                gmap.setdefault(e.get("target_dir") or "", []).append(e)
            groups = []
            for tdir in sorted(gmap, key=lambda d: d.lower()):
                es = gmap[tdir]
                try:
                    rel = os.path.relpath(tdir, plan["base_root"]) if tdir else ""
                except Exception:
                    rel = ""
                groups.append({
                    "dir": tdir,
                    "rel": "" if rel == "." else rel.replace("\\", "/"),
                    "count": len(es),
                    "files": sum(len(e.get("moves") or []) for e in es if e.get("status") == "ready"),
                    "ready": sum(1 for e in es if e.get("status") == "ready"),
                    "items": [dict(e, size_str=core.fmt_size(e.get("size") or 0)) for e in es],
                })
            roots.append({"root": rt, "base": plan["base_root"], "mode": plan["mode"],
                          "summary": sm, "groups": groups})
            for e in plan["items"]:
                ee = dict(e)
                ee["size_str"] = core.fmt_size(e.get("size") or 0)
                ee["root"] = rt
                ee["base"] = plan["base_root"]
                try:
                    rel = os.path.relpath(e["target_dir"], plan["base_root"]) if e.get("target_dir") else ""
                except Exception:
                    rel = ""
                ee["target_rel"] = "" if rel == "." else rel.replace("\\", "/")
                ee["moves"] = [[a, b] for a, b in (e.get("moves") or [])]
                items.append(ee)
            for k in totals:
                totals[k] += int(sm.get(k) or 0)
        totals["bytes_str"] = core.fmt_size(totals["bytes"])
        return {"ok": True, "mode": spec["preset"], "pattern": spec["pattern"],
                "folder_name": spec["folder_name"],
                "roots": roots, "items": items, "summary": totals,
                "count": len(items)}

    def organize_apply(self, paths, mode="per_game", opts=None):
        """Re-plan on the server and execute with the safe executor
        (write-ahead log, verified moves, per-item rollback, never overwrites)."""
        try:
            spec = self._organize_opts(mode, opts)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        by_root = self._organize_roots(paths)
        if not by_root:
            return {"ok": False, "error": "Nothing selected to organize."}
        all_moves, all_skipped, all_failed, logs, summaries = [], [], [], [], []
        moved_files = moved_items = 0
        folder_label = spec["folder_name"]
        for rt in sorted(by_root):
            its = by_root[rt]
            plan = core.organize_plan(
                its, rt, folder_name=spec["folder_name"], mode=spec["preset"],
                pattern=spec["pattern"] if spec["preset"] == "custom" else None)
            folder_label = plan.get("folder_name") or folder_label
            summaries.append({"root": rt, "base": plan["base_root"], "summary": plan["summary"]})
            if not any(e.get("status") == "ready" for e in plan["items"]):
                for e in plan["items"]:
                    all_skipped.append({"path": e.get("path") or "", "title": e.get("title") or "",
                                        "status": e.get("status") or "skipped",
                                        "reason": e.get("reason") or e.get("status") or "skipped"})
                continue
            r = core.organize_execute(plan, log_path=None)
            all_moves.extend(r.get("moves") or [])
            all_skipped.extend(r.get("skipped") or [])
            all_failed.extend(r.get("failed") or [])
            moved_files += int(r.get("moved_files") or 0)
            moved_items += int(r.get("moved_items") or 0)
            if r.get("log"):
                logs.append(r["log"])
            if r.get("updates"):
                with self.lock:
                    core._organize_apply_updates(its, r)
                    self.by_path = {it.get("path"): it for it in self.items}
                    self.covers.clear()
        if logs:
            self.last_organize_log = logs[-1]
        if moved_items:
            msg = f"Organized {_titles(moved_items)} · {moved_files} file(s) → {folder_label}/"
        else:
            msg = "Nothing was moved — already organized or blocked"
        if all_skipped:
            msg += f" · {len(all_skipped)} skipped"
        if all_failed:
            msg += f" · {len(all_failed)} failed (rolled back)"
        return {"ok": moved_items > 0, "moved": moved_files, "moved_items": moved_items,
                "moved_files": moved_files, "mode": spec["preset"],
                "pattern": spec["pattern"], "folder_name": folder_label,
                "skipped": all_skipped[:80], "skipped_count": len(all_skipped),
                "failed": all_failed[:40], "failed_count": len(all_failed),
                "moves": [[o, n] for o, n in all_moves], "logs": logs,
                "log": logs[-1] if logs else "", "roots": summaries, "msg": msg}

    def _log_dir_ok(self, path):
        try:
            ap = os.path.abspath(path)
            for d in (os.path.join(core._user_data_dir(), "logs"), core._app_dir()):
                base = os.path.abspath(d)
                if os.path.normcase(ap).startswith(os.path.normcase(base) + os.sep):
                    return True
        except Exception:
            pass
        return False

    def revert_pick(self, kind="organize", path=None):
        """Revert one saved log. With *path* (from list_revert_logs) no file
        dialog is needed; without it the native picker opens."""
        src = path
        if not src:
            import webview
            src = self._dialog(webview.OPEN_DIALOG, allow_multiple=False,
                               directory=os.path.join(core._user_data_dir(), "logs"),
                               file_types=("Log files (*.log)", "All files (*.*)"))
            if not src:
                return {"ok": False, "cancelled": True}
        elif not self._log_dir_ok(src):
            return {"ok": False, "error": "Revert refused: log is outside the Game Library logs folder."}
        if not os.path.isfile(src):
            return {"ok": False, "error": "Log file not found: " + os.path.basename(src)}
        r = core.revert_from_log(src, kind=kind)
        if r.get("moves"):
            self._apply_moves([(a, b) for a, b in r["moves"]])
            with self.lock:
                self.undo_stack = []
                self.covers.clear()
        return r

    def sync_library(self, fresh=False):
        """Re-scan the remembered sources and report what changed on disk:
        added / removed / moved (renamed on disk) / changed size or version."""
        roots = [r for r in (self.last_roots or self.settings.get("last_roots") or [])
                 if r and os.path.isdir(r)]
        if not roots:
            return {"ok": False, "error": "No saved source to sync — scan drives or a folder first."}
        with self.lock:
            if self.scan.get("running"):
                return {"ok": False, "error": "A scan is already running."}
            old = list(self.items)
        t0 = time.time()
        try:
            new_items, errors = core.scan_folder(roots, depth=6, fresh=bool(fresh))
        except Exception as ex:
            return {"ok": False, "error": f"Sync failed: {ex}"}
        old_by = {os.path.normcase(it.get("path") or ""): it for it in old}
        new_by = {os.path.normcase(it.get("path") or ""): it for it in new_items}
        added = [it for it in new_items if os.path.normcase(it.get("path") or "") not in old_by]
        removed = [it for it in old if os.path.normcase(it.get("path") or "") not in new_by]
        changed = []
        for it in new_items:
            o = old_by.get(os.path.normcase(it.get("path") or ""))
            if o is None:
                continue
            if (int(o.get("size") or 0) != int(it.get("size") or 0)
                    or str(o.get("version") or "") != str(it.get("version") or "")):
                changed.append({"path": it.get("path") or "", "title": it.get("title") or "",
                                "old_size": o.get("size") or 0, "size": it.get("size") or 0,
                                "old_version": o.get("version") or "", "version": it.get("version") or ""})
        moved, used, moved_from = [], set(), set()
        for o in removed:
            tid = str(o.get("title_id") or "")
            if not tid or tid == "-":
                continue
            cands = [a for a in added if id(a) not in used
                     and str(a.get("title_id") or "") == tid
                     and core.ptype_of(a) == core.ptype_of(o)
                     and int(a.get("size") or 0) == int(o.get("size") or 0)
                     and str(a.get("version") or "") == str(o.get("version") or "")]
            if len(cands) == 1:
                used.add(id(cands[0]))
                moved_from.add(o.get("path") or "")
                moved.append({"from": o.get("path") or "", "to": cands[0].get("path") or "",
                              "title": cands[0].get("title") or o.get("title") or "",
                              "title_id": tid})
        added_real = [a for a in added if id(a) not in used]
        removed_real = [o for o in removed if (o.get("path") or "") not in moved_from]
        tot = sum((it.get("size", 0) or 0) for it in new_items)
        with self.lock:
            self.items = new_items
            self.by_path = {it.get("path"): it for it in new_items}
            self.covers.clear()
            self.undo_stack = []
            self.scan = {"running": False, "token": self.scan_token, "phase": "done",
                         "done": len(new_items), "total": len(new_items), "current": "",
                         "started": t0, "elapsed": time.time() - t0, "cancelled": False,
                         "ok": True, "count": len(new_items), "errors": len(errors),
                         "error_samples": errors[:5], "total_size": tot,
                         "total_size_str": core.fmt_size(tot),
                         "split_groups": sum(1 for it in new_items if (it.get("part_count") or 0) > 1),
                         "roots": roots, "synced": True}
        if new_items:
            _save_last_library(list(new_items))
        msg = (f"Synced — {_titles(len(new_items))} · {core.fmt_size(tot)}"
               + (f" · {len(added_real)} added" if added_real else "")
               + (f" · {len(removed_real)} removed" if removed_real else "")
               + (f" · {len(moved)} moved" if moved else "")
               + (f" · {len(changed)} changed" if changed else ""))
        return {"ok": True, "count": len(new_items), "errors": len(errors),
                "elapsed": time.time() - t0, "roots": roots,
                "added": len(added_real),
                "added_titles": [a.get("title") or "" for a in added_real[:8]],
                "removed": len(removed_real),
                "removed_titles": [o.get("title") or "" for o in removed_real[:8]],
                "moved": moved, "changed": changed[:20], "changed_count": len(changed),
                "total_size_str": core.fmt_size(tot), "msg": msg}

    def health_check(self):
        """Archive health: missing files, incomplete split sets, duplicate titles
        + provable official-name repairs for broken split sets so they can be
        fixed right from the health dialog."""
        with self.lock:
            items = list(self.items)
        missing, incomplete = [], []
        for it in items:
            p = it.get("path") or ""
            parts = list(it.get("parts") or [p])
            folder = os.path.dirname(p) if p else ""
            folder_ok = bool(folder) and os.path.isdir(core._long_path(folder))
            if not p or not any(os.path.lexists(core._long_path(x)) for x in parts):
                missing.append({"path": p, "title": it.get("title") or os.path.basename(p),
                                "title_id": it.get("title_id") or "-", "drive": core.drive_of(it),
                                "folder": folder, "folder_exists": folder_ok})
                continue
            miss = [x for x in parts if not os.path.lexists(core._long_path(x))]
            # split-index gaps: _0,_1,_2,_3,_5... means part _4 was renamed/lost
            # (the stray renamed file is skipped by scan, so without this check
            # the remaining 11 parts would look "complete").
            gap_miss = []
            expected_total = len(parts)
            if len(parts) > 1:
                parsed = []
                for x in parts:
                    info = core._split_part_info(os.path.basename(x))
                    if info:
                        parsed.append((info[0], info[1]))
                if len(parsed) == len(parts):
                    stems = {st.lower() for st, _ in parsed}
                    idxs = {i for _, i in parsed}
                    mx = max(idxs)
                    expected_total = mx + 1
                    if len(stems) == 1:
                        stem = parsed[0][0]
                        dfolder = os.path.dirname(parts[0])
                        for i in range(0, mx + 1):
                            if i not in idxs:
                                cand = os.path.join(dfolder, f"{stem}_{i}.pkg")
                                if not os.path.lexists(core._long_path(cand)):
                                    gap_miss.append(cand)
            all_miss = list(miss)
            for g in gap_miss:
                if os.path.normcase(g) not in {os.path.normcase(x) for x in all_miss}:
                    all_miss.append(g)
            if all_miss:
                incomplete.append({"path": p, "title": it.get("title") or "-",
                                   "title_id": it.get("title_id") or "-", "folder": folder,
                                   "folder_exists": folder_ok,
                                   "missing": [os.path.basename(x) for x in all_miss[:8]],
                                   "missing_paths": all_miss[:8],
                                   "missing_count": len(all_miss),
                                   "parts": len(parts),
                                   "expected_parts": max(expected_total, len(parts)),
                                   "gap_missing": len(gap_miss),
                                   "fixes": []})
        # provable official-name repairs for folders that hold a broken split set
        fix_dirs, seen_dirs = [], set()
        for e in incomplete:
            f = e.get("folder") or ""
            if not f:
                continue
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen_dirs and os.path.isdir(core._long_path(f)):
                seen_dirs.add(k)
                fix_dirs.append(f)
        fix_pairs, fix_notes = [], []
        if fix_dirs:
            try:
                fix_pairs, fix_notes = core.official_rename_repairs(fix_dirs)
            except Exception:
                fix_pairs, fix_notes = [], []
        fixes_by_dir = {}
        for a, b in fix_pairs:
            fixes_by_dir.setdefault(os.path.normcase(os.path.abspath(os.path.dirname(a))),
                                    []).append({"from": a, "to": b,
                                                "old": os.path.basename(a),
                                                "new": os.path.basename(b)})
        all_fixes = []
        for e in incomplete:
            f = e.get("folder") or ""
            if f:
                e["fixes"] = fixes_by_dir.get(os.path.normcase(os.path.abspath(f)), [])
                all_fixes.extend(e["fixes"])
        groups = {}
        for it in items:
            tid = str(it.get("title_id") or "-").upper()
            sz = int(it.get("size") or 0)
            if tid == "-" or sz <= 0:
                continue
            # content id keeps different DLCs of one game apart (same size/version)
            key = (tid, core.ptype_of(it), str(it.get("version") or "-"), sz,
                   str(it.get("content_id") or "").upper())
            groups.setdefault(key, []).append(it)
        dups = []
        for k, g in groups.items():
            if len(g) > 1:
                dups.append({"key": list(k), "title": g[0].get("title") or "-",
                             "count": len(g), "size_str": core.fmt_size(k[3]),
                             "items": [{"path": x.get("path") or "", "title": x.get("title") or "-",
                                        "drive": core.drive_of(x),
                                        "folder": os.path.dirname(x.get("path") or ""),
                                        "exists": os.path.lexists(core._long_path(x.get("path") or ""))}
                                       for x in g]})
        dups.sort(key=lambda d: (-d["count"], d["title"].lower()))
        return {"ok": True, "count": len(items),
                "present": len(items) - len(missing) - len(incomplete),
                "missing": missing[:80], "missing_count": len(missing),
                "incomplete": incomplete[:80], "incomplete_count": len(incomplete),
                "duplicates": dups[:40], "duplicates_count": len(dups),
                "fixes": all_fixes[:80], "fixes_count": len(all_fixes),
                "fix_notes": fix_notes[:20]}

    # ---------------- updates ----------------
    def _gh_token(self):
        """GitHub token for a private repository (optional)."""
        import updater as up
        return (str(self.settings.get("github_token") or "").strip()
                or up.env_gh_token())

    def _update_repo(self):
        """Release repository for the self-update check.

        GAMELIBRARY_UPDATE_REPO (env) > ``update_repo`` in settings.json >
        core.UPDATE_REPO. Point it at a public release-only repository when
        distributing closed-source builds.
        """
        import updater as up
        return up.resolve_update_repo(core.UPDATE_REPO,
                                      self.settings.get("update_repo", ""))

    def check_updates(self):
        try:
            import updater as up
            repo = self._update_repo()
            inc_pre = bool(self.settings.get("update_prerelease", False))
            info = up.fetch_latest(repo, token=self._gh_token(),
                                   include_prereleases=inc_pre)
            if not info:
                return {
                    "ok": False,
                    "error": (
                        "Could not read GitHub Releases for %s (offline, no release yet, "
                        "or the repository is private - set GAMELIBRARY_GH_TOKEN / a "
                        "GitHub token in settings, or point GAMELIBRARY_UPDATE_REPO / "
                        "the update_repo setting at a public release repository)." % repo
                    ),
                }
            try:
                newer = up.is_newer(info.get("tag", ""), core.APP_VERSION)
            except Exception:
                newer = False
            return {"ok": True, "newer": bool(newer), "info": info,
                    "current": core.APP_VERSION}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def download_update(self):
        try:
            import updater as up
            repo = self._update_repo()
            inc_pre = bool(self.settings.get("update_prerelease", False))
            info = up.fetch_latest(repo, token=self._gh_token(),
                                   include_prereleases=inc_pre)
            if not info:
                return {"ok": False, "error": "No release info."}
            asset = up.pick_exe_asset(info, (core.UPDATE_EXE,))
            if not asset:
                return {"ok": False, "error": "No .exe asset in this release."}
            import tempfile
            tmp = tempfile.mkdtemp(prefix="update_")
            dest = os.path.join(tmp, asset["name"])
            up.download(asset["url"], dest)
            if up.stage_and_restart(dest):
                return {"ok": True, "restart": True}
            return {"ok": True, "restart": False, "path": dest}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------------- about ----------------
    def get_about(self):
        return {"version": core.APP_VERSION,
                "addr": core.SUPPORT_ADDR,
                "update_repo": self._update_repo(),
                "links": [["Website / Links", "https://loopayeh.github.io/"],
                          ["GitHub Support", core.SUPPORT_URL],
                          ["Coffee (IR)", "https://coffeebede.com/loopayeh"]]}


# ---------------------------------------------------------------------------
def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    # CLI passthrough: the exe is windowed, so --scan/--help also work without the GUI.
    if args and (args[0] == "--scan" or args[0] in ("--help", "-h")):
        core.cli_main(args)
        return
    if "--classic" in args:
        core.run_gui()
        return
    try:
        import webview
    except Exception:
        core.run_gui()
        return
    res = _res_dir()
    html = webbundle.load_main_html(res)
    index = None
    if html is None:
        # Source/dev mode (or a missing/corrupt bundle): serve the raw web/ files.
        index = os.path.join(res, "web", "index.html")
        if not os.path.isfile(index):
            core.run_gui()
            return
    api = Api()
    opts = dict(js_api=api, width=1440, height=900, min_size=(1180, 740),
                background_color="#0d1016", text_select=True, confirm_close=False)
    if html is not None:
        # Shipped builds: decrypted, self-contained HTML (no loose web/ files).
        win = webview.create_window(APP_TITLE, html=html, **opts)
    else:
        # Source/dev mode (or a damaged bundle): serve the normal web/ files.
        win = webview.create_window(
            APP_TITLE, url=__import__("pathlib").Path(index).as_uri(), **opts)
    api._window = win
    icon = os.path.join(res, "assets", "logo.ico")
    storage = os.path.join(core._user_data_dir(), "webview")
    try:
        os.makedirs(storage, exist_ok=True)
    except Exception:
        pass
    debug = os.environ.get("GL_DEBUG") == "1"
    if debug:
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
        _port = os.environ.get("GL_DEBUG_PORT")   # optional remote debugging (dev only)
        if _port:
            try:
                webview.settings["REMOTE_DEBUGGING_PORT"] = int(_port)
            except Exception:
                pass
    webview.start(icon=icon if os.path.isfile(icon) else None,
                  private_mode=False, storage_path=storage,
                  debug=debug)


if __name__ == "__main__":
    main()
