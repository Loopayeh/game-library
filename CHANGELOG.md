# Changelog

All notable changes to Game Library.

## v1.0.0 — 2026-12-29

Initial release.

- **Browse your collection** — cover wall and compact list views with a details panel showing cover, Title ID, version, region, platform, size, dates, signature, Content ID, file name and folder.
- **Filters & search** — filter by console (PS5 / PS4 / PS3), type (base / update / DLC), format, drive, favourites and Farsi-subtitle titles; instant search and sorting.
- **Picks & export** — pick titles for export; PDF export with live preview (dark / light, list / grid / covers wall), TXT export and clipboard copy.
- **Archive health & repair** — detects missing files, broken split PKG sets (including numbering gaps) and duplicates; jump to a title, reveal its folder or fix renamed split parts right in the dialog.
- **Safe library tools** — Rename, Batch rename with live preview, Fix official names, Organize into folders, Undo and Revert from logs.
- **Organize presets** — Per Game, By Kind, By Type, A-Z Shelf, Flat by Console and Custom Pattern. Official PKG and FPKG are always kept separated; preview every move before anything touches disk.
- **Format support** — PS3 / PS4 / PS5 `.pkg` packages (official, FPKG and split sets), PS3 disc `.iso`, `.exfat`, `.ffpfsc`, `.ffpkg` images and app folders. Demo files for every format are in `samples/`.
- **Library workflow** — multi-part PKGs are merged into one title, snapshots (`.gamelibrary`) can be saved and reopened without the drives attached, Sync reports what changed on disk, and the last scanned library is restored on launch.
- **Windows builds** — per-user Setup (no admin) and a portable single-file build.
- **Update check** — checks GitHub Releases on startup (can be toggled in About) and on demand.
