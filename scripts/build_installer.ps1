<#
.SYNOPSIS
    Builds dist\SpookySetup.exe, the one-click installer people download from the website.

.DESCRIPTION
    1. Makes a build venv (build\venv) with only Spooky's runtime packages and PyInstaller.
    2. Bakes the public settings from release.env (the worker URL and the like) into the app.
       The developer's .env and its API keys are never bundled: the installed app reaches
       the AI services only through the worker in worker\.
    3. Freezes Spooky with PyInstaller (scripts\spooky.spec) into build\dist\Spooky.
    4. Checks the bundle holds no .env file and none of the API keys in .env.
    5. Collects the licence notices and wraps everything with Inno Setup
       (scripts\spooky_installer.iss) into dist\SpookySetup.exe.

    Needs Python 3.12 (through the py launcher) and Inno Setup 6
    (winget install --id JRSoftware.InnoSetup -e, or https://jrsoftware.org/isdl.php).

.PARAMETER SettingsFile
    The release settings to bake in. Default: release.env in the repository root.

.PARAMETER DeveloperEnvFile
    A .env whose API keys must not end up in the bundle. Default: .env in the repository root.

.PARAMETER FreshVenv
    Delete build\venv first, so nothing left over from an older requirements.txt is bundled.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv
#>
param(
    [string]$SettingsFile = "",
    [string]$DeveloperEnvFile = "",
    [switch]$FreshVenv
)

$ErrorActionPreference = "Stop"
$RepositoryRoot = Split-Path -Parent $PSScriptRoot
$BuildDirectory = Join-Path $RepositoryRoot "build"
$BuildVenvDirectory = Join-Path $BuildDirectory "venv"
$BuildVenvPython = Join-Path $BuildVenvDirectory "Scripts\python.exe"
$BuildSteps = Join-Path $PSScriptRoot "build_steps.py"
$PyInstallerVersion = "6.22.3"
if (-not $SettingsFile) { $SettingsFile = Join-Path $RepositoryRoot "release.env" }
if (-not $DeveloperEnvFile) { $DeveloperEnvFile = Join-Path $RepositoryRoot ".env" }

function Invoke-BuildCommand {
    param([string]$Executable, [string[]]$Arguments)
    # Windows PowerShell turns a native tool's stderr (where PyInstaller logs) into errors
    # when output is redirected, so only the exit code says whether the tool failed.
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Executable @Arguments 2>&1 | ForEach-Object { Write-Host "$_" }
    } finally {
        $ErrorActionPreference = $previousErrorAction
    }
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable $($Arguments -join ' ') failed (exit code $LASTEXITCODE)"
    }
}

function Find-InnoSetupCompiler {
    $compilerCommand = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($compilerCommand) { return $compilerCommand.Source }
    $candidatePaths = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    )
    foreach ($candidatePath in $candidatePaths) {
        if (Test-Path $candidatePath) { return $candidatePath }
    }
    throw "Inno Setup 6 not found. Install it with: winget install --id JRSoftware.InnoSetup -e"
}

Write-Host "== Build venv ($BuildVenvDirectory)"
if ($FreshVenv -and (Test-Path $BuildVenvDirectory)) {
    Remove-Item -Recurse -Force $BuildVenvDirectory
}
if (-not (Test-Path $BuildVenvPython)) {
    Invoke-BuildCommand "py" @("-3.12", "-m", "venv", $BuildVenvDirectory)
}
# Runtime packages only: requirements.txt down to its "# development" section.
$runtimeRequirementLines = @()
foreach ($requirementLine in Get-Content (Join-Path $RepositoryRoot "requirements.txt")) {
    if ($requirementLine -match '^\s*#\s*development') { break }
    $runtimeRequirementLines += $requirementLine
}
$runtimeRequirementsPath = Join-Path $BuildDirectory "requirements-runtime.txt"
Set-Content -Path $runtimeRequirementsPath -Value $runtimeRequirementLines -Encoding utf8
Invoke-BuildCommand $BuildVenvPython @(
    "-m", "pip", "install", "--disable-pip-version-check", "--quiet",
    "-r", $runtimeRequirementsPath, "pyinstaller==$PyInstallerVersion"
)

Write-Host "== Settings baked into the app (from $SettingsFile)"
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "bake-settings", $SettingsFile, (Join-Path $BuildDirectory "build_settings.json"))

Write-Host "== comtypes wrappers and icon"
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "generate-com-wrappers")
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "make-icon", (Join-Path $BuildDirectory "spooky.ico"))

Write-Host "== PyInstaller"
$bundleDirectory = Join-Path $BuildDirectory "dist\Spooky"
Invoke-BuildCommand $BuildVenvPython @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
    "--distpath", (Join-Path $BuildDirectory "dist"),
    "--workpath", (Join-Path $BuildDirectory "pyinstaller"),
    (Join-Path $PSScriptRoot "spooky.spec")
)

Write-Host "== Checking the bundle holds no API key"
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "check-no-keys", $bundleDirectory, $DeveloperEnvFile)

Write-Host "== Licence notices"
$licensesDirectory = Join-Path $BuildDirectory "licenses"
if (Test-Path $licensesDirectory) { Remove-Item -Recurse -Force $licensesDirectory }
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "collect-licenses", $licensesDirectory)

Write-Host "== Inno Setup"
$appVersion = (Select-String -Path (Join-Path $RepositoryRoot "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Invoke-BuildCommand (Find-InnoSetupCompiler) @("/Qp", "/DAppVersion=$appVersion", (Join-Path $PSScriptRoot "spooky_installer.iss"))

$installerFile = Get-Item (Join-Path $RepositoryRoot "dist\SpookySetup.exe")
Write-Host ("Built {0}: Spooky {1}, {2:N1} MB" -f $installerFile.FullName, $appVersion, ($installerFile.Length / 1MB))
