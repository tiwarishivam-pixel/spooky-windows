# Sign the fingerprint of the final EXE with a local DPAPI-protected ECDSA key.
# Never put private key material in an installer, release or source commit.
param([switch]$Publish)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Security
$root = Split-Path -Parent $PSScriptRoot
$installer = Join-Path $root "dist\SpookySetup.exe"
$manifest = Join-Path $root "dist\update.json"
$version = (Get-Item $installer).VersionInfo.ProductVersion.Trim()
$sourceVersion = (Select-String (Join-Path $root "pyproject.toml") -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
if ($version -ne $sourceVersion -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Rebuild the installer first." }
$size = (Get-Item $installer).Length
$hash = (Get-FileHash $installer -Algorithm SHA256).Hash.ToLowerInvariant()
$keyPath = Join-Path $root ".spooky-signing\update.key"
$keyBytes = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($keyPath), $null, 'CurrentUser')
$key = [Security.Cryptography.CngKey]::Import($keyBytes, [Security.Cryptography.CngKeyBlobFormat]::EccPrivateBlob)
$signer = [Security.Cryptography.ECDsaCng]::new($key)
try {
    $publicKey = [Convert]::ToBase64String($key.Export([Security.Cryptography.CngKeyBlobFormat]::EccPublicBlob))
    $expected = (Select-String (Join-Path $root "spooky\core\updates.py") -Pattern '^PUBLIC_KEY = "(.+)"').Matches[0].Groups[1].Value
    if ($publicKey -cne $expected) { throw "Release key does not match the pinned public key." }
    $message = [Text.Encoding]::ASCII.GetBytes((@("SpookySetup.exe", $version, $size, $hash) -join [char]10))
    $signature = $signer.SignData($message, [Security.Cryptography.HashAlgorithmName]::SHA256)
    $payload = [ordered]@{version=$version; size=$size; sha256=$hash; signature=[Convert]::ToBase64String($signature)}
    [IO.File]::WriteAllText($manifest, ($payload | ConvertTo-Json), [Text.Encoding]::ASCII)
    Write-Host "Signed Spooky $version ($hash)"
} finally {
    $signer.Dispose()
    $key.Dispose()
    [Array]::Clear($keyBytes, 0, $keyBytes.Length)
}
if ($Publish) {
    $repo = "tiwarishivam-pixel/spooky-releases"
    $latest = gh release view --repo $repo --json tagName --jq .tagName
    if ($LASTEXITCODE -or ([version]$latest.TrimStart('v') -ge [version]$version)) {
        throw "Cannot verify that this is a newer version."
    }
    gh release create "v$version" $installer $manifest --repo $repo --title "Spooky $version" --notes "Windows preview. Run SpookySetup.exe once. Spooky 0.1.3 and newer update automatically when idle. Requires your own Anthropic API key." --latest
    if ($LASTEXITCODE) { throw "Release failed" }
}
