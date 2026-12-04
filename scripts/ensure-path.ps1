# Keeps one user PATH entry pointing at this checkout's .venv\Scripts, so `featherfoley` runs
# from any folder (ADR 0025). Called by start.bat on every start: it adds the entry when missing
# and replaces earlier FeatherFoley entries (a .venv\Scripts holding featherfoley.exe, or a
# missing one with "featherfoley" in its path), so a moved checkout heals on the next start.
# Other entries are left as they are, and the value keeps its registry type, so %VARIABLES% in
# it stay unexpanded. -Key exists for tests; it defaults to the user environment.
param(
    [Parameter(Mandatory = $true)][string]$Dir,
    [string]$Key = 'HKCU:\Environment'
)
$ErrorActionPreference = 'Stop'

$Dir = [IO.Path]::GetFullPath($Dir).TrimEnd('\')
if (-not (Test-Path -LiteralPath (Join-Path $Dir 'featherfoley.exe'))) {
    Write-Host "[FeatherFoley] Not on PATH: $Dir has no featherfoley.exe."
    exit 0
}

$reg = Get-Item -LiteralPath $Key
$raw = [string]$reg.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
$kind = if ($reg.GetValueNames() -contains 'Path') { $reg.GetValueKind('Path') } else { 'ExpandString' }
$entries = @($raw -split ';' | Where-Object { $_ -ne '' })

function Test-FeatherFoleyEntry([string]$Entry) {
    $path = [Environment]::ExpandEnvironmentVariables($Entry).TrimEnd('\')
    if ($path -notlike '*\.venv\Scripts') { return $false }
    if (Test-Path -LiteralPath (Join-Path $path 'featherfoley.exe')) { return $true }
    return (-not (Test-Path -LiteralPath $path)) -and ($path -like '*featherfoley*')
}

$ours = @($entries | Where-Object { Test-FeatherFoleyEntry $_ })
if ($ours.Count -eq 1 -and $ours[0].TrimEnd('\') -eq $Dir) { exit 0 }

$kept = @($entries | Where-Object { -not (Test-FeatherFoleyEntry $_) })
$value = (@($kept) + $Dir) -join ';'
Set-ItemProperty -LiteralPath $Key -Name 'Path' -Value $value -Type $kind

if ($Key -eq 'HKCU:\Environment') {
    # Tell Windows the environment changed, so programs started from now on see it: .NET sends
    # that notice when it sets a user variable, here one that is removed again right away.
    [Environment]::SetEnvironmentVariable('FEATHERFOLEY_PATH_NOTICE', '1', 'User')
    [Environment]::SetEnvironmentVariable('FEATHERFOLEY_PATH_NOTICE', $null, 'User')
}
foreach ($old in $ours) { if ($old.TrimEnd('\') -ne $Dir) { Write-Host "[FeatherFoley] Removed old PATH entry $old" } }
Write-Host "[FeatherFoley] Added $Dir to your PATH: terminals and agents started from now on can run featherfoley."
