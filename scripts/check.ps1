# Runs the checks CI runs, with CI's own commands, so a change that passes here passes there.
# scripts/check.sh is the same for sh (CI calls that one): keep the two in step.
#
#   powershell -File scripts\check.ps1 [-Full] [pickup] [backend] [web] [e2e]
#
# No group named runs them all. Without -Full only the static checks run (lint, format, types,
# the web build); -Full adds the pytest and Playwright suites. Stops at the first failing step
# and names it. mypy also runs as if on Linux (CI's platform), so a Windows-only API fails here
# too. Outside CI (no UV_NO_SYNC), uv runs with the dev extra so the tools are installed; e2e
# reads PW_CHROMIUM_PATH as Playwright does. The PICKUP check is the sh script, run by Git's sh.
param(
    [switch]$Full,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Groups
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

$known = @('pickup', 'backend', 'web', 'e2e')
foreach ($g in @($Groups)) {
    if ($known -notcontains $g) {
        Write-Host "Unknown argument: $g (use -Full, pickup, backend, web, e2e)"
        exit 2
    }
}
if (-not $Groups) { $Groups = $known }

$uv = if ($env:UV_NO_SYNC) { @('run') } else { @('run', '--extra', 'dev') }

# Invoke-Step <name> <dir> <exe> <args...>: runs it in <dir>; on failure says which step and exits.
function Invoke-Step([string]$Name, [string]$Dir, [string]$Exe, [string[]]$Arguments) {
    Write-Host "==> $Name"
    Push-Location -LiteralPath $Dir
    try { & $Exe @Arguments; $code = $LASTEXITCODE } finally { Pop-Location }
    if ($code -ne 0) {
        Write-Host "FAILED: $Name"
        exit 1
    }
}

foreach ($group in $Groups) {
    switch ($group) {
        'pickup' {
            $sh = Get-Command sh -ErrorAction SilentlyContinue
            if (-not $sh) {
                Write-Host "FAILED: PICKUP.md size and sections (needs sh, from Git for Windows)"
                exit 1
            }
            Invoke-Step 'PICKUP.md size and sections' '.' $sh.Source @('scripts/check-pickup.sh')
        }
        'backend' {
            Invoke-Step 'Ruff' '.' 'uv' ($uv + @('ruff', 'check', 'backend', 'tests'))
            Invoke-Step 'Black' '.' 'uv' ($uv + @('black', '--check', 'backend', 'tests'))
            Invoke-Step 'Mypy' '.' 'uv' ($uv + @('mypy', 'backend', 'tests'))
            Invoke-Step 'Mypy as on Linux (CI)' '.' 'uv' ($uv + @('mypy', '--platform', 'linux',
                    '--cache-dir', '.mypy_cache/linux', 'backend', 'tests'))
            if ($Full) { Invoke-Step 'Pytest' '.' 'uv' ($uv + @('pytest', '-p', 'no:cacheprovider')) }
        }
        'web' {
            Invoke-Step 'Web type check and build' 'web' 'npm' @('run', 'build')
        }
        'e2e' {
            Invoke-Step 'E2E type check' 'web' 'npm' @('run', 'typecheck:e2e')
            if ($Full) { Invoke-Step 'E2E suite' 'web' 'npm' @('run', 'test:e2e') }
        }
    }
}
Write-Host 'All checks passed.'
