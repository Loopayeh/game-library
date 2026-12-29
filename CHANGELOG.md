# Changelog

All notable changes to Game Library.

## v1.3.1 — 2026-12-29

- **Archive health catches split-set numbering gaps** — if a part of a split PKG was renamed or lost (e.g. `…_4.pkg` → `…-A022526300_4.pkg`), scan skips the stray lone part and the remaining parts (`_0.._3`, `_5.._N`) used to look complete. Health now checks the part indices, reports the missing expected part (`…_4.pkg`), counts the set as broken (`N of M parts present · numbering gap`) and offers **Fix name(s)** right in the dialog when a renamed stray part can be matched to the official set.
- **Folder build + per-user Setup** — Setup installs the fast folder build (`GameLibrary.exe` + `_internal`) to `%LOCALAPPDATA%\Programs\Loopayeh\Game Library` without admin. A portable folder zip and a portable single-file exe are also produced.
- **Check for updates on startup** — the app checks GitHub Releases shortly after launch and shows the update dialog when a newer release is available. Toggle **Check for updates on startup** in **About**.
- **Refreshed format icons** — new crisp **APP** icon matching the PKG / ISO / EXF / PFS / FPK icon set; sidebar FORMAT labels stay neutral white and the format colours live in the icons.

## v1.3.0

- **New shared theme — Graphite** (same palette as PKG Sender 1.3.0): neutral matte charcoal surfaces (`#18181b` / `#1e1e21` / `#27272a`), soft silver chrome (`#ececef` primary buttons with dark ink), hairline white borders and no blue/purple gradients. Semantic colors are restrained to muted silver, soft green `#4fd1a1`, amber `#e5b25c`, terracotta `#d97854` and soft red `#f87171`; format badges keep their muted PKG Viewer hues.
- **Theme tokens** live at the top of `web/app.css` (`:root`), so the whole UI — topbar, sidebar, cards, details, modals, organize dialog, health and status bar — follows the Graphite palette.

## v1.2.2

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

## v1.2.1

- **Fix official names handles ANY renamed part** — not only `_0`. If a middle/last part of an official split set was renamed by hand (e.g. `…-A022526300_4.pkg` instead of `…-A0225-V0100_4.pkg`), the fixer detects the stray part against the official set in the same folder and restores its original name (works for several corrupted parts at once; copy suffixes like `…_4 - Copy.pkg` are cleaned too). Ambiguous cases are reported and left untouched; every rename is logged and reversible.
- **Archive health is now actionable** — every problem row shows the full path, click a row to jump to that title in the library, **Folder** reveals it in Explorer, and broken split sets with a renamed part get a **Fix name** button (plus **Fix all names (N)** in the footer) right inside the dialog, powered by the same safe, logged renamer.
- **ISO support** — PS3 disc `.iso` images (ISO9660 + `PS3_GAME/PARAM.SFO`) are scanned and shown with the PKG Viewer orange ISO icon/colour (`#d88243`), details panel and PDF colour.
- **Sample files for every supported format** — see [`samples/`](samples/README.md): PS4 PKG, 3-part split PKG, exFAT, FFPFSC (PFS), PS3 disc ISO, PS5 app folder and an FFPKG placeholder. Scan the `samples` folder to check recognition (expected: 7 titles).

## v1.2.0

- **Shared signature with PKG Viewer** — the same format icons (PKG, EXF, PFS, FPK + APP for app folders) and the same colour language everywhere: FPKG blue `#4f8ef7`, official green, teal exFAT, amber FFPFSC, purple FFPKG, type pills (green base / blue update / orange DLC) and console colours — covers, list view, filters, details panel, chips and PDF export.
- **Tools right up front** — a **Tools ▾** menu in the top bar (Organize, Batch rename, Fix official names, Rename, Revert last organize, Revert renames, Archive health), an **Organize** button directly in the details panel, and a **right-click menu** on every card/row (pick, favourite, organize, rename, fix official, open folder, copy path/info).
- **Organize, seriously safe** — a full **dry-run preview** before anything moves (drive → exact folder tree → every title, with a "Show every file move" toggle), conflict detection (target exists, two items mapping to the same file, missing split part, other drive, blocked nested folders), **write-ahead log** saved before the first move, verified same-drive renames (size checked), **atomic per-title rollback** if any part fails, never overwrites, and a one-click **Revert organize** browser listing every saved log.
- **Crash-safe renames** — single rename, batch rename and Fix official names write their revert log *before* touching files, verify each rename, roll back half-moved split sets, and stay available under **Revert renames** even after a restart.
- **Archive that stays put** — the last scanned library is auto-saved and restored on launch; **Sync** re-scans the remembered sources and reports what changed on disk (added, removed, moved/renamed, changed size or version), remapping picks and favourites.
- **Favorites ★** (sidebar filter, star in details, gold star on cards/rows), **Archive health** (missing files, broken split sets, duplicate titles — same Title ID, type, version, size and Content ID) and the **Revert log browser**.

## v1.1.0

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

## v1.0.5

- **Organize by drive layout**, DLC detection, scan depth 6, official files never renamed + Fix official names, dump fallback.
- **LIH / backport signatures**, Content ID + filename DLC evidence, Title ID regex fixes, unified engine.
- Installer updates.

## v1.0.0

- First release: scan folders/drives, pick and reorder titles, export a customer PDF.
