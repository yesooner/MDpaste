# MDPASTE Portable v0.1.20

## Package names

- `MDPASTE-portable-v0.1.20.zip`: portable package. Extract and start `MdPaste-portable-launcher.exe`. This ZIP includes `MdPaste.exe`.
- `MDPASTE-Setup-v0.1.20.exe`: optional Windows installer built with Inno Setup. The installer also includes `MdPaste.exe`.

## Changes since v0.1.10

- Remove stale tray icons on shutdown and restore the icon after Explorer restarts.
- Preserve code indentation, limit copied HTML to the selected fragment and avoid overwriting newer clipboard contents.
- Protect existing configuration and improve Office paste error handling.
- Report `0.1.20` in the application and portable launcher. Update checks use this repository's GitHub Releases API.

## Earlier fixes retained

- Preserve original TeX annotations through HTML cleanup, Pandoc conversion, and Markdown normalization. Fractions, subscripts, braces, aligned formulas, matrices, and Chinese labels retain their original source.
- Fix the matrix normalizer that removed a backslash when a row break was immediately followed by a TeX command.
- Repair known malformed fractions such as `\frac_12` and `\frac{{numerator}{denominator}}` when only Markdown is available.
- Collapse duplicated display-math wrappers without merging adjacent formulas.
- Protect vertical bars inside table formulas from creating extra Markdown columns.
- Fix fenced-code cleanup that consumed the first code line, including Python imports and single-line code blocks.
- Keep the existing portable launcher and Office conversion behavior; internal math-protection markers stay within the Markdown workflow.

## Validation

- Unit tests and integration tests passed with the bundled Pandoc and the actual EXE preprocessors.
- The version tests cover upgrades from earlier builds, repeated patching, and update prompts for older clients.

## Known Limitations

Original TeX preservation requires a source annotation in the copied HTML. When the clipboard contains only already-damaged text, automatic repairs cover known unambiguous patterns; missing matrix rows or arbitrary brace placement cannot always be reconstructed reliably.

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

- Patch fixes: `0.1.7.1`, `0.1.8`, `0.1.10`, `0.1.20`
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
- Portable release version: `v0.1.20`
- Upstream corresponding source: <https://github.com/RICHQAQ/PasteMD/tree/v0.1.6.8>
- License: AGPL-3.0. The release keeps `LICENSE`, `NOTICE.md`, and `SOURCE.md`.
