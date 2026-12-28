# Game Library — PS3 / PS4 / PS5

![Game Library](screenshot.png)

**Game Library** is a beautiful desktop browser for your PlayStation game archive. Point it at a folder — or several drives at once — full of PS3 / PS4 / PS5 files and see your whole collection at a glance: cover art, title, Title ID, format, version, size. Pick titles and export a clean PDF (dark or light, list / grid / covers wall), a TXT list, or copy the list to the clipboard.

Works with `.pkg` packages, `.iso` disc images, `.exfat` / `.ffpfsc` / `.ffpkg` images and app folders. Parsing is powered by [PKG Viewer](https://github.com/Loopayeh/pkg-viewer).

![Customer PDF](screenshot-pdf.png)

## What's new in v1.3.1

- **Archive health catches split-set numbering gaps** — if a part of a split PKG was renamed or lost (e.g. `…_4.pkg` → `…-A022526300_4.pkg`), scan skips the stray lone part and the remaining parts (`_0.._3`, `_5.._N`) used to look complete. Health now checks the part indices, reports the missing expected part (`…_4.pkg`), counts the set as broken (`N of M parts present · numbering gap`) and offers **Fix name(s)** right in the dialog when a renamed stray part can be matched to the official set.
- **Folder builds** — Game Library v1.3.1 is now installed as a fast onedir folder build (no installer / no UAC needed): `%LOCALAPPDATA%\Programs\Loopayeh\Game Library\GameLibrary.exe` + `_internal`.

## What's new in v1.3.0

- **New shared theme — Graphite** (same palette as PKG Sender 1.3.0): neutral matte charcoal surfaces (`#18181b` / `#1e1e21` / `#27272a`), soft silver chrome (`#ececef` primary buttons with dark ink), hairline white borders and no blue/purple gradients. Semantic colors are restrained to muted silver, soft green `#4fd1a1`, amber `#e5b25c`, terracotta `#d97854` and soft red `#f87171`; format badges keep their muted PKG Viewer hues.
- **Theme tokens** live at the top of `web/app.css` (`:root`), so the whole UI — topbar, sidebar, cards, details, modals, organize dialog, health and status bar — follows the Graphite palette.

## What's new in v1.2.2

- **Organize redesigned — generic presets, no personal layout** — the old device-specific `Split` / `Per-game (PS4 only)` modes are replaced by six public layouts, all powered by the same safe engine (dry-run preview, write-ahead log, verified same-drive renames, per-title rollback, revert):
  - **Per Game** (default) — `PS4/Ghost of Tsushima - CUSA13323/Official PKG/…` with `Updates/` and `DLC/` inside; FPKG (and images) get their own kind folder inside the same game folder.
  - **By Kind** — `PS4/Official PKG/<Game>/…`, `PS4/FPKG/<Game>/…`, `PS5/exFAT/<Game>/…`, `PS3/ISO/<Game>/…` (with `Updates/` / `DLC/` inside each game).
  - **By Type** — `PS4/Games/Official PKG/` and `Games/FPKG/` flat, `PS4/Updates/<Kind>/` flat, `PS4/DLC/<Kind>/<Game>/`.
  - **A-Z Shelf** — letter folders between console and game: `PS4/G/<Game>/<Kind>/…`.
  - **Flat by Console** — only `Console/Kind/` folders, every file flat in its bucket.
  - **Custom Pattern** — write your own folder pattern with tokens `{console} {kind} {format} {type} {game} {letter} {region} {title} {tid}` (examples: `{console}/{type}/{kind}`, `{console}/{region}/{kind}/{game}`, `{console}/{game}/{type}/{kind}`).
- **Official PKG and FPKG are always separated** — every preset and every custom pattern carries the mandatory `{kind}` bucket (`Official PKG`, `FPKG`, `ISO`, `exFAT`, `FFPFSC`, `FFPKG`, `App Folder`). A custom pattern without `{kind}` is rejected with a clear error, so a retail package can never be mixed with an FPKG. This applies to all consoles and to base, updates and DLC.
- **Editable library folder** — the top-level folder under each source drive root is no longer hard-coded to `Game Library`; type any folder name in the Organize dialog. Revert cleans up empty folders inside that run's recorded library tree (never a drive root).
- **New Organize dialog** — six preset cards with mini folder trees, live destination preview, kind tags on every item (`Official PKG`, `FPKG`, `ISO`, …), token buttons + clickable examples for Custom Pattern, and stale-preview protection (Organize is disabled while the plan is being recalculated).
- **Migration** — old saved `split` / `per_game` settings migrate to **Per Game**; old revert logs keep working (revert is path-based).

## What's new in v1.2.1

- **Fix official names handles ANY renamed part** — not only `_0`. If a middle/last part of an official split set was renamed by hand (e.g. `…-A022526300_4.pkg` instead of `…-A0225-V0100_4.pkg`), the fixer detects the stray part against the official set in the same folder and restores its original name (works for several corrupted parts at once; copy suffixes like `…_4 - Copy.pkg` are cleaned too). Ambiguous cases are reported and left untouched; every rename is logged and reversible.
- **Archive health is now actionable** — every problem row shows the full path, click a row to jump to that title in the library, **Folder** reveals it in Explorer, and broken split sets with a renamed part get a **Fix name** button (plus **Fix all names (N)** in the footer) right inside the dialog, powered by the same safe, logged renamer.
- **ISO support** — PS3 disc `.iso` images (ISO9660 + `PS3_GAME/PARAM.SFO`) are scanned and shown with the PKG Viewer orange ISO icon/colour (`#d88243`), details panel and PDF colour.
- **Sample files for every supported format** — see [`samples/`](samples/README.md): PS4 PKG, 3-part split PKG, exFAT, FFPFSC (PFS), PS3 disc ISO, PS5 app folder and an FFPKG placeholder. Scan the `samples` folder to check recognition (expected: 7 titles).

## What's new in v1.2.0

- **Shared signature with PKG Viewer** — the same format icons (PKG, EXF, PFS, FPK + APP for app folders) and the same colour language everywhere: FPKG blue `#4f8ef7`, official green, teal exFAT, amber FFPFSC, purple FFPKG, type pills (green base / blue update / orange DLC) and console colours — covers, list view, filters, details panel, chips and PDF export.
- **Tools right up front** — a **Tools ▾** menu in the top bar (Organize, Batch rename, Fix official names, Rename, Revert last organize, Revert renames, Archive health), an **Organize** button directly in the details panel, and a **right-click menu** on every card/row (pick, favourite, organize, rename, fix official, open folder, copy path/info).
- **Organize, seriously safe** — a full **dry-run preview** before anything moves (drive → exact folder tree → every title, with a "Show every file move" toggle), conflict detection (target exists, two items mapping to the same file, missing split part, other drive, blocked nested folders), **write-ahead log** saved before the first move, verified same-drive renames (size checked), **atomic per-title rollback** if any part fails, never overwrites, and a one-click **Revert organize** browser listing every saved log.
- **Crash-safe renames** — single rename, batch rename and Fix official names write their revert log *before* touching files, verify each rename, roll back half-moved split sets, and stay available under **Revert renames** even after a restart.
- **Archive that stays put** — the last scanned library is auto-saved and restored on launch; **Sync** re-scans the remembered sources and reports what changed on disk (added, removed, moved/renamed, changed size or version), remapping picks and favourites.
- **Favorites ★** (sidebar filter, star in details, gold star on cards/rows), **Archive health** (missing files, broken split sets, duplicate titles — same Title ID, type, version, size and Content ID) and the **Revert log browser**.

## What's new in v1.1.0

**A brand-new interface** — the old Tk window is replaced by a modern, dark, CLZ-inspired UI rendered in a native Edge WebView2 window (HTML/CSS/JS front-end, Python backend). The classic window is still available with `--classic`.

- **Cover wall and compact list** views, switchable from the top bar
- **Details panel** with cover, Title ID, version, region, platform, size, dates, signature, Content ID, file name and folder — with one-click copy
- **Sidebar filters** with counts: console (PS5 / PS4 / PS3), type (base / update / DLC), format, drive and Farsi-subtitle titles
- **Instant search** across title, Title ID, region, path, version and file name
- **Sort**: Title A–Z, largest first, newest added, recently modified
- **Picks**: tick titles for export (or press <kbd>Space</kbd>); exports follow your pick order and fall back picked → selected → visible
- **Export PDF** with a live preview picker: Dark / Light theme × List / Grid / Covers-wall layout, plus TXT and Copy
- **Library snapshots** (`.gamelibrary`): save the scanned collection with covers and reopen it later without the drives attached
- **Library tools** in one place: Rename, Batch rename with live preview, Fix official names, Organize into folders, Undo and Revert from logs
- New **archive-drawer app icon**

**Scanning fixes**

- **Multi-part PKGs are merged**: `Game_0.pkg`, `Game_1.pkg`, … now appear as one title with the summed size, a `SPLIT ×N` chip and a `N PARTS` badge; renames and Organize move all parts together
- **Dev / build folders are skipped automatically**: `node_modules`, `.git`, `build`, `dist`, `obj`, `__pycache__`, venvs, IDE folders, `OpenCode`, `GitHub`, hidden folders, Windows/system folders, junctions and symlinks — a drive scan no longer drowns in build outputs
- **Program Files–safe cache & logs**: cache, settings and logs live in `%LOCALAPPDATA%\Loopayeh\GameLibrary\` (previously the cache tried to write next to the installed exe and never persisted)
- **Live scan progress + Cancel** while discovering folders and reading package info (scans up to 6 folder levels deep)
- Faster scanning: parallel parsing, lightweight cache keys, `os.scandir` traversal

## Usage

Get `GameLibrary.exe` from Releases — no Python needed, just run it. To run from source you need Python 3.12+, Pillow, `reportlab==4.2.5`, `pywebview` (with pythonnet) and [PKG Viewer](https://github.com/Loopayeh/pkg-viewer) next to this repo for the parser:

```bat
GameLibrary.bat
```

`GameLibrary.bat` starts the new web UI; `python gamelibrary_app.py --classic` opens the classic Tk window.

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

Double-clicking a card or row also opens its folder.

### CLI examples

The scripting interface is unchanged (`GameLibrary.exe --scan …` works with the new build):

```bat
GameLibrary.exe --scan D:\Games game-library.pdf
GameLibrary.exe --scan ALL --depth=2 --theme=dark --console=ps5 list.pdf
GameLibrary.exe --scan D:\Games --save-lib=my-games.gamelibrary
GameLibrary.exe --scan . --lib=my-games.gamelibrary --hide-dlc shop-list.pdf
GameLibrary.exe --scan D:\Games --organize --organize-mode=per_game
GameLibrary.exe --scan D:\Games --organize --organize-mode=custom --organize-pattern="{console}/{kind}/{game}"
```

### Where data lives

- Snapshots: wherever you save them (`.gamelibrary` files, JSON with embedded covers)
- Settings: `%LOCALAPPDATA%\Loopayeh\GameLibrary\settings.json` (includes favourites and the remembered scan sources)
- Auto-saved last library (restored on launch): `%LOCALAPPDATA%\Loopayeh\GameLibrary\last-library.gamelibrary`
- Scan cache: `%LOCALAPPDATA%\Loopayeh\GameLibrary\cache\`
- Rename / organize / revert logs: `%LOCALAPPDATA%\Loopayeh\GameLibrary\logs\`
- Shared format icons: `web/icons/` (PKG / EXF / PFS / FPK from PKG Viewer + APP for app folders)

Write `Farsi` anywhere in a game's file or folder name and it gets an `FA` chip and its own **Farsi subtitle only** filter (also exported with `[FA]` in TXT lists).

## Support

If you enjoy what I build and want to support my work, you can donate. Every bit of support means a lot. 💙

USDT (BEP-20): `0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50`

<a href="https://coffeebede.com/loopayeh" target="_blank" rel="noopener"><img src="https://coffeebede.com/banner.svg?u=loopayeh" width="468" height="100" alt="برام یه قهوه بخر" /></a>

[☕ برام یه قهوه بخر — coffeebede.com/loopayeh](https://coffeebede.com/loopayeh)
*(🇮🇷 برای ایران — حمایت تومانی)*
