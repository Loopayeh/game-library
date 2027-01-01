"""Self-update helper for the Hermes game tools (stdlib only, no deps).

Flow:
  1. check_in_background() reads GitHub releases in a thread. Stable releases
     only by default; include_prereleases=True also offers pre-releases and
     picks the newest version overall.
  2. The app compares the tag with its own APP_VERSION via is_newer().
  3. On "Download + Restart", the new .exe is downloaded to a temp dir and
     stage_and_restart() swaps it in via a small .bat (Windows cannot
     overwrite a running exe directly) and relaunches it.

Nothing here touches tkinter, so it is safe to use from any thread; the
app must marshal UI work back with root.after().
"""
import json as _json
import os as _os
import re as _re
import subprocess as _subprocess
import sys as _sys
import threading as _threading
import urllib.request as _ureq

UPDATE_REPO_ENV = "GAMELIBRARY_UPDATE_REPO"
GH_TOKEN_ENVS = ("GAMELIBRARY_GH_TOKEN", "GITHUB_TOKEN")
_REPO_PART = r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?"
_REPO_RE = _re.compile(r"^%s/[A-Za-z0-9_.-]+$" % _REPO_PART)


def normalize_update_repo(value):
    """Normalize an update repository override to ``owner/repo``.

    Accepts ``owner/repo``, ``owner/repo.git`` or a full
    ``https://github.com/owner/repo`` URL. Returns "" for empty/invalid input.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    text = _re.sub(r"^https?://(?:www\.)?github\.com/", "", text, flags=_re.I)
    text = text.strip().strip("/")
    if text.lower().endswith(".git"):
        text = text[:-4]
    text = text.strip("/")
    if not _REPO_RE.fullmatch(text):
        return ""
    owner, name = text.split("/", 1)
    if name in (".", ".."):
        return ""
    return "%s/%s" % (owner, name)


def resolve_update_repo(default_repo, setting="", environ=None):
    """Release repository used by the self-update check.

    Priority: ``GAMELIBRARY_UPDATE_REPO`` environment variable > ``update_repo``
    setting in settings.json > *default_repo* (``core.UPDATE_REPO``). Invalid
    overrides are ignored so a typo never breaks updates. The default stays the
    development repository; point the override at a public release-only
    repository when publishing closed-source builds.
    """
    env = _os.environ if environ is None else environ
    base = normalize_update_repo(default_repo) or str(default_repo or "").strip()
    try:
        env_val = normalize_update_repo(env.get(UPDATE_REPO_ENV))
    except Exception:
        env_val = ""
    if env_val:
        return env_val
    set_val = normalize_update_repo(setting)
    if set_val:
        return set_val
    return base


def env_gh_token(environ=None):
    """GitHub token from GAMELIBRARY_GH_TOKEN / GITHUB_TOKEN, or None."""
    env = _os.environ if environ is None else environ
    for key in GH_TOKEN_ENVS:
        val = str(env.get(key) or "").strip()
        if val:
            return val
    return None


def parse_version(s):
    """Version string -> comparable key.

    'v1.6.1' -> ((1, 6, 1), (1,))
    '1.19.4-pre2' -> ((1, 19, 4), (0, ((1, 'pre', 2),)))
    A final release sorts after its own pre-releases; numeric parts compare
    numerically (1.11 > 1.2).
    """
    s = (s or "").strip()
    if s[:1].lower() == "v":
        s = s[1:]
    main, _sep, pre = s.partition("-")
    parts = []
    for p in main.split("."):
        d = ""
        for ch in p:
            if ch.isdigit():
                d += ch
            else:
                break
        parts.append(int(d) if d else 0)
    nums = tuple(parts) or (0,)
    if not pre:
        return (nums, (1,))
    tokens = []
    for tok in _re.split(r"[.\-_+]", pre.lower()):
        if not tok:
            continue
        if tok.isdigit():
            tokens.append((0, int(tok), ""))
        else:
            m = _re.match(r"([a-z]+)(\d*)$", tok)
            if m and m.group(2):
                tokens.append((1, m.group(1), int(m.group(2))))
            else:
                tokens.append((1, tok, 0))
    return (nums, (0, tuple(tokens)))


def is_newer(latest_tag, current):
    """True if latest_tag is a strictly newer version than current."""
    la = parse_version(latest_tag)
    cu = parse_version(current)
    na, nb = la[0], cu[0]
    n = max(len(na), len(nb))
    na = na + (0,) * (n - len(na))
    nb = nb + (0,) * (n - len(nb))
    if na != nb:
        return na > nb
    return la[1] > cu[1]


def is_prerelease_tag(tag):
    """True when a version tag carries a pre-release suffix (-pre2, -rc1...)."""
    s = (tag or "").strip()
    if s[:1].lower() == "v":
        s = s[1:]
    _main, sep, pre = s.partition("-")
    return bool(sep and pre.strip())


def release_from_dict(data):
    """Normalize one GitHub release object; None when it is unusable."""
    if not isinstance(data, dict) or not data.get("tag_name"):
        return None
    if data.get("draft"):
        return None
    assets = []
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("browser_download_url"):
            assets.append({"name": a.get("name", ""),
                           "url": a["browser_download_url"],
                           "size": a.get("size", 0) or 0})
    tag = data.get("tag_name", "")
    return {"tag": tag,
            "name": data.get("name", "") or tag,
            "body": data.get("body", "") or "",
            "prerelease": bool(data.get("prerelease")) or is_prerelease_tag(tag),
            "assets": assets}


def select_release(releases, include_prereleases=False):
    """Pick the newest version from a GitHub release list."""
    best = None
    best_key = None
    for data in releases or []:
        rel = release_from_dict(data)
        if rel is None:
            continue
        pre = rel.pop("prerelease")
        if pre and not include_prereleases:
            continue
        key = parse_version(rel["tag"])
        if best is None or key > best_key:
            best, best_key = rel, key
    return best


def fetch_latest(repo, timeout=12, include_prereleases=False, token=None):
    """Return the newest GitHub release dict, or None (no release / private
    repo / no network). Never raises. Keys: tag, name, body,
    assets[{name,url,size}]. Stable releases only unless include_prereleases.

    A GitHub token (argument, GAMELIBRARY_GH_TOKEN or GITHUB_TOKEN env) lets
    a private repository's releases be read; it is only sent when provided.
    A public repository needs no token. If a token is rejected, the request
    is retried once without it so a stale token never hides a public release.
    """
    url = "https://api.github.com/repos/%s/releases?per_page=100" % repo
    token = token or env_gh_token()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "%s updater" % repo,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = "Bearer %s" % token

    def _get(hdrs):
        req = _ureq.Request(url, headers=hdrs)
        with _ureq.urlopen(req, timeout=timeout) as r:
            return _json.loads(r.read().decode("utf-8", "replace"))

    try:
        data = _get(headers)
    except Exception:
        if not token:
            return None
        # A stale/invalid token makes GitHub reject even public repositories:
        # retry anonymously so public release repos work without a token.
        try:
            anon = {k: v for k, v in headers.items() if k != "Authorization"}
            data = _get(anon)
        except Exception:
            return None
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return None
    return select_release(data, include_prereleases)


def check_in_background(repo, callback, include_prereleases=False):
    """Fetch the newest release in a daemon thread, then call
    callback(release_or_None). callback runs in the worker thread."""
    def _work():
        try:
            info = fetch_latest(repo, include_prereleases=include_prereleases)
        except Exception:
            info = None
        try:
            callback(info)
        except Exception:
            pass
    _threading.Thread(target=_work, daemon=True).start()


def pick_exe_asset(info, exe_names=()):
    """Best .exe asset: exact exe name match first, else first .exe."""
    exes = [a for a in (info or {}).get("assets", [])
            if a.get("name", "").lower().endswith(".exe")
            and a.get("url")]
    if not exes:
        return None
    want = {n.lower() for n in (exe_names or ())}
    for a in exes:
        if a["name"].lower() in want:
            return a
    return exes[0]


def download(url, dest, progress=None, timeout=120):
    """Download url to dest. progress(got_bytes, total_bytes) is optional."""
    req = _ureq.Request(url, headers={"User-Agent": "updater"})
    with _ureq.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        try:
            total = int(r.getheader("Content-Length") or 0)
        except Exception:
            total = 0
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                try:
                    progress(got, total)
                except Exception:
                    pass


def stage_and_restart(new_path):
    """Swap the running exe with new_path and relaunch it.

    Returns True if the swap was launched (caller must exit immediately).
    Returns False when not running as a frozen exe (dev mode) — the caller
    should then tell the user where the file was saved.
    """
    if not getattr(_sys, "frozen", False):
        return False
    exe = _os.path.abspath(_sys.executable)
    bat = _os.path.join(_os.path.dirname(exe), "_update_swap.bat")
    with open(bat, "w", encoding="ascii", errors="replace") as f:
        f.write('@echo off\r\n'
                'timeout /t 3 /nobreak >nul\r\n'
                'copy /y "%s" "%s" >nul\r\n'
                'start "" "%s"\r\n'
                'del "%s" >nul 2>&1\r\n'
                'del "%%~f0" >nul 2>&1\r\n'
                % (new_path, exe, exe, new_path))
    flags = getattr(_subprocess, "DETACHED_PROCESS", 0)
    _subprocess.Popen(["cmd", "/c", bat], stdin=_subprocess.DEVNULL,
                      stdout=_subprocess.DEVNULL, stderr=_subprocess.DEVNULL,
                      creationflags=flags, close_fds=False)
    return True
