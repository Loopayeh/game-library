# Game Library — PS3 / PS4 / PS5

<img src="assets/logo.png" width="96" alt="Game Library logo">

**Game Library** is a desktop browser for your PlayStation game archive. Point it at a folder — or several drives at once — full of PS3 / PS4 / PS5 files and see your whole collection at a glance: cover art, title, Title ID, format, version and size. Pick titles and export a clean PDF (dark or light, list / grid / covers wall), a TXT list, or copy the list to the clipboard.

Works with `.pkg` packages (official, FPKG and split sets), `.iso` disc images, `.exfat` / `.ffpfsc` / `.ffpkg` images and app folders. Parsing is powered by [PKG Viewer](https://github.com/Loopayeh/pkg-viewer).

![Game Library — list view](docs/screenshot.png)

| Covers view | Customer PDF |
| --- | --- |
| ![Covers view](docs/screenshot-covers.png) | ![Customer PDF](docs/screenshot-pdf.png) |

## Download

Grab the latest release from [Releases](../../releases/latest). Windows 10/11 x64, no Python needed.

- **`GameLibrary-Setup-v1.0.0.exe`** — recommended. Per-user Setup (no admin), installs the fast folder build to `%LOCALAPPDATA%\Programs\Loopayeh\Game Library`, adds Start Menu and optional desktop shortcuts, and includes an uninstaller.
- **`GameLibrary.exe`** — portable single-file build (slower first launch, also used by in-app self-update).
- `SHA256SUMS-v1.0.0.txt` — SHA-256 checksums for all assets.

The UI is rendered in a native Edge WebView2 window (Runtime is preinstalled on Windows 11 and up-to-date Windows 10; install it from Microsoft if missing). The classic Tk window stays available with `--classic`.

## Windows notice

The builds are unsigned, so Windows may warn before running them:

- **Windows protected your PC** (SmartScreen, "Unknown publisher") — click **More info → Run anyway**.
- **Smart App Control blocked an app** (Windows 11 with Smart App Control on) — there is no "Run anyway" button; run [from source](#build-from-source) or turn Smart App Control off.

## Highlights

- Browse PS3 / PS4 / PS5 collections with cover art, list view and a full details panel.
- Archive health checks that find missing files, duplicates and broken split PKGs — with one-click repair for renamed parts.
- Safe organize, rename and revert tools with live previews and full undo logs.
- Export picked titles as PDF (dark or light, list / grid / covers wall), TXT, or copy to the clipboard.
- Install with the per-user Setup (no admin) or run the portable single-file build.

## Features

- **Cover wall and compact list** views, switchable from the top bar (double-click a card or row to open its folder).
- **Details panel** with cover, Title ID, version, region, platform, size, dates, signature, Content ID, file name and folder — with one-click copy.
- **Sidebar filters** with counts: console (PS5 / PS4 / PS3), type (base / update / DLC), format, drive, favourites and Farsi-subtitle titles.
- **Instant search** across title, Title ID, region, path, version and file name, plus sorting (Title A–Z, largest first, newest added, recently modified).
- **Picks & export** — tick titles (or press <kbd>Space</kbd>); exports follow your pick order. **Export PDF** offers Dark / Light × List / Grid / Covers-wall layouts with a live preview, plus **TXT** and **Copy**.
- **Favorites** — star in the details panel, gold star on cards/rows and a sidebar filter.
- **Library snapshots** (`.gamelibrary`) — save the scanned collection with covers and reopen it later without the drives attached.
- **Sync** — re-scans the remembered sources and reports what changed on disk (added, removed, moved/renamed, changed size or version), remapping picks and favourites.
- **Safe tools** — Rename, Batch rename with live preview, Fix official names (handles any renamed part), Organize into folders, Undo and Revert from logs, Archive health.
- **Organize** — six presets (**Per Game**, **By Kind**, **By Type**, **A-Z Shelf**, **Flat by Console**, **Custom Pattern** with tokens `{console} {kind} {format} {type} {game} {letter} {region} {title} {tid}`). Official PKG and FPKG are always separated by a mandatory `{kind}` bucket (`Official PKG`, `FPKG`, `ISO`, `exFAT`, `FFPFSC`, `FFPKG`, `App Folder`). Dry-run preview, conflict detection, write-ahead log, verified same-drive moves, per-title rollback and one-click revert.
- **Scanning** — multi-part PKGs are merged into one title (summed size, `SPLIT ×N` chip, `N PARTS` badge); dev/build and system folders are skipped; live progress with Cancel; parallel parsing with a persistent cache.
- **Auto-save** — the last scanned library is restored on launch.

## Supported formats

| Format | Files | Notes |
| --- | --- | --- |
| **PKG** | `.pkg` | PS3 / PS4 / PS5 official and FPKG packages, including split multi-part sets |
| **ISO** | `.iso` | PS3 disc images (ISO9660 + `PS3_GAME/PARAM.SFO`) |
| **exFAT image** | `.exfat` | PS5 game dumps |
| **FFPFSC image** | `.ffpfsc` | PS5 compressed PFS dumps |
| **FFPKG image** | `.ffpkg` | PS5 UFS2 dumps |
| **App folder** | folders | extracted PS5 / PS3 game folders (`sce_sys/…`) |

Tiny demo files for every format live in [`samples/`](samples/README.md) (expected scan result: 7 titles).

## Usage

Download a build from [Releases](../../releases/latest) — no Python needed.

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| <kbd>Ctrl</kbd>+<kbd>F</kbd> | Focus search |
| <kbd>←</kbd> <kbd>→</kbd> <kbd>↑</kbd> <kbd>↓</kbd> | Move selection (grid-aware in Covers view) |
| <kbd>Space</kbd> | Pick / unpick the selected title |
| <kbd>Enter</kbd> | Open the selected title's folder in Explorer |
| <kbd>F2</kbd> | Rename the selected title |
| Right-click | Context menu: pick, favourite, organize, rename, fix official, open folder, copy path/info |
| <kbd>Esc</kbd> | Close a menu / dialog · leave search · clear search |

### CLI

`GameLibrary.exe --scan …` works in the windowed build:

```bat
GameLibrary.exe --scan D:\Games game-library.pdf
GameLibrary.exe --scan ALL --depth=2 --theme=dark --console=ps5 list.pdf
GameLibrary.exe --scan D:\Games --save-lib=my-games.gamelibrary
GameLibrary.exe --scan . --lib=my-games.gamelibrary --hide-dlc shop-list.pdf
GameLibrary.exe --scan D:\Games --organize --organize-mode=per_game
GameLibrary.exe --scan D:\Games --organize --organize-mode=custom --organize-pattern="{console}/{kind}/{game}"
```

```text
Game Library — CLI
  GameLibrary.exe --scan <folder|ALL> [options] [out.pdf|out.txt]
    --sort=size|title|added   --fmt=pkg,folder   --depth=1..8
    --console=ps5,ps4,ps3     --search=text       --farsi
    --hide-dlc --hide-updates --fresh            --theme=light|dark
    --layout=list|grid|covers                    --lib=<snapshot>
    --save-lib=<snapshot>     --organize [--organize-mode=per_game|by_kind|by_type|shelf|flat|custom]
                              [--organize-pattern='{console}/{game}/{kind}']
```

### Where data lives

- Snapshots: wherever you save them (`.gamelibrary` files, JSON with embedded covers)
- Settings: `%LOCALAPPDATA%\Loopayeh\GameLibrary\settings.json` (includes favourites, the remembered scan sources, `update_check` / `update_prerelease`, and the optional `update_repo` / `github_token` overrides)
- Auto-saved last library (restored on launch): `%LOCALAPPDATA%\Loopayeh\GameLibrary\last-library.gamelibrary`
- Scan cache: `%LOCALAPPDATA%\Loopayeh\GameLibrary\cache\`
- Rename / organize / revert logs: `%LOCALAPPDATA%\Loopayeh\GameLibrary\logs\`
- Installed program (Setup): `%LOCALAPPDATA%\Programs\Loopayeh\Game Library\`

Write `Farsi` anywhere in a game's file or folder name and it gets an `FA` chip and its own **Farsi subtitle only** filter (also exported with `[FA]` in TXT lists).

## Updates

The app checks GitHub Releases for `Loopayeh/game-library` by default. **Download + Restart** downloads the release asset named `GameLibrary.exe`, swaps it in beside the running exe via a short batch script and relaunches. Automatic checks on startup can be turned off in **About**; **Check updates** still works on demand.

To point the updater at another repository (for example a public release-only repository), use the `GAMELIBRARY_UPDATE_REPO` environment variable or the `update_repo` setting in `settings.json`. Priority is environment variable > setting > default `Loopayeh/game-library`; invalid values are ignored. `owner/repo`, `owner/repo.git` and full `https://github.com/owner/repo` URLs are accepted. A private repository needs a GitHub token (`GAMELIBRARY_GH_TOKEN` or `GITHUB_TOKEN` environment variable, or `"github_token"` in `settings.json`); a public repository needs none, and a rejected token is retried anonymously.

## Semi-closed source / closed-source release

Game Library is developed in `Loopayeh/game-library`. The source can stay private; users only need compiled release assets:

1. **Keep the development repository private.** Never make it public and never attach source archives to releases.
2. **Create a separate public release-only repository** (for example `Loopayeh/game-library-releases`) that contains only a README (what the app is, download links, install steps) and GitHub Releases with the built assets: the Setup installer (`GameLibrary-Setup-<ver>.exe`) and the portable exe (`GameLibrary.exe`). Do not push source branches or tags there.
3. **Bump the version** in `gamelibrary.py` (`APP_VERSION`) and `installer/GameLibrary.iss` (`MyAppVersion`), update `CHANGELOG.md`, rebuild, and upload the assets to a GitHub Release tagged `v<version>` in the public release-only repository.
4. **Point the built-in updater at the public repo** — either set `GAMELIBRARY_UPDATE_REPO=owner/game-library-releases` on the build/distribution environment, write `"update_repo": "owner/game-library-releases"` into `%LOCALAPPDATA%\Loopayeh\GameLibrary\settings.json`, or change the default `UPDATE_REPO` in `gamelibrary.py` before building.

### What is protected

- **No readable UI on disk:** shipped builds (`_internal\`) contain no `web\` HTML/CSS/JS files. Before PyInstaller Analysis the specs call `webbundle.ensure_bundles(ROOT)` (same code as `python tools\pack_web.py`) to inline `web\index.html`, `app.css`, `app.js`, the logo and all six format icons (data URIs) into one HTML document, zlib-compress it and encrypt it into `webbundle.bin` (SHA-256 counter-mode XOR stream cipher + truncated SHA-256 integrity tag, key derived at runtime from split parts). At runtime the app decrypts the bundle in memory and passes it to pywebview as `html=` (WebView2 `NavigateToString`); nothing is written to disk. Source/dev runs — or a missing/corrupt bundle — fall back to raw `web\index.html` via `file://`, and finally to the classic Tk window.
- **No Python source:** Python modules are compiled to bytecode inside the PyInstaller archive with `optimize=2` (docstrings and asserts removed); `.py` files, `.spec` files and `tools\` are never placed in the installer or portable exe.
- **Private source repository and update path:** the full source, build scripts and history stay in the private repository; self-update reads releases from the configured release-only repository and no tokens are embedded in the app.
- **Clean upgrades:** the Setup installer's `[InstallDelete]` removes legacy loose `_internal\web` and `web` folders before copying the hardened build.
- **Runtime assets kept:** `assets\logo.ico` (window/icon), `assets\logo.png` and `assets\assets_about.png` still ship because the classic Tk window (`--classic`), PDF export and About dialog need them; `webview\js` is pywebview's own runtime.

### What is not protected

- **No client-side protection is absolute.** The decryption key ships inside the app, so a determined reverse engineer can still dump the decrypted HTML/CSS/JS from WebView2 memory, inspect Python bytecode with a decompiler, or hook the running process. The packing raises the effort bar (nothing trivially copyable from `_internal\`) — it is not DRM.
- **Never embed secrets in the app.** Do not put GitHub tokens, API keys or signing secrets in the code, settings defaults or bundle. Keep GitHub tokens in environment variables (`GAMELIBRARY_GH_TOKEN` / `GITHUB_TOKEN`) or in the user's own `settings.json`, and remember that a token typed into a shipped app is visible to that user.

## Build from source

**Prerequisites:** Python 3.12+, Pillow, `reportlab==4.2.5` (newer reportlab 5.x bundles are blocked by Windows Smart App Control), `pywebview` (with pythonnet) and PyInstaller. The parser is imported from [PKG Viewer](https://github.com/Loopayeh/pkg-viewer) — clone both repos side by side:

```text
GitHub/
  pkg-viewer/
  game-library/
```

```bat
pip install Pillow reportlab==4.2.5 pywebview pyinstaller
GameLibrary.bat
```

`GameLibrary.bat` starts the web UI; `python gamelibrary_app.py --classic` opens the classic Tk window.

Build Windows artifacts (Inno Setup 6 is only needed for the Setup installer):

```bat
pyinstaller --noconfirm GameLibrary-onedir.spec   :: dist\GameLibrary-1.0.0-Folder (folder build)
pyinstaller --noconfirm GameLibrary.spec          :: dist\GameLibrary.exe (portable single file)
iscc installer\GameLibrary.iss                    :: dist\GameLibrary-Setup-v1.0.0.exe (Inno Setup 6)
```

The specs resolve `PKG_VIEWER = ..\pkg-viewer` relative to the repo, so the side-by-side layout above is required for builds. Both specs regenerate `build\web_bundles\webbundle.bin` before Analysis (also available as `python tools\pack_web.py`), bundle that encrypted file instead of raw `web\` files, and compile Python with `optimize=2`.

## Tests

```bat
python -m unittest discover -s tests -v
```

31 tests cover the encrypted web bundle packer/loader, plaintext absence, tamper/corruption handling, inlined CSS/JS/logo/icon checks, runtime `html=` loading and dev fallbacks, hardened spec/installer checks, and the update-repository override (env/setting/default resolution, token retry and bridge wiring).

## Repository layout

| Path | Purpose |
| --- | --- |
| `gamelibrary.py` | Core: parsing, scanning, cache, PDF/TXT export, organize/rename engine, CLI, classic Tk UI |
| `gamelibrary_app.py` | pywebview host and JS bridge for the web UI |
| `web/` | Front-end **sources** (dev mode + build-time input): `index.html`, `app.js`, `app.css`, format icons. Shipped builds carry only encrypted `webbundle.bin` |
| `webbundle.py` | UI bundle packer + runtime loader: inlines HTML/CSS/JS/logo/icons, zlib-compresses and encrypts into `webbundle.bin`; `load_main_html()` decrypts in memory; dev fallback to `web/index.html` |
| `tools/pack_web.py` | Build-time UI packer CLI (wraps `webbundle.ensure_bundles`); the specs run the same packer before Analysis |
| `updater.py` | GitHub Releases update helper, update-repository override (`GAMELIBRARY_UPDATE_REPO` / `update_repo`), token + anonymous retry |
| `tests/` | Unit tests (`python -m unittest discover -s tests -v`) |
| `samples/` | Tiny demo fixtures for every supported format |
| `installer/GameLibrary.iss` | Inno Setup script (per-user folder-build Setup, legacy `web\` cleanup on upgrade) |
| `assets/` | Logo (`logo.png`, `logo.ico`) and `assets_about.png` for the classic Tk window |
| `GameLibrary-onedir.spec`, `GameLibrary.spec` | PyInstaller folder / single-file specs (run the packer, ship `webbundle.bin`, `optimize=2`) |
| `docs/` | README screenshots |

## Support

If you enjoy what I build and want to support my work, you can donate. Every bit of support means a lot. 💙

USDT (BEP-20): `0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50`

<a href="https://coffeebede.com/loopayeh" target="_blank" rel="noopener"><img src="https://coffeebede.com/banner.svg?u=loopayeh" width="468" height="100" alt="برام یه قهوه بخر" /></a>

[☕ برام یه قهوه بخر — coffeebede.com/loopayeh](https://coffeebede.com/loopayeh)
*(🇮🇷 برای ایران — حمایت تومانی)*

## Credits

Built by **Loopayeh** with Python, Edge WebView2 (pywebview) and PyInstaller. Package parsing is powered by [PKG Viewer](https://github.com/Loopayeh/pkg-viewer).

## License

[MIT](LICENSE) © 2026 Loopayeh
