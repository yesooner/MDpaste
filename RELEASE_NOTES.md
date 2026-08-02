# MDPASTE Portable v0.1.9

## Assets

- `MDPASTE-portable-v0.1.9.zip`: portable package. Extract and start `MdPaste-portable-launcher.exe`. This ZIP includes `MdPaste.exe`.
- `MDPASTE-Setup-v0.1.9.exe`: optional Windows installer built with Inno Setup. The installer also includes `MdPaste.exe`.

## What Changed

- Fixed ChatGPT formula copies whose plaintext representation lost LaTeX delimiters and turned `_` characters into Markdown emphasis.
- Clipboard HTML is now preferred whenever it contains KaTeX, MathJax, or MathML semantics.
- Multiline bare LaTeX is restored as display math before Markdown parsing when the clipboard has lost its delimiters.
- Blank lines inside a copied display formula no longer split it into separate formula and plaintext regions.
- Parenthesized inline formulas such as `((\sigma_1-\sigma_3)/2)` are restored with `$...$` delimiters.
- Changed the tray menu's About item to open <https://github.com/yesooner/MDpaste>.
- Kept the existing fenced-code, inline-code, and portable-launcher compatibility fixes.

## Compatibility Fixes Kept

- ChatGPT web fragment copy prefers clipboard HTML when plaintext content has already lost Markdown fences.
- Semantic formulas use clipboard HTML even when the damaged plaintext does not look fragmented.
- Bare multiline formulas are protected from Markdown emphasis parsing when semantic HTML is unavailable.
- Bare parenthesized inline formulas are protected without changing explanatory prose or code blocks.
- Fenced code blocks, indented code blocks, and inline code are protected from LaTeX/formula rewrites.
- Normal body formula conversion remains enabled for copied Markdown and web fragments.
- `tools/patch_release_exe.py` remains the corresponding patch script used to update the bundled PyInstaller executable.

## Portability Check

- Startup still derives the app home from `MdPaste-portable-launcher.exe`; no local machine path is required.
- `portable-config.ps1` rewrites `pandoc_path` and `save_dir` from the current folder on every start.
- Runtime state remains under `portable-data` and `cache`, so the extracted folder can be copied to another Windows computer.

## Versioning

This project should use SemVer-style release names going forward:

- Patch fixes: `0.1.7.1`, `0.1.8`, `0.1.9`
- New compatible features: `0.2.0`
- Stable public release: `1.0.0`

## User Notes

- First run: extract the ZIP, then double-click `MdPaste-portable-launcher.exe`.
- Do not run `MdPaste.exe` directly.
- The portable launcher rewrites `pandoc_path` and `save_dir` for the current computer on every start without opening a command prompt.
- Bundled Pandoc is required and included under `_internal\pandoc\pandoc.exe`.
- Local user config/log/cache files are not included in the clean release package.
- If startup on login is enabled and the folder is moved, run `switch-startup.cmd` again.

## Purpose

MDPASTE converts copied Markdown, including AI chat answers, into formatted paste output for Word/WPS/Office and other supported applications.

## License and Source

- Upstream project: <https://github.com/RICHQAQ/PasteMD>
- Portable release version: `v0.1.9`
- Upstream corresponding source: <https://github.com/RICHQAQ/PasteMD/tree/v0.1.6.8>
- License: AGPL-3.0. The release keeps `LICENSE`, `NOTICE.md`, and `SOURCE.md`.
