# Game Library — sample files (every supported format)

Point Game Library at this folder (`Folder… → samples`) to see every supported
format recognised. Expected result when scanning this folder: **7 titles**.

| File | Format | Expected result in Game Library |
| --- | --- | --- |
| `Sample PS4 PKG.pkg` | `.pkg` (PS4 CNT metadata) | `Loopayeh Sample` · `LOOP00001` · PS4 · PKG · 2.6 KB · with cover |
| `Sample Split PKG_0.pkg` + `_1.pkg` + `_2.pkg` | multi-part `.pkg` | **one** title `Loopayeh Sample` · `LOOP00001` · PS4 · `SPLIT ×3` (199.2 KB, parts merged) |
| `Sample PS5 exFAT.exfat` | `.exfat` | `Loopayeh Sample` · `LOOP00001` · PS5 · 10.8 KB · with cover |
| `Sample PS5 FFPFSC.ffpfsc` | `.ffpfsc` (compressed PFS) | `Loopayeh Sample` · `LOOP00001` · PS5 · 524.3 KB · with cover |
| `Sample PS3 Disc.iso` | `.iso` (ISO9660 PS3 disc) | `Loopayeh Sample PS3 Disc` · `BLES99999` · PS3 · 81.9 KB · with cover (PARAM.SFO + ICON0.PNG inside the ISO) |
| `Sample PS5 App Folder\` | app folder (`sce_sys\param.json`) | `Sample App Folder` · `PPSA99999` · PS5 · 37.1 KB · with cover |
| `Sample PS5 FFPKG (placeholder).ffpkg` | `.ffpkg` (UFS2 image) | shown as a 12-byte item — **placeholder only**: a real `.ffpkg` is an encrypted UFS2 dump that cannot be synthesized (needs a real dump + pytsk3) |

Notes:
- The `.pkg` / `.exfat` / `.ffpfsc` samples are the same demo fixtures used by
  [PKG Viewer](https://github.com/Loopayeh/pkg-viewer) (`samples/` there) —
  tiny synthetic files whose embedded metadata is `Loopayeh Sample / LOOP00001`
  with the app logo as `icon0.png`.
- The `.iso` and the app folder are synthesized by `make_gl_samples.py`
  (ISO9660 builder + PSF/SFO writer) — no copyrighted game data is included.
- Everything is deterministic: delete and regenerate any time.

---

فایل‌های سمپل برای همهٔ فرمت‌های پشتیبانی‌شده (PKG تکی، PKG اسپلیت ۳ پارتی،
exFAT، FFPFSC، ISO دیسک PS3 و App Folder). با اسکن همین پوشه باید **۷ عنوان**
دیده شود؛ `FFPKG` فقط یک فایل نمونهٔ ۱۲ بایتی است چون ایمیج واقعی UFS2 قابل
ساخت نیست.
