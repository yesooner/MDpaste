param(
  [Parameter(Mandatory = $true)]
  [string]$HomeDir
)

$ErrorActionPreference = "Stop"

$homePath = [System.IO.Path]::GetFullPath($HomeDir)
$portableRoaming = Join-Path $homePath "portable-data\Roaming"
$portableLocal = Join-Path $homePath "portable-data\Local"
$configDir = Join-Path $portableRoaming "PasteMD"
$cacheDir = Join-Path $homePath "cache"
$pandocPath = Join-Path $homePath "_internal\pandoc\pandoc.exe"

if (-not (Test-Path -LiteralPath $pandocPath)) {
  throw "Bundled Pandoc was not found: $pandocPath"
}

New-Item -ItemType Directory -Force -Path $configDir, $portableLocal, $cacheDir | Out-Null

function Set-JsonProperty {
  param(
    [Parameter(Mandatory = $true)]$Object,
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)]$Value
  )

  $Object | Add-Member -Force -MemberType NoteProperty -Name $Name -Value $Value
}

$configPath = Join-Path $configDir "config.json"
$markerPath = Join-Path $configDir ".portable-home"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false, $true)
$configEncoding = $utf8NoBom
if (Test-Path -LiteralPath $configPath) {
  $existing = $utf8NoBom.GetString([System.IO.File]::ReadAllBytes($configPath))
  if ($existing.Length -gt 0 -and $existing[0] -eq [char]0xFEFF) {
    $configEncoding = New-Object System.Text.UTF8Encoding($true, $true)
    $existing = $existing.Substring(1)
  }
  if (-not $existing.TrimStart().StartsWith('{')) {
    throw "Invalid config.json. The original file was left unchanged."
  }
  $config = ConvertFrom-Json -InputObject $existing
} else {
  $config = [pscustomobject]@{}
}

# Always rewrite paths to match current home directory.
# PasteMD stores absolute paths in config.json, so the portable launcher
# refreshes them on every start after the folder is moved.
$pandocAbsPath = Join-Path $homePath "_internal\pandoc\pandoc.exe"
$cacheAbsPath = Join-Path $homePath "cache"

Set-JsonProperty $config "pandoc_path" $pandocAbsPath
Set-JsonProperty $config "save_dir" $cacheAbsPath
Set-JsonProperty $config "auto_start" $false
Set-JsonProperty $config "notify" $false
Set-JsonProperty $config "startup_notify" $false

# Set default hotkey if not present
if (-not $config.PSObject.Properties["hotkey"]) {
  Set-JsonProperty $config "hotkey" "<ctrl>+<alt>+b"
}

# Set latex defaults only for old configs that do not have these keys yet.
# Do not overwrite user choices here; disabling these can be necessary when
# Markdown preprocessing is too slow for large AI/chat clipboard payloads.
if (-not $config.PSObject.Properties["enable_latex_replacements"]) {
  Set-JsonProperty $config "enable_latex_replacements" $true
}
if (-not $config.PSObject.Properties["fix_single_dollar_block"]) {
  Set-JsonProperty $config "fix_single_dollar_block" $true
}
if (-not $config.PSObject.Properties["convert_standard_latex_delimiters"]) {
  Set-JsonProperty $config "convert_standard_latex_delimiters" $true
}

$json = $config | ConvertTo-Json -Depth 100
$pending = "$configPath.pending"
for ($i = 1; Test-Path -LiteralPath $pending; $i++) {
  $pending = "$configPath.pending-$i"
}
$stream = [System.IO.File]::Open($pending, 'CreateNew', 'Write', 'None')
try {
  try {
    $bytes = $configEncoding.GetPreamble() + $configEncoding.GetBytes($json)
    $stream.Write($bytes, 0, $bytes.Length)
    $stream.Flush($true)
  } finally {
    $stream.Dispose()
  }
  if ([System.IO.File]::Exists($configPath)) {
    [System.IO.File]::Replace($pending, $configPath, [NullString]::Value)
  } else {
    [System.IO.File]::Move($pending, $configPath)
  }
  $pending = $null
} finally {
  if ($pending) { [System.IO.File]::Delete($pending) }
}
[System.IO.File]::WriteAllText($markerPath, $homePath, $utf8NoBom)

Write-Host "[OK] PasteMD portable config updated for: $homePath"
