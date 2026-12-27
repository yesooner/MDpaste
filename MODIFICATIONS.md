# Modifications from Upstream PasteMD

This repository redistributes upstream PasteMD `v0.1.6.8` as MDPASTE Portable `v0.1.20`.

The release package includes the upstream application binary:

- `MdPaste.exe` is redistributed as part of the portable release package.
- The bundled runtime under `_internal\` is redistributed as part of the portable release package.

The changes published in this repository include both portable packaging changes and modified upstream resource files that were visible in the packaged runtime.

`v0.1.20` includes a PyInstaller archive patch applied to `MdPaste.exe`. The corresponding patch script is committed as `tools/patch_release_exe.py`.

## Modified Upstream Resource Files

These files are committed using the same relative paths as the upstream PasteMD project:

### `pastemd\i18n\locales\en-US.json`

Modified from upstream `v0.1.6.8`.

### `pastemd\i18n\locales\ja-JP.json`

Modified from upstream `v0.1.6.8`.

### `pastemd\i18n\locales\zh-CN.json`

Modified from upstream `v0.1.6.8`.

### `assets\icons\logo.ico`

Modified from upstream `v0.1.6.8`.

### `assets\icons\logo.png`

Modified from upstream `v0.1.6.8`.

### `assets\icons\logo_white.png`

Modified from upstream `v0.1.6.8`.

### `assets\icons\logoTemplate.png`

Modified from upstream `v0.1.6.8`.

### `assets\icons\logo_toast.png`

New icon file present in the distributed runtime package. This file is not present in upstream `v0.1.6.8`.

## Unchanged Visible Upstream Resource Files

These visible files were compared and matched upstream `v0.1.6.8`:

- `pastemd\lua\keep-latex-math.lua`
- `pastemd\lua\latex-replacements.lua`

## Added Files

### `MdPaste-portable-launcher.exe`

User-facing no-console launcher. Users double-click this file instead of `MdPaste.exe` or `MDPASTE.cmd`.

It performs the portable environment setup directly, exits when the same `MdPaste.exe` is already running, and starts the app without creating a command prompt window.

### `MDPASTE.cmd`

Compatibility fallback launcher.

It delegates to `MdPaste-portable-launcher.exe` when that native launcher is present. If the native launcher is missing, it falls back to the script-based portable startup path.

### `MdPaste-portable.cmd`

Portable startup script.

It performs these changes compared with directly launching upstream `MdPaste.exe`:

- Sets `MDPASTE_HOME` to the current folder.
- Changes the working directory to `MDPASTE_HOME`.
- Redirects `APPDATA` to `portable-data\Roaming`.
- Redirects `LOCALAPPDATA` to `portable-data\Local`.
- Adds the app folder, `_internal`, and `_internal\pandoc` to `PATH`.
- Creates missing `portable-data` and `cache` folders.
- Checks that `MdPaste.exe` exists.
- Checks that bundled Pandoc exists at `_internal\pandoc\pandoc.exe`.
- Runs `portable-config.ps1` before launching the upstream app when the native launcher is not available.

### `portable-config.ps1`

Portable configuration rewrite script.

It creates or updates:

- `portable-data\Roaming\PasteMD\config.json`
- `portable-data\Local`
- `cache`

It rewrites these PasteMD configuration values on every start:

- `pandoc_path`: absolute path to the bundled Pandoc under the current folder.
- `save_dir`: absolute path to the current folder's `cache`.
- `auto_start`: `false`, because portable startup is managed separately.
- default `hotkey`: `<ctrl>+<alt>+b`, only when missing.
- LaTeX compatibility options:
  - `enable_latex_replacements`
  - `fix_single_dollar_block`
  - `convert_standard_latex_delimiters`

This makes the package portable after it is moved to a different Windows computer or extracted to a different folder.

### `switch-startup.cmd`

Windows login startup helper.

It creates or removes a Windows scheduled task named `PasteMD-Portable`, pointing to the current folder's `MdPaste-portable-launcher.exe`.

If the folder is moved, users should run this script again to refresh the scheduled task path.

### `build-release.ps1`

Release packaging script.

It creates `dist\MDPASTE-portable-v0.1.20.zip` from:

- upstream binary/runtime files: `MdPaste.exe`, `_internal`
- native launcher: `MdPaste-portable-launcher.exe`
- portable launcher/config scripts
- documentation and license/source notice files

It intentionally does not include local runtime state such as `portable-data` config/log files.

### `build-installer.ps1`

Builds the optional Windows installer using Inno Setup.

It checks required runtime inputs, locates `ISCC.exe`, and produces `dist\MDPASTE-Setup-v0.1.20.exe`.

### `installer.iss`

Inno Setup project file for the optional installer.

It installs the bundled runtime, launcher scripts, documentation, and creates Start Menu shortcuts. Optional tasks create a desktop shortcut and a user startup shortcut.

### `tools\patch_release_exe.py`

Patch script for the bundled PyInstaller executable. On Windows the patch environment needs `pywin32` to write the version resource on a temporary copy of the bootloader before reattaching the archive. This is not an end-user dependency.

It updates the embedded Python archive in `MdPaste.exe` to:

- prefer clipboard HTML when ChatGPT fragment-copy HTML contains code blocks but plaintext has no Markdown fence;
- prefer clipboard HTML whenever it contains KaTeX, MathJax, or MathML semantics, preventing rendered formulas from being damaged by Markdown plaintext parsing;
- extract original TeX annotations before HTML cleanup, preserve them through the Markdown conversion workflow, and restore them after Markdown normalization;
- preserve matrix row breaks followed immediately by commands such as `\nu` or `\mathbf`;
- repair known malformed fraction arguments, duplicate display-math wrappers, and vertical bars inside table formulas;
- restrict Pandoc fence-info cleanup to one line so the first code line is retained;
- check updates against `yesooner/MDpaste` Releases and synchronize the embedded application version;
- restore multiline bare LaTeX as display math before Markdown parsing when clipboard delimiters are missing;
- keep blank-line-separated display-math fragments together and recover parenthesized bare inline formulas;
- protect fenced code blocks, indented code blocks, and inline code from LaTeX/formula rewrites;
- keep normal body formula conversion enabled;
- point the tray menu's About item to `https://github.com/yesooner/MDpaste`.

