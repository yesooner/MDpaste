# Changelog

## [v0.1.20] - 2026-12-27

- Preserve TeX and code-block contents, including Python imports, indentation and internal blank lines.
- Keep new clipboard content safe during conversion and limit HTML processing to the selected fragment.
- Clean up the tray icon on exit and recover it after Explorer restarts.
- Protect existing configuration and improve Office paste error handling.
- Align the app, Windows launcher and packaging defaults at 0.1.20. Existing 0.1.10 builds can be patched directly.

## [v0.1.10] - 2026-10-13

### Fixed

- Preserve original TeX through HTML cleanup, Pandoc, and Markdown normalization.
- Keep matrix and aligned-formula row breaks followed by LaTeX commands.
- Repair known malformed fractions and duplicate display delimiters.
- Keep formula vertical bars from splitting Markdown table cells.
- Retain the first code line when cleaning fenced-code language attributes.
- Detect updates from this project's GitHub Releases and synchronize the embedded version.

### Validation

- Verified the actual executable preprocessors with bundled Pandoc.
- Verified 562 reported formulas retain their original TeX during HTML-to-Markdown conversion.

### Known Limitations

- Recovering arbitrary structural damage without original TeX annotations remains ambiguous.

## [v0.1.9]

- Prefer semantic clipboard HTML for copied formulas, recover bare display/inline LaTeX, protect code blocks, and link the tray About action to this repository.
