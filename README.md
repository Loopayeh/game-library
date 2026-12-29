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

- **`GameLibrary-Setup-v1.3.1.exe`** — recommended. Per-user Setup (no admin), installs the fast folder build to `%LOCALAPPDATA%\Programs\Loopayeh\Game Library`, adds Start Menu and optional desktop shortcuts, and includes an uninstaller.
- **`GameLibrary-1.3.1-Folder.zip`** — portable folder build: unzip anywhere and run `GameLibrary.exe` (fastest startup, no installation).
- **`GameLibrary.exe`** — portable single-file build (slower first launch, also used by in-app self-update).
- `SHA256SUMS-v1.3.1.txt` — SHA-256 checksums for all assets.

The UI is rendered in a native Edge WebView2 window (Runtime is preinstalled on Windows 11 and up-to-date Windows 10; install it from Microsoft if missing). The classic Tk window stays available with `--classic`.

## Windows notice

The builds are unsigned, so Windows may warn before running them:

- **Windows protected your PC** (SmartScreen, "Unknown publisher") — click **More info → Run anyway**.
- **Smart App Control blocked an app** (Windows 11 with Smart App Control on) — there is no "Run anyway" button; run [from source](#build-from-source) or turn Smart App Control off.

## What's new in v1.3.1

- **Graphite UI** — the shared theme used across PKG Sender and PKG Viewer: neutral matte charcoal surfaces (`#18181b` / `#1e1e21` / `#27272a`), soft silver chrome (`#ececef` primary buttons with dark ink), hairline white borders and no blue/purple gradients. Semantic colours are restrained and format badges keep their muted PKG Viewer hues.
- **Archive health & repair** — health checks split-set part indices and catches numbering gaps: if a part of a split PKG was renamed or lost (e.g. `…_4.pkg` → `…-A022526300_4.pkg`), the remaining parts (`_0.._3`, `_5.._N`) no longer masquerade as complete. The dialog reports the missing expected part (`N of M parts present · numbering gap`) and offers **Fix name(s)** / **Fix all names (N)** when a renamed stray part can be matched to the official set.
- **Folder build + per-user Setup** — Setup installs the fast onedir folder build (`GameLibrary.exe` + `_internal`) under `%LOCALAPPDATA%\Programs\Loopayeh\Game Library`, no admin required. Portable folder zip and single-file builds are attached too.
- **Refreshed format icons** — new crisp **APP** icon matching the PKG / ISO / EXF / PFS / FPK icon set, and sidebar FORMAT labels are consistently white with the colours carried by the icons.
- **Update check on startup** — the app checks GitHub Releases shortly after launch and shows the update dialog when a newer release exists; toggle **Check for updates on startup** in **About**.

Full history: [CHANGELOG.md](CHANGELOG.md).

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
- Settings: `%LOCALAPPDATA%\Loopayeh\GameLibrary\settings.json` (includes favourites, the remembered scan sources and `update_check`)
- Auto-saved last library (restored on launch): `%LOCALAPPDATA%\Loopayeh\GameLibrary\last-library.gamelibrary`
- Scan cache: `%LOCALAPPDATA%\Loopayeh\GameLibrary\cache\`
- Rename / organize / revert logs: `%LOCALAPPDATA%\Loopayeh\GameLibrary\logs\`
- Installed program (Setup): `%LOCALAPPDATA%\Programs\Loopayeh\Game Library\`

Write `Farsi` anywhere in a game's file or folder name and it gets an `FA` chip and its own **Farsi subtitle only** filter (also exported with `[FA]` in TXT lists).

## Updates

The app checks GitHub Releases for `Loopayeh/game-library`. **Download + Restart** downloads the release asset named `GameLibrary.exe`, swaps it in beside the running exe via a short batch script and relaunches. Automatic checks on startup can be turned off in **About**; **Check updates** still works on demand.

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
pyinstaller --noconfirm GameLibrary-onedir.spec   :: dist\GameLibrary-1.3.1-Folder (folder build)
pyinstaller --noconfirm GameLibrary.spec          :: dist\GameLibrary.exe (portable single file)
iscc installer\GameLibrary.iss                    :: dist\GameLibrary-Setup-v1.3.1.exe (Inno Setup 6)
```

The specs resolve `PKG_VIEWER = ..\pkg-viewer` relative to the repo, so the side-by-side layout above is required for builds.

## Repository layout

| Path | Purpose |
| --- | --- |
| `gamelibrary.py` | Core: parsing, scanning, cache, PDF/TXT export, organize/rename engine, CLI, classic Tk UI |
| `gamelibrary_app.py` | pywebview host and JS bridge for the web UI |
| `web/` | Front-end: `index.html`, `app.js`, `app.css`, format icons |
| `updater.py` | GitHub Releases update helper |
| `samples/` | Tiny demo fixtures for every supported format |
| `installer/GameLibrary.iss` | Inno Setup script (per-user folder-build Setup) |
| `assets/` | Logo and app icon |
| `GameLibrary-onedir.spec`, `GameLibrary.spec` | PyInstaller folder / single-file specs |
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