### `tools\tray_lifecycle.py` (local patch)

Keep this file beside `patch_release_exe.py` when applying the patch. It is embedded in the EXE; users do not need a separate Python process.

The Windows tray uses a persistent, executable-path-specific icon identity in `portable-data\Local\PasteMD\tray-icon.txt`. Display changes update the existing icon, and taskbar recreation can restore a missing one. Shutdown removes the icon before releasing the single-instance lock. A forced termination bypasses cleanup, so the next launch also removes a stale registration for the same identity. This does not reset Explorer or touch other applications' icons.

### Reliability fixes in v0.1.20

- `pastemd/utils/markdown_regions.py` shares code boundaries between HTML conversion, TeX repair and layout. It preserves CodeMirror rows, code examples and internal whitespace, and fixes leading blank lines across languages and fence styles.
- `pastemd/utils/clipboard_guard.py` restricts CF_HTML to the selected fragment and guards temporary writes, paste and restoration against newer clipboard contents. Plain-text logs no longer contain a clipboard preview. Existing logs are not modified.
- `tools/runtime_repairs.py` supplies the Windows input layout, configuration safeguards and Office workflow replacements. Failed WPS insertion no longer tries to terminate other processes. PowerPoint and OneNote restore TeX before MathML conversion.
- Both portable startup paths protect invalid configuration data. The executable patcher now stages its output, checks the target again and retains a backup before replacing it.

Keep both Python helpers under `pastemd/utils/`, and `runtime_repairs.py` and `tray_lifecycle.py` next to the patcher. Use a matching Python 3.13 interpreter for this executable. Run `-m unittest discover -s tests` before patching and repeat with `MDPASTE_TEST_EMBEDDED_ONLY=1` afterwards. The latter mode loads patched conversion and Windows code from the EXE. Clipboard and keystroke tests use test doubles; the document tests use bundled Pandoc and in-memory output, not user documents.

## Documentation and Compliance Files

These files were added or rewritten for redistribution:

- `README.md`
- `README.txt`
- `RELEASE_NOTES.md`
- `GITHUB_UPLOAD_STEPS.md`
- `NOTICE.md`
- `SOURCE.md`
- `LICENSE`
- `.gitignore`
- `.gitattributes`
- `tools/MdPastePortableLauncher.cs`
- `tools/build_portable_launcher.ps1`

They document:

- first-run usage
- portable path handling
- Pandoc dependency
- version maintenance rules
- AGPL-3.0 license status
- corresponding upstream source
- files changed by this portable packaging repository
- Codex-assisted authorship of the portable scripts and documentation

The upstream comparison table is kept in `UPSTREAM_COMPARISON.md`.

## Runtime Files Not Committed to Git

The following files are intentionally not committed to the Git repository:

- `MdPaste.exe`
- `_internal\`
- `portable-data\`
- `cache\`
- `dist\`

They are either upstream/bundled runtime files or local generated state. The complete runnable package is distributed through GitHub Release assets.
