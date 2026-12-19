<#
.SYNOPSIS
    Builds dist\SpookySetup.exe, the one-click installer people download from the website.

.DESCRIPTION
    1. Makes a build venv (build\venv) with only Spooky's runtime packages and PyInstaller.
    2. Bakes optional public links. Users enter their own Anthropic key in the app.
    3. Freezes Spooky with PyInstaller (scripts\spooky.spec) into build\dist\Spooky.
    4. Checks the bundle holds no .env file and none of the API keys in .env.
    5. Collects the licence notices and wraps everything with Inno Setup
       (scripts\spooky_installer.iss) into dist\SpookySetup.exe.

    Needs Python 3.12 (through the py launcher) and Inno Setup 6
    (winget install --id JRSoftware.InnoSetup -e, or https://jrsoftware.org/isdl.php).

.PARAMETER SettingsFile
    Optional public settings file. Defaults to release.env.example.

.PARAMETER DeveloperEnvFile
    A .env whose API keys must not end up in the bundle. Default: .env in the repository root.

.PARAMETER FreshVenv
    Delete build\venv first, so nothing left over from an older requirements.txt is bundled.

.PARAMETER Sign
    Sign Spooky.exe, the installer, and the uninstaller using Azure Artifact Signing.
    Requires Azure authentication, SignTool, the Artifact Signing dlib and metadata JSON.

.PARAMETER Publish
    Run offline tests and the packaged startup check, sign update metadata with the
    release PC's local key, and publish the two tested assets through GitHub CLI.

.PARAMETER SignToolPath
    Path to the Windows SDK signtool.exe. Auto-detected when -Sign is used.

.PARAMETER ArtifactSigningDlibPath
    Path to Azure.CodeSigning.Dlib.dll. Auto-detected in the standard client-tools folder.

.PARAMETER ArtifactSigningMetadataPath
    Artifact Signing account/profile metadata JSON. Defaults to the git-ignored
    artifact-signing-metadata.json in the repository root.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv -Sign
#>
param(
    [string]$SettingsFile = "",
    [string]$DeveloperEnvFile = "",
    [switch]$FreshVenv,
    [switch]$Publish,
    [switch]$Sign,
    [string]$SignToolPath = "",
    [string]$ArtifactSigningDlibPath = "",
    [string]$ArtifactSigningMetadataPath = ""
)

$ErrorActionPreference = "Stop"
$RepositoryRoot = Split-Path -Parent $PSScriptRoot
$BuildDirectory = Join-Path $RepositoryRoot "build"
$BuildVenvDirectory = Join-Path $BuildDirectory "venv"
$BuildVenvPython = Join-Path $BuildVenvDirectory "Scripts\python.exe"
$BuildSteps = Join-Path $PSScriptRoot "build_steps.py"
$PyInstallerVersion = "6.22.3"
if (-not $SettingsFile) { $SettingsFile = Join-Path $RepositoryRoot "release.env.example" }
if (-not $DeveloperEnvFile) { $DeveloperEnvFile = Join-Path $RepositoryRoot ".env" }
if (-not $ArtifactSigningMetadataPath) { $ArtifactSigningMetadataPath = Join-Path $RepositoryRoot "artifact-signing-metadata.json" }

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

function Find-SignTool {
    $signToolCommand = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
    if ($signToolCommand) { return $signToolCommand.Source }
    $windowsKits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    if (Test-Path $windowsKits) {
        $candidate = Get-ChildItem -Path $windowsKits -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } |
            Sort-Object { [version]$_.Name } -Descending |
            ForEach-Object { Join-Path $_.FullName "x64\signtool.exe" } |
            Where-Object { Test-Path $_ } |
            Select-Object -First 1
        if ($candidate) { return $candidate }
    }
    throw "Windows SDK SignTool not found. Install a supported Windows SDK or pass -SignToolPath."
}

