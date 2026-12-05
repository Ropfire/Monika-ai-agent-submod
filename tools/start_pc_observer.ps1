param(
    [switch]$Setup,
    [switch]$NoTray,
    [switch]$Once,
    [switch]$Overlay,
    [string]$Url = "",
    [int]$ParentPid = 0,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs = @()
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$PkgDir = Join-Path $RepoRoot "tools\.observer_pkgs"
$ReqFile = Join-Path $RepoRoot "tools\requirements_observer.txt"

$PassthroughArgs = @()
foreach ($a in $ExtraArgs) {
    switch ($a) {
        "--setup" { $Setup = $true }
        "--no-tray" { $NoTray = $true }
        "--once" { $Once = $true }
        "--overlay" { $Overlay = $true }
        default { if ($a) { $PassthroughArgs += $a } }
    }
}

$Py312 = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
if (-not (Test-Path $Py312)) {
    $PyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $PyCmd) { throw "Python 3.12 не найден" }
    $Py312 = $PyCmd.Source
}

$env:PYTHONPATH = if ($env:PYTHONPATH) { "$RepoRoot;$PkgDir;$($env:PYTHONPATH)" } else { "$RepoRoot;$PkgDir" }

$NeedSetup = $Setup -or -not (Test-Path $PkgDir)
if (-not $NeedSetup) {
    & $Py312 -c "import httpx, mss, PIL, pystray, numpy, sounddevice" 2>$null
    if ($LASTEXITCODE -ne 0) { $NeedSetup = $true }
}

if ($NeedSetup) {
    Write-Host "[ЭТАП 1/2] Установка зависимостей PC Observer (Python 3.12 -> tools\.observer_pkgs)..."
    New-Item -ItemType Directory -Force -Path $PkgDir | Out-Null
    $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($UvCmd) {
        & $UvCmd.Source pip install --python $Py312 --target $PkgDir -r $ReqFile
        if ($LASTEXITCODE -ne 0) { throw "uv pip install failed" }
    } else {
        & $Py312 -m pip install --target $PkgDir -r $ReqFile
        if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    }
}

Write-Host "[ЭТАП 2/2] Запуск Monika Windows PC Observer..."
$ArgsList = @((Join-Path $RepoRoot "tools\pc_observer.py"))
if ($NoTray) { $ArgsList += "--no-tray" }
if ($Once) { $ArgsList += "--once" }
if ($Overlay) { $ArgsList += "--overlay" }
if ($Url) { $ArgsList += @("--url", $Url) }
if ($ParentPid -gt 0) { $ArgsList += @("--parent-pid", "$ParentPid") }
if ($PassthroughArgs.Count -gt 0) { $ArgsList += $PassthroughArgs }

& $Py312 @ArgsList
exit $LASTEXITCODE
