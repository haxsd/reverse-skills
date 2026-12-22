# Wrapper: registry tool check (shared implementation: check_tools.py)
[CmdletBinding()]
param(
  [string]$Skill = "",
  [switch]$Json
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
if (-not $here) { $here = Split-Path -Parent $MyInvocation.MyCommand.Path }

$pyPath = $null
foreach ($name in @('python3', 'python')) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if (-not $cmd) { continue }
  try {
    & $cmd.Source -c "import sys" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
      $pyPath = $cmd.Source
      break
    }
  } catch {
    continue
  }
}
if (-not $pyPath) {
  Write-Error "python3/python required (no working interpreter found in PATH)"
  exit 2
}

$script = Join-Path $here 'check_tools.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
  Write-Error "missing shared checker: $script"
  exit 2
}

$argv = @()
if ($Skill) { $argv += @('--skill', $Skill) }
if ($Json) { $argv += '--json' }

& $pyPath $script @argv
exit $LASTEXITCODE