function Invoke-ArtifactSigning {
    param([string]$FilePath)
    Invoke-BuildCommand $SignToolPath @(
        "sign", "/v", "/fd", "SHA256", "/tr", "http://timestamp.acs.microsoft.com", "/td", "SHA256",
        "/dlib", $ArtifactSigningDlibPath, "/dmdf", $ArtifactSigningMetadataPath, $FilePath
    )
    Invoke-BuildCommand $SignToolPath @("verify", "/v", "/pa", $FilePath)
}

if ($Sign) {
    if (-not $SignToolPath) { $SignToolPath = Find-SignTool }
    if (-not $ArtifactSigningDlibPath) {
        $ArtifactSigningDlibPath = Join-Path ${env:ProgramFiles(x86)} "Microsoft\ArtifactSigningClientTools\bin\Azure.CodeSigning.Dlib.dll"
    }
    foreach ($requiredPath in @($SignToolPath, $ArtifactSigningDlibPath, $ArtifactSigningMetadataPath)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            throw "Artifact Signing input not found: $requiredPath"
        }
    }
    try {
        $signingMetadata = Get-Content -LiteralPath $ArtifactSigningMetadataPath -Raw | ConvertFrom-Json
    } catch {
        throw "Artifact Signing metadata is not valid JSON: $ArtifactSigningMetadataPath"
    }
    foreach ($metadataField in @("Endpoint", "CodeSigningAccountName", "CertificateProfileName")) {
        if (-not $signingMetadata.$metadataField) { throw "Artifact Signing metadata is missing '$metadataField'." }
    }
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

if ($Sign) {
    Write-Host "== Signing Spooky.exe with Azure Artifact Signing"
    Invoke-ArtifactSigning (Join-Path $bundleDirectory "Spooky.exe")
}

Write-Host "== Licence notices"
$licensesDirectory = Join-Path $BuildDirectory "licenses"
if (Test-Path $licensesDirectory) { Remove-Item -Recurse -Force $licensesDirectory }
Invoke-BuildCommand $BuildVenvPython @($BuildSteps, "collect-licenses", $licensesDirectory)

Write-Host "== Inno Setup"
$appVersion = (Select-String -Path (Join-Path $RepositoryRoot "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$innoArguments = @("/Qp", "/DAppVersion=$appVersion")
if ($Sign) {
    # Inno Setup passes the completed setup and generated uninstaller through this signer.
    # $q is Inno's quote escape, which keeps paths with spaces intact.
    $signCommand = '$q' + $SignToolPath + '$q sign /v /fd SHA256 /tr http://timestamp.acs.microsoft.com /td SHA256 /dlib $q' +
        $ArtifactSigningDlibPath + '$q /dmdf $q' + $ArtifactSigningMetadataPath + '$q $f'
    $innoArguments += "/DSignRelease"
    $innoArguments += "/SAzureArtifactSigning=$signCommand"
}
$innoArguments += Join-Path $PSScriptRoot "spooky_installer.iss"
Invoke-BuildCommand (Find-InnoSetupCompiler) $innoArguments

if ($Sign) {
    Write-Host "== Verifying signed installer"
    Invoke-BuildCommand $SignToolPath @("verify", "/v", "/pa", (Join-Path $RepositoryRoot "dist\SpookySetup.exe"))
}

$installerFile = Get-Item (Join-Path $RepositoryRoot "dist\SpookySetup.exe")
Write-Host ("Built {0}: Spooky {1}, {2:N1} MB" -f $installerFile.FullName, $appVersion, ($installerFile.Length / 1MB))

if ($Publish) {
    Push-Location $RepositoryRoot
    try {
        $pytest = Get-Content requirements.txt | Where-Object { $_ -match '^pytest==' }
        Invoke-BuildCommand $BuildVenvPython @("-m", "pip", "install", $pytest)
        Invoke-BuildCommand $BuildVenvPython @("-m", "pytest", "-q")
        $check = Start-Process -FilePath (Join-Path $bundleDirectory "Spooky.exe") -ArgumentList "--check-install" -WindowStyle Hidden -Wait -PassThru
        if ($check.ExitCode -ne 0) { throw "Packaged startup check failed." }
        & (Join-Path $PSScriptRoot "sign_update.ps1") -Publish
    } finally {
        Pop-Location
    }
}
