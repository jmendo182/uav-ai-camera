$ErrorActionPreference = "Stop"

$ProjectRoot =
    Split-Path $PSScriptRoot -Parent

$SigningDir =
    Join-Path `
        $HOME `
        ".android\ai-recovery-release"

$KeyStore =
    Join-Path `
        $SigningDir `
        "ai-recovery-release.p12"

$SecretFile =
    Join-Path `
        $SigningDir `
        "signing-password.dpapi"

$Alias = "ai-recovery-release"

$ExpectedCertificateSha256 =
    "101c314f9d71c1b81114051935fadc2c36c814647043f49c780a7f1344a7b33f"

if (-not (Test-Path -LiteralPath $KeyStore)) {
    throw "Release keystore was not found: $KeyStore"
}

if (-not (Test-Path -LiteralPath $SecretFile)) {
    throw "Encrypted signing password was not found: $SecretFile"
}

$EncryptedPassword =
    [System.IO.File]::ReadAllText(
        $SecretFile
    ).Trim()

$SecurePassword =
    ConvertTo-SecureString `
        $EncryptedPassword

$PasswordPointer =
    [Runtime.InteropServices.Marshal]::
        SecureStringToBSTR(
            $SecurePassword
        )

$Password = $null

try {
    $Password =
        [Runtime.InteropServices.Marshal]::
            PtrToStringBSTR(
                $PasswordPointer
            )

    if (
        [string]::IsNullOrWhiteSpace(
            $Password
        )
    ) {
        throw "The signing password could not be decrypted."
    }

    $env:AICR_KEYSTORE_FILE =
        $KeyStore

    $env:AICR_KEYSTORE_PASSWORD =
        $Password

    $env:AICR_KEY_ALIAS =
        $Alias

    $env:AICR_KEY_PASSWORD =
        $Password

    Push-Location $ProjectRoot

    try {
        .\gradlew.bat testDebugUnitTest

        if ($LASTEXITCODE -ne 0) {
            throw "Unit tests failed."
        }

        .\gradlew.bat assembleRelease

        if ($LASTEXITCODE -ne 0) {
            throw "Release build failed."
        }

        $ApkPath =
            Join-Path `
                $ProjectRoot `
                "app\build\outputs\apk\release\app-release.apk"

        if (-not (Test-Path -LiteralPath $ApkPath)) {
            throw "Release APK was not produced."
        }

        $BuildToolsRoot =
            Join-Path `
                $env:LOCALAPPDATA `
                "Android\Sdk\build-tools"

        $ApkSigner =
            Get-ChildItem `
                -Path $BuildToolsRoot `
                -Directory |
            Sort-Object {
                try {
                    [version]$_.Name
                } catch {
                    [version]"0.0"
                }
            } -Descending |
            ForEach-Object {
                Join-Path `
                    $_.FullName `
                    "apksigner.bat"
            } |
            Where-Object {
                Test-Path -LiteralPath $_
            } |
            Select-Object -First 1

        if (-not $ApkSigner) {
            throw "apksigner.bat was not found."
        }

        $PreviousErrorActionPreference =
            $ErrorActionPreference

        try {
            $ErrorActionPreference = "Continue"

            $VerificationOutput = @(
                & $ApkSigner `
                    verify `
                    --verbose `
                    --print-certs `
                    $ApkPath 2>&1
            )

            $ApkSignerExitCode =
                $LASTEXITCODE
        } finally {
            $ErrorActionPreference =
                $PreviousErrorActionPreference
        }

        $VerificationText = @(
            $VerificationOutput |
                ForEach-Object {
                    $_.ToString()
                }
        )

        $VerificationText |
            ForEach-Object {
                Write-Host $_
            }

        if ($ApkSignerExitCode -ne 0) {
            throw "APK signature verification failed with exit code $ApkSignerExitCode."
        }

        $NormalizedVerification =
            (
                $VerificationText -join "`n"
            ).Replace(":", "").ToLowerInvariant()

        if (
            -not $NormalizedVerification.Contains(
                $ExpectedCertificateSha256
            )
        ) {
            throw "The APK certificate does not match the permanent release certificate."
        }

        Write-Host ""
        Write-Host "Signed release APK:"
        Write-Host "  $ApkPath"
        Write-Host ""

        Get-FileHash `
            -LiteralPath $ApkPath `
            -Algorithm SHA256
    } finally {
        Pop-Location
    }
} finally {
    Remove-Item `
        Env:AICR_KEYSTORE_FILE `
        -ErrorAction SilentlyContinue

    Remove-Item `
        Env:AICR_KEYSTORE_PASSWORD `
        -ErrorAction SilentlyContinue

    Remove-Item `
        Env:AICR_KEY_ALIAS `
        -ErrorAction SilentlyContinue

    Remove-Item `
        Env:AICR_KEY_PASSWORD `
        -ErrorAction SilentlyContinue

    if ($PasswordPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::
            ZeroFreeBSTR(
                $PasswordPointer
            )
    }

    $Password = $null
    $SecurePassword = $null
    $EncryptedPassword = $null

    [GC]::Collect()
}
