<#
.SYNOPSIS
    BeatNeat's guided installer for Windows.

.DESCRIPTION
    Finds uv (or offers to install it from Astral, its official source), gets Python 3.12
    through uv when it is missing, and starts the guided installer from this folder. Every
    argument is passed on, for example:

        .\install.ps1                      the guided install
        .\install.ps1 --yes                install with the recommended choices
        .\install.ps1 --answers my.json    install with an answers file
        .\install.ps1 status               (after an install) what is installed

    Works in Windows PowerShell 5.1 and PowerShell 7. Nothing is downloaded without asking,
    except when --yes is given (then uv and Python are fetched if they are missing).
#>
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$assumeYes = ($args -contains '--yes') -or ($args -contains '-y') -or (@($args | Where-Object { $_ -like '--answers*' }).Count -gt 0)
try { $Host.UI.RawUI.WindowTitle = 'BeatNeat setup' } catch { }

function Write-Step([string]$text) { Write-Host "  $text" }

function Confirm-Step([string]$question) {
    if ($assumeYes) { return $true }
    # No one to ask (input from a pipe or a file): never download without --yes.
    if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
    $answer = Read-Host "  $question [Y/n]"
    return ($answer -eq '' -or $answer -match '^(y|yes)$')
}

function Find-Uv {
    $candidates = @()
    $command = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { $candidates += $command.Source }
    $candidates += (Join-Path $env:USERPROFILE '.local\bin\uv.exe')
    $candidates += (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
    }
    return $null
}

Write-Host ''
Write-Host '  BeatNeat setup' -ForegroundColor Cyan
Write-Host ''

if ((Test-Path Env:MP3_CLEANER_SETUP_UV_INSTALLER) -and !(Test-Path Env:BEATNEAT_SETUP_UV_INSTALLER)) {
    [Console]::Error.WriteLine('Change MP3_CLEANER_SETUP_UV_INSTALLER to BEATNEAT_SETUP_UV_INSTALLER and keep its value.')
    exit 2
}
$uv = Find-Uv
if (-not $uv) {
    Write-Step 'BeatNeat installs with uv, a Python package manager from Astral (https://docs.astral.sh/uv/).'
    Write-Step 'It is not on this computer yet. Its official installer (https://astral.sh/uv/install.ps1)'
    Write-Step 'puts uv.exe in your user folder (.local\bin) and adds that folder to your PATH.'
    if (-not (Confirm-Step 'Install uv now?')) {
        Write-Step 'uv is needed. Install it yourself (https://docs.astral.sh/uv/getting-started/installation/), then run this again.'
        exit 2
    }
    if ($env:BEATNEAT_SETUP_UV_INSTALLER) {
        & $env:BEATNEAT_SETUP_UV_INSTALLER
    } else {
        $installer = Invoke-RestMethod -Uri 'https://astral.sh/uv/install.ps1' -UseBasicParsing
        & ([ScriptBlock]::Create($installer))
    }
    $uv = Find-Uv
    if (-not $uv) {
        Write-Step 'uv was installed but cannot be found. Open a new PowerShell window and run this again.'
        exit 2
    }
}
Write-Step "uv: $uv"

$python = (& $uv python find --system 3.12 2>$null | Select-Object -Last 1)
if (-not $python -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Step 'BeatNeat runs on Python 3.12. uv can download it (about 30 MB, from'
    Write-Step "Astral's python-build-standalone releases) into its own folder, without changing your system."
    if (-not (Confirm-Step 'Get Python 3.12 now?')) { exit 2 }
    & $uv python install 3.12
    if ($LASTEXITCODE -ne 0) { Write-Step 'Python could not be installed.'; exit 2 }
    $python = (& $uv python find --system 3.12 | Select-Object -Last 1)
}
# The real file behind uv's Python (a junction or link would be followed on every start).
$python = (& $python -I -c 'import os,sys;print(os.path.realpath(sys.executable))' | Select-Object -Last 1)
Write-Step "Python: $python"
Write-Host ''

$code = 'import sys;sys.path.insert(0,sys.argv[1]);del sys.argv[1];from beatneat.installer.cli import main;sys.exit(main(sys.argv[1:]))'
& $python -I -B -c $code (Join-Path $here 'src') --uv $uv @args
exit $LASTEXITCODE
