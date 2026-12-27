# Corresponding Source

MDPASTE Portable release `v0.1.20` redistributes upstream PasteMD `v0.1.6.8`.

The source published in this repository covers the visible modifications in this redistribution: modified upstream resource files, portable launcher scripts, configuration rewrite script, startup helper, packaging script, and documentation changes added for the portable release.

`v0.1.20` patches the bundled PyInstaller executable to preserve original TeX annotations throughout HTML-to-Markdown conversion, retain matrix row breaks, repair known malformed fractions and duplicated math delimiters, preserve code-block first lines, and check updates against this project's GitHub Releases. The corresponding modified Python functions are published in `tools/patch_release_exe.py`; end-to-end regression tests are in `tests/test_math_conversion_integration.py`.

Upstream corresponding source:

- Repository: https://github.com/RICHQAQ/PasteMD
- Tag: https://github.com/RICHQAQ/PasteMD/tree/v0.1.6.8
- Commit: `84b2cea1f291d910d4cf2d0a1fbc829f6bfec524`
- License: AGPL-3.0

Packaging source in this repository:

- `assets/icons/*`
- `pastemd/i18n/locales/*`
- `MdPaste-portable-launcher.exe`
- `MDPASTE.cmd`
- `MdPaste-portable.cmd`
- `portable-config.ps1`
- `switch-startup.cmd`
- `build-release.ps1`
- `tools/patch_release_exe.py`
- `tools/runtime_repairs.py`
- `tools/tray_lifecycle.py`
- `pastemd/utils/markdown_regions.py`
- `pastemd/utils/clipboard_guard.py`
- `tools/MdPastePortableLauncher.cs`
- `tools/build_portable_launcher.ps1`

Detailed modifications from upstream are listed in `MODIFICATIONS.md`. The comparison against upstream `v0.1.6.8` is summarized in `UPSTREAM_COMPARISON.md`.

The release ZIP includes bundled third-party runtime files. Their license files are kept in place where provided by the upstream package, including Pandoc files under `_internal\pandoc\`.
