# Program and launch-entry handoff for native per-user and all-user setup.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Prepare', 'Publish', 'Commit', 'Recover', 'StartAfresh')][string]$Phase,
    [Parameter(Mandatory)][string]$StateDirectory,
    [string]$Destination,
    [Parameter(Mandatory)][string]$Programs,
    [Parameter(Mandatory)][string]$Desktop,
    [Parameter(Mandatory)][string]$Startup,
    [Parameter(Mandatory)][string]$Pins,
    [ValidateSet('User', 'Machine')][string]$Scope = 'User',
    [switch]$SkipDesktop,
    [switch]$RestoreRegistration,
    [string]$ReceiptDigest,
    [string]$RepairDigest,
    [string]$RetireDigest,
    [string]$RegistryFile
)

$ErrorActionPreference = 'Stop'
$receipt = Join-Path $StateDirectory ("upgrade-" + $Scope + ".json")
$uninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{5F0549C5-7E3A-4E79-9D79-9A862553A4E7}_is1'
$shell = $null
$consoleProof = $null
$retiredFiles = @('MP3 Cleaner.exe')
# Shell-known profile folders may themselves live on a moved profile. They are
# the trust boundary. Resolve them before checking every child for redirection.
$profileBases = if ($RegistryFile) {
    @((Split-Path -LiteralPath $StateDirectory))
} else {
    @([Environment]::GetFolderPath('LocalApplicationData'),
      [Environment]::GetFolderPath('ApplicationData'),
      [Environment]::GetFolderPath('UserProfile'))
}

function Full-Path([string]$Path) {
    if (-not [IO.Path]::IsPathRooted($Path) -or $Path.StartsWith('\\')) {
        throw 'Setup needs an absolute local path.'
    }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($full.Length -le 3) { throw 'A volume root cannot be a setup destination.' }
    return $full
}

function Test-CloudTag {
    param([UInt32]$Tag)
    # IO_REPARSE_TAG_CLOUD and CLOUD_1 through CLOUD_F are placeholders, not redirects.
    return $Tag.ToString('X8') -match '^9000[0-9A-F]01A$'
}

function Get-DesktopReparseTag {
    param([string]$Path)
    if (-not ('SetupReparseTag' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class SetupReparseTag {
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path, uint access, uint share,
        IntPtr security, uint creation, uint flags, IntPtr template);
    [StructLayout(LayoutKind.Sequential)]
    struct FileTag { public uint attributes, tag; }
    [DllImport("kernel32", SetLastError=true)]
    static extern bool GetFileInformationByHandleEx(SafeFileHandle file,
        int infoClass, out FileTag info, uint size);

    public static uint Read(string path) {
        using (var file = CreateFile(path, 0, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero)) {
            FileTag info;
            if (file.IsInvalid || !GetFileInformationByHandleEx(file, 9, out info, 8))
                throw new Win32Exception();
            return info.tag;
        }
    }
}
"@
    }
    return [SetupReparseTag]::Read($Path)
}

function Assert-PlainPath([string]$Path) {
    $desktopLink = $Path -in @((Join-Path $Desktop 'MP3 Cleaner.lnk'), (Join-Path $Desktop 'BeatNeat.lnk'))
    $part = Full-Path $Path
    while ($part -and $part.Length -gt 3) {
        if ($part -in $profileBases) {
            $base = Resolve-Path -LiteralPath $part -ErrorAction Stop
            if (-not [IO.Directory]::Exists($base.ProviderPath)) {
                throw "Setup cannot resolve the profile folder at $part."
            }
            break
        }
        $item = Get-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        if ($null -ne $item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            if (-not $desktopLink -or -not (Test-CloudTag (Get-DesktopReparseTag $part))) {
                throw "Setup cannot use a redirected path: $part"
            }
        }
        $part = Split-Path -LiteralPath $part
    }
}

function Quote-Json($Object) {
    return ConvertTo-Json -InputObject $Object -Depth 12 -Compress
}

function Write-Atomic([string]$Path, [byte[]]$Bytes, [bool]$Replace) {
    $temp = "$Path." + [Guid]::NewGuid().ToString('N') + '.part'
    $backup = "$temp.previous"
    try {
        $stream = [IO.FileStream]::new(
            $temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None,
            4096, [IO.FileOptions]::WriteThrough
        )
        try {
            $stream.Write($Bytes, 0, $Bytes.Length)
            $stream.Flush($true)
        } finally {
            $stream.Dispose()
        }
        if ($Replace) {
            [IO.File]::Replace($temp, $Path, $backup)
        } else {
            [IO.File]::Move($temp, $Path)
        }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
        if ([IO.File]::Exists($backup)) { [IO.File]::Delete($backup) }
    }
}

function Write-Receipt($State) {
    if (-not [IO.Directory]::Exists($StateDirectory)) {
        if ($Scope -eq 'Machine') {
            $acl = [Security.AccessControl.DirectorySecurity]::new()
            $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
            $acl.SetAccessRuleProtection($true, $false)
            foreach ($sid in @('S-1-5-18', 'S-1-5-32-544')) {
                $principal = [Security.Principal.SecurityIdentifier]::new($sid)
                $rule = [Security.AccessControl.FileSystemAccessRule]::new(
                    $principal, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
                )
                $acl.AddAccessRule($rule)
            }
            [void][IO.Directory]::CreateDirectory($StateDirectory, $acl)
        } else {
            [void][IO.Directory]::CreateDirectory($StateDirectory)
        }
    }
    Assert-ProtectedState $StateDirectory
    Write-Atomic $receipt ([Text.Encoding]::UTF8.GetBytes((Quote-Json $State))) ([IO.File]::Exists($receipt))
}

function Assert-ProtectedState([string]$Path) {
    if ($Scope -ne 'Machine' -or -not (Test-Path -LiteralPath $Path)) { return }
    $trusted = @('S-1-5-18', 'S-1-5-32-544')
    $acl = Get-Acl -LiteralPath $Path
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($owner -notin $trusted) {
        throw 'The machine setup receipt is not owned by Windows or Administrators.'
    }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $trusted) {
            throw 'The machine setup receipt has unexpected permissions.'
        }
    }
}

function Registry-Root {
    $hive = if ($Scope -eq 'Machine') { 'LocalMachine' } else { 'CurrentUser' }
    return [Microsoft.Win32.RegistryKey]::OpenBaseKey($hive, 'Registry64')
}

function Read-Registration([switch]$RequireMissing) {
    $conflict = 'The Installed apps entry is incomplete or changed. Check it before running setup again.'
    if ($RegistryFile) {
        if (-not [IO.File]::Exists($RegistryFile)) { return @() }
        if ($RequireMissing) { throw $conflict }
        $data = Get-Content -Raw -LiteralPath $RegistryFile | ConvertFrom-Json
        return @($data.PSObject.Properties | ForEach-Object {
            @{ Name = $_.Name; Kind = 'String'; Value = $_.Value }
        })
    }
    $root = Registry-Root
    try {
        $key = $root.OpenSubKey($uninstallKey)
        if ($null -eq $key) { return @() }
        try {
            if ($RequireMissing) { throw $conflict }
            return @($key.GetValueNames() | ForEach-Object {
                @{
                    Name = $_
                    Kind = [string]$key.GetValueKind($_)
                    Value = $key.GetValue($_, $null, 'DoNotExpandEnvironmentNames')
                }
            })
        } finally { $key.Dispose() }
    } finally { $root.Dispose() }
}

function Registration-Value($Registration, [string]$Name) {
    return ($Registration | Where-Object { $_.Name -eq $Name } | Select-Object -First 1).Value
}

function Restore-Registration($State) {
    $active = Registration-Value @(Read-Registration) 'InstallLocation'
    if ($active -and (Full-Path $active) -notin @($State.Old, $State.New)) {
        throw 'The registered install location changed during setup.'
    }
    if ($RegistryFile) {
        $map = @{}
        foreach ($value in $State.Reg) { $map[$value.Name] = $value.Value }
        Write-Atomic $RegistryFile ([Text.Encoding]::UTF8.GetBytes((Quote-Json $map))) ([IO.File]::Exists($RegistryFile))
        return
    }
    $root = Registry-Root
    try {
        $key = $root.CreateSubKey($uninstallKey)
        try {
            $savedNames = @($State.Reg | ForEach-Object { $_.Name })
            foreach ($name in $key.GetValueNames()) {
                if ($name -notin $savedNames) { $key.DeleteValue($name) }
            }
            foreach ($value in $State.Reg) {
                $typed = switch ($value.Kind) {
                    'DWord' { [int]$value.Value }
                    'QWord' { [long]$value.Value }
                    'Binary' { ,([byte[]]$value.Value) }
                    'MultiString' { ,([string[]]$value.Value) }
                    'String' { [string]$value.Value }
                    'ExpandString' { [string]$value.Value }
                    default { throw 'Setup cannot restore an unsupported registration value.' }
                }
                $key.SetValue($value.Name, $typed, $value.Kind)
            }
            $key.Flush()
        } finally { $key.Dispose() }
    } finally { $root.Dispose() }
}

function Shell-Link([string]$Path) {
    Assert-PlainPath $Path
    if ($null -eq $script:shell) { $script:shell = New-Object -ComObject WScript.Shell }
    return $script:shell.CreateShortcut($Path)
}

function Shortcut-Path($Entry) {
    if ($Entry.Slot -eq 'Pin' -and $Entry.Name -match '^MP3 Cleaner(?: \([0-9]+\))?\.lnk$') {
        return Join-Path $Pins $Entry.Name
    }
    switch ($Entry.Slot) {
        'Programs' { return Join-Path $Programs 'MP3 Cleaner.lnk' }
        'Desktop' { return Join-Path $Desktop 'MP3 Cleaner.lnk' }
        'Startup' { return Join-Path $Startup 'MP3 Cleaner automation server.lnk' }
        default { throw 'Setup found an unknown launch entry in the receipt.' }
    }
}

function Snapshot-Link([string]$Slot, [string]$Name, [string]$OldExe) {
    $entry = @{ Slot = $Slot; Name = $Name; Before = $null; After = $null }
    $path = Shortcut-Path $entry
    if (-not [IO.File]::Exists($path)) { return }
    $link = Shell-Link $path
    if ($link.TargetPath -ne $OldExe) { return }
    if ($Slot -eq 'Startup') {
        if ($link.Arguments -notmatch '^automation (api|mcp)(?:\s|$)') { return }
    } elseif ($Slot -ne 'Pin' -and $link.Arguments) {
        return
    }
    if ((Get-Item -LiteralPath $path).Length -gt 1048576) { throw 'A setup shortcut is too large.' }
    $entry.Before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($path))
    return $entry
}

function Assert-Stopped([string]$Directory) {
    if ($RegistryFile) { return } # The fixture has no running installation.
    # Include this PowerShell process so a missing response cannot mean idle.
    $filter = "ProcessId = $PID OR Name = 'BeatNeat Desktop.exe' OR Name = 'beatneat.exe' " +
        "OR Name = 'mp3-cleaner.exe' OR Name = 'MP3 Cleaner.exe'"
    $problem = 'BeatNeat cannot see which programs are running.'
    for ($query = 1; $query -le 2; $query++) {
        try {
            $running = @(Get-CimInstance -ClassName Win32_Process -Filter $filter -ErrorAction Stop -OperationTimeoutSec 10 -Property ProcessId,Name,ExecutablePath)
            if ($PID -notin $running.ProcessId) { throw $problem }
            foreach ($process in $running) {
                if ($process.ProcessId -eq $PID) { continue }
                if (-not $process.ProcessId -or -not $process.Name -or
                    -not [IO.Path]::IsPathRooted($process.ExecutablePath)) { throw $problem }
            }
            break
        } catch {
            if ($query -eq 2) {
                throw "$problem Try again after signing out and back in."
            }
        }
    }
    # The second query only chooses the advice. Never proceed after an error.
    if ($query -ne 1) { throw "$problem Try again." }
    foreach ($process in $running) {
        if ($process.ProcessId -ne $PID -and
            $process.ExecutablePath -eq (Join-Path $Directory $process.Name)) {
            throw 'Close BeatNeat, its status icon and its servers before continuing setup. Close any earlier version too.'
        }
    }
}

# Advice only. A matching shortcut and saved program record never authorise replacement.
function Get-UnregisteredRepair([string]$Exe) {
    try {
        $root = Split-Path -LiteralPath $Exe
        $record = Join-Path $root '.beatneat-previous.json'
        $active = Join-Path $root 'unins000.exe'
        foreach ($file in @($Exe, (Join-Path $root 'beatneat.exe'), $record, $active,
                            (Join-Path $root 'unins000.dat'))) {
            Assert-PlainPath $file
            if (-not [IO.File]::Exists($file)) { return }
        }
        if ((Get-Item -LiteralPath $record -Force).Length -gt 8MB) { return }
        $saved = [IO.File]::ReadAllText($record) | ConvertFrom-Json
        if ($saved.Version -ne 1 -or $saved.Scope -ne $Scope -or $saved.New -ne $root -or
            $saved.Nonce -notmatch '^[a-f0-9]{32}$') { return }
        return "If BeatNeat disappeared from Installed apps, close BeatNeat and its servers. Run $active, keep the saved version and your data, then run setup again."
    } catch {
        # Missing or redirected evidence gets the ordinary refusal.
        return
    }
}

function Assert-NewShortcut([string]$Path, [string]$Exe, [bool]$ExistingInstall) {
    Assert-PlainPath $Path
    if ([IO.File]::Exists($Path)) {
        $link = Shell-Link $Path
        if (-not $ExistingInstall -or $link.TargetPath -ne $Exe -or $link.Arguments) {
            throw "Another shortcut occupies the setup destination: $Path"
        }
    }
}

function Assert-RepairShortcut([string]$Folder, [string]$Exe, [switch]$Optional) {
    $path = Join-Path $Folder 'BeatNeat.lnk'
    Assert-PlainPath $path
    if (-not [IO.File]::Exists($path)) {
        if ($Optional -and -not (Test-Path -LiteralPath $path)) { return }
        throw "Setup cannot verify the Start menu or desktop shortcut at $path."
    }
    if ((Get-Item -LiteralPath $path -Force).Length -gt 1MB) {
        throw "The shortcut is too large to verify: $path"
    }
    $link = Shell-Link $path
    if (-not [string]::Equals($link.TargetPath, $Exe, 'OrdinalIgnoreCase')) {
        throw "The shortcut target does not match the selected BeatNeat folder: $path"
    }
    if ($link.Arguments) { throw "Setup left the shortcut with custom arguments in place: $path" }
    try {
        $folderItem = (New-Object -ComObject Shell.Application).NameSpace($Folder)
        $id = $folderItem.ParseName('BeatNeat.lnk').ExtendedProperty('System.AppUserModel.ID')
    } catch { throw "Setup cannot verify the shortcut identity at $path." }
    if ($id -cne 'DanTheRealMan.MP3Cleaner') {
        $advice = if ($Phase -eq 'Prepare') { Get-UnregisteredRepair $Exe }
        throw "The shortcut identity does not match BeatNeat. $advice"
    }
    if (-not [string]::Equals($link.WorkingDirectory, (Split-Path -LiteralPath $Exe), 'OrdinalIgnoreCase') -or
        $link.Hotkey -or $link.Description -or $link.WindowStyle -ne 1 -or $link.IconLocation -ne ',0') {
        throw "Setup left the customised shortcut in place: $path"
    }
}

function Assert-OriginalFolder([string]$Root) {
    # Check the saved inventory's shape without opening any of the paths in it.
    # The saved program may already have been removed by its own uninstaller.
    $record = Join-Path $Root '.beatneat-previous.json'
    Assert-PlainPath $record
    try {
        if ((Get-Item -LiteralPath $record -Force).Length -gt 2MB) { throw 'Oversized record' }
        $saved = [IO.File]::ReadAllText($record) | ConvertFrom-Json
        $old = Full-Path $saved.Old
    } catch { throw 'Setup cannot read the record for this program folder.' }
    $problem = 'The saved program record is incomplete or inconsistent. Setup left this installation in place.'
    if ($saved.Version -isnot [int] -or $saved.Version -ne 1 -or
        $saved.Nonce -isnot [string] -or $saved.Nonce -cnotmatch '^[a-f0-9]{32}\z' -or
        $saved.SignIn -isnot [bool] -or $saved.SignInHash -isnot [string] -or
        ($saved.SignIn -and $saved.SignInHash -cnotmatch '^[a-f0-9]{64}\z') -or
        (-not $saved.SignIn -and $saved.SignInHash) -or
        $saved.Old -isnot [string] -or $old -ne $saved.Old -or $old -eq $Root -or
        $old.StartsWith($Root + '\', 'OrdinalIgnoreCase') -or
        $Root.StartsWith($old + '\', 'OrdinalIgnoreCase') -or
        $saved.Files -isnot [PSCustomObject] -or -not $saved.Files.'MP3 Cleaner.exe') {
        throw $problem
    }
    foreach ($file in $saved.Files.PSObject.Properties) {
        $directory = $file.Name.EndsWith('/')
        if ($file.Value -isnot [string] -or ($directory -and $file.Value) -or
            (-not $directory -and $file.Value -cnotmatch '^[a-f0-9]{64}\z')) { throw $problem }
    }
    if ($saved.Scope -isnot [string] -or $saved.Scope -cne $Scope) {
        throw 'The original choice of one Windows account or all users does not match this setup.'
    }
    if ($saved.New -isnot [string] -or -not [string]::Equals($saved.New, $Root, 'OrdinalIgnoreCase')) {
        throw 'The selected folder does not match the original installation folder.'
    }
}

function Assert-UnregisteredInstall([string]$Root, [string]$Exe) {
    # The selected folder is the only candidate. A link or saved record never selects a path.
    Assert-RepairShortcut $Programs $Exe
    if (-not $SkipDesktop) { Assert-RepairShortcut $Desktop $Exe -Optional }
    Assert-OriginalFolder $Root
    Assert-RepairLayout $Root -Unregistered
    $version = $null
    $images = @('BeatNeat Desktop.exe', 'beatneat.exe')
    $hasAlias = [IO.File]::Exists((Join-Path $Root 'mp3-cleaner.exe'))
    if ($hasAlias) { $images += 'mp3-cleaner.exe' }
    foreach ($name in ($images + 'unins000.exe')) {
        $info = [Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $Root $name))
        if (-not $info.ProductName -or $info.ProductName.Trim() -cne 'BeatNeat' -or
            -not $info.CompanyName -or $info.CompanyName.Trim() -cne 'DanTheRealMan' -or
            ($name -ne 'unins000.exe' -and (-not $info.FileVersion -or
                ($version -and $version -cne $info.FileVersion)))) {
            throw "The program version or publisher does not match BeatNeat: $name"
        }
        if ($name -ne 'unins000.exe') { $version = $info.FileVersion }
    }
    if ($hasAlias) {
        Save-ConsoleProof $Root -Required
    } elseif ([version]$version -lt [version]'0.8.69') {
        throw 'The earlier BeatNeat command is missing. Setup left this installation in place.'
    }
}

function Test-PreviousConsole([string]$Path) {
    $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($Path)
    return $info.ProductName -ceq 'BeatNeat' -and $info.CompanyName -ceq 'DanTheRealMan' -and
        $info.FileVersion -match '^0\.8\.6[678](\.0)?$'
}

function Get-ConsoleDigest([string]$Path) {
    $hash = [Security.Cryptography.SHA256Cng]::new()
    try {
        $stream = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose() }
    } finally { $hash.Dispose() }
}

function Save-ConsoleProof([string]$Root, [switch]$Required) {
    # In 0.8.66 through 0.8.68 setup wrote a second copy of exactly the same console. Check
    # before Inno overwrites beatneat.exe. A different program is left alone.
    $alias = Join-Path $Root 'mp3-cleaner.exe'
    $console = Join-Path $Root 'beatneat.exe'
    if (-not [IO.File]::Exists($alias) -or -not [IO.File]::Exists($console)) { return }
    Assert-PlainPath $alias
    Assert-PlainPath $console
    if (-not (Test-PreviousConsole $console)) {
        if ($Required) { throw 'Setup cannot identify the earlier BeatNeat command.' }
        return
    }
    $expected = Get-ConsoleDigest $console
    if ((Get-ConsoleDigest $alias) -ne $expected) {
        if ($Required) { throw 'The two BeatNeat commands do not match. Setup left this installation in place.' }
        return
    }
    if (-not $Required) { Assert-ConsoleRegistration $Root }
    $script:consoleProof = $expected
}

function Assert-ConsoleRegistration([string]$Root) {
    $registration = @(Read-Registration)
    $location = Registration-Value $registration 'InstallLocation'
    $uninstaller = ([string](Registration-Value $registration 'UninstallString')).Trim('"')
    if (-not $location -or (Full-Path $location) -ne $root -or
        -not $uninstaller -or (Split-Path -LiteralPath $uninstaller) -ne $root -or
        (Split-Path -Leaf $uninstaller) -notmatch '^unins[0-9]{3}\.exe$' -or
        -not [IO.File]::Exists($uninstaller)) {
        throw 'The BeatNeat registration changed. Setup left the earlier command alone.'
    }
    Assert-PlainPath $uninstaller
}

function Remove-PreviousConsole {
    $root = Full-Path $Destination
    Assert-ConsoleRegistration $root
    $alias = Join-Path $root 'mp3-cleaner.exe'
    Assert-PlainPath $alias
    foreach ($name in @('BeatNeat Desktop.exe', 'beatneat.exe')) {
        $path = Join-Path $root $name
        Assert-PlainPath $path
        if (-not [IO.File]::Exists($path)) { throw "The new program is missing: $path" }
    }
    if (-not [IO.File]::Exists($alias) -or -not (Test-PreviousConsole $alias)) { return }
    # Read, verify and retire one file through the same handle. A replaced,
    # redirected or shared file is never removed by a second path lookup.
    Add-Type -TypeDefinition @"
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.Win32.SafeHandles;

public static class SetupConsole {
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path, uint access, uint share,
        IntPtr security, uint creation, uint flags, IntPtr template);
    [StructLayout(LayoutKind.Sequential)]
    struct FileInfo {
        public uint attributes, c1, c2, a1, a2, w1, w2, volume, high, low, links, id1, id2;
    }
    [DllImport("kernel32", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfo info);
    [DllImport("kernel32", SetLastError=true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle file,
        int infoClass, ref byte disposition, uint size);

    public static void Retire(string path, string expected) {
        // GENERIC_READ | DELETE, FILE_SHARE_READ, OPEN_EXISTING, OPEN_REPARSE_POINT.
        using (var file = CreateFile(path, 0x80010000, 1, IntPtr.Zero, 3, 0x00200000, IntPtr.Zero)) {
            FileInfo info;
            if (file.IsInvalid || !GetFileInformationByHandle(file, out info))
                throw new Win32Exception();
            if (info.links != 1 || (info.attributes & 0x410) != 0) return;
            using (var input = new FileStream(file, FileAccess.Read))
            using (var hash = new SHA256Cng()) {
                string actual = BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "");
                if (!String.Equals(actual, expected, StringComparison.OrdinalIgnoreCase)) return;
                byte remove = 1;
                if (!SetFileInformationByHandle(file, 4, ref remove, 1)) throw new Win32Exception();
            }
        }
    }
}
"@
    [SetupConsole]::Retire($alias, $RetireDigest)
}

function Assert-RestoredRegistration {
    $active = @(Read-Registration)
    $location = Registration-Value $active 'InstallLocation'
    $command = [string](Registration-Value $active 'UninstallString')
    $root = Full-Path $Destination
    $uninstaller = Join-Path $root 'unins000.exe'
    Assert-PlainPath $uninstaller
    if (-not $location -or (Full-Path $location) -ne $root -or
        $command -notin @($uninstaller, ('"' + $uninstaller + '"')) -or
        -not [IO.File]::Exists($uninstaller)) {
        throw 'Installed apps does not point to the repaired BeatNeat installation.'
    }
    $exe = Join-Path $root 'BeatNeat Desktop.exe'
    Assert-PlainPath $exe
    if (-not [IO.File]::Exists($exe)) { throw 'The repaired desktop program is missing.' }
    Assert-RepairShortcut $Programs $exe
    if (-not $SkipDesktop) { Assert-RepairShortcut $Desktop $exe }
}

function Marker-Path($State) { return Join-Path $State.New '.beatneat-upgrade' }
function Held-Path($State) { return $State.Old + '.previous-' + $State.Nonce }

function Assert-Original($State, [string]$Directory) {
    Assert-PlainPath $Directory
    $exe = Join-Path $Directory 'MP3 Cleaner.exe'
    Assert-PlainPath $exe
    if (-not [IO.File]::Exists($exe) -or (Get-FileHash -LiteralPath $exe).Hash -ne $State.OldHash) {
        throw 'The old program changed after setup recorded it.'
    }
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            $item.Name -notmatch '^(MP3 Cleaner\.exe|_internal|unins[0-9]{3}\.(exe|dat|msg))$') {
            throw "The old program folder contains an entry outside the installed program: $($item.Name)"
        }
    }
}

function Move-OldLink($Entry) {
    $path = Shortcut-Path $Entry
    Assert-PlainPath $path
    if (-not [IO.File]::Exists($path) -or
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($path)) -ne $Entry.Before) {
        throw "The shortcut changed during setup: $path"
    }
    [IO.File]::Delete($path)
}

function Save-ProgramInventory($State, [string]$Stage) {
    # Scope this proof to the installed program. Never follow a junction or link.
    $files = @{}
    $pending = [Collections.Generic.Stack[string]]::new()
    $pending.Push($State.Old)
    while ($pending.Count) {
        foreach ($item in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Setup cannot verify a link in the old program: $($item.FullName)"
            }
            $name = $item.FullName.Substring($State.Old.Length + 1).Replace('\', '/')
            if ($item.PSIsContainer) {
                $pending.Push($item.FullName)
                $files[$name + '/'] = ''
                continue
            }
            if ($item.Extension -in @('.sqlite3', '.sqlite', '.db', '.flac', '.mp3', '.wav', '.m4a')) {
                throw "Setup found a data file in the old program: $($item.FullName)"
            }
            $files[$name] = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
    $signInHash = ''
    if ($State.StartupAfter) {
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $digest = $sha.ComputeHash([Convert]::FromBase64String($State.StartupAfter))
            $signInHash = [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
        } finally { $sha.Dispose() }
    }
    $info = @{
        Version = 1; Scope = $Scope; Nonce = $State.Nonce; SignInHash = $signInHash
        Old = $State.Old; New = $State.New; Files = $files
        SignIn = [bool]($State.Entries | Where-Object Slot -eq 'Startup')
    }
    $path = Join-Path $Stage '.beatneat-previous.json'
    Write-Atomic $path ([Text.Encoding]::UTF8.GetBytes((Quote-Json $info))) $false
}

function Assert-RepairLayout([string]$Root, [switch]$Unregistered) {
    $problem = 'Cannot verify the repair. Uninstall the older program in Installed apps, then run BeatNeat setup again.'
    if ($Unregistered) {
        $problem = 'The program folder contains unexpected or missing installation files.'
    }
    foreach ($item in Get-ChildItem -LiteralPath $Root -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Setup cannot use a redirected path: $($item.FullName)"
        }
        if ($Unregistered -and $item.Name -match '^unins' -and $item.Name -notmatch '^unins000\.(exe|dat|msg)$') {
            throw 'The program folder contains more than one uninstaller.'
        }
        if ($item.Name -notmatch '^(MP3 Cleaner\.exe|BeatNeat Desktop\.exe|beatneat\.exe|mp3-cleaner\.exe|_internal|unins[0-9]{3}\.(exe|dat|msg)|\.beatneat-previous\.json)$' -or
            $item.PSIsContainer -ne ($item.Name -eq '_internal')) {
            throw $problem
        }
    }
    $oldPresent = [IO.File]::Exists((Join-Path $Root 'MP3 Cleaner.exe'))
    if ($Unregistered) {
        if ($oldPresent) { throw 'Two different desktop programs occupy the same folder.' }
        foreach ($name in @('unins000.exe', 'unins000.dat')) {
            $path = Join-Path $Root $name
            if (-not [IO.File]::Exists($path) -or (Get-Item -LiteralPath $path -Force).Length -eq 0) {
                throw 'The BeatNeat uninstaller or its data file is missing or empty.'
            }
        }
    } elseif (-not $oldPresent) { throw $problem }
    foreach ($name in @('BeatNeat Desktop.exe', 'beatneat.exe')) {
        if (-not [IO.File]::Exists((Join-Path $Root $name))) { throw $problem }
    }
    $internal = Join-Path $Root '_internal'
    if (-not [IO.Directory]::Exists($internal)) { throw $problem }
    $hasFiles = $false
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push([IO.DirectoryInfo]::new($internal))
    while ($pending.Count) {
        foreach ($entry in $pending.Pop().EnumerateFileSystemInfos()) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Setup cannot use a redirected path: $($entry.FullName)"
            }
            if ($entry -is [IO.DirectoryInfo]) { $pending.Push($entry) }
            else { $hasFiles = $true }
        }
    }
    if ($Unregistered -and -not $hasFiles) { throw 'The BeatNeat runtime folder is empty.' }
}

function Get-RepairDigest([string]$Root) {
    # In-place downgrade with our shared AppId. The regular setup replaces _internal.
    # Only the retired executable can go. Setup replaces both shortcut icons in _internal.
    Assert-RepairLayout $Root
    $inventory = @($Root)
    foreach ($relative in $retiredFiles) {
        $path = Join-Path $Root $relative
        if ([IO.File]::Exists($path)) {
            $inventory += $relative, (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        }
    }
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($inventory -join '|'))
        return [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '')
    } finally { $hash.Dispose() }
}

function Invoke-Repair([string]$Root, [string]$Digest) {
    Assert-Stopped $Root
    $actual = Get-RepairDigest $Root
    if (-not $Digest) {
        [Console]::Out.WriteLine($actual)
        return
    }
    if ($Digest -notmatch '^[0-9a-f]{64}$' -or $actual -ne $Digest) {
        throw 'The previous program changed during setup. Run setup again to repair it.'
    }
    foreach ($relative in $retiredFiles) {
        $path = Join-Path $Root $relative
        Assert-PlainPath $path
        if ([IO.File]::Exists($path)) { [IO.File]::Delete($path) }
    }
}

function Assert-LaunchersIdle([string]$Root) {
    # Inno copies the desktop first. A busy server could otherwise block the
    # second copy after the desktop already belongs to the new version.
    foreach ($name in @('BeatNeat Desktop.exe', 'beatneat.exe', 'mp3-cleaner.exe')) {
        $path = Join-Path $Root $name
        Assert-PlainPath $path
        try {
            # Windows refuses write access to a loaded image, even in another
            # session. Open never creates or truncates a file. Write no bytes.
            $probe = [IO.File]::Open($path, [IO.FileMode]::Open,
                [IO.FileAccess]::Write, [IO.FileShare]::Read)
            $probe.Dispose()
        } catch [IO.FileNotFoundException] {
            # A repair can restore a missing command.
            continue
        } catch {
            throw "Setup cannot replace $name. Close BeatNeat, its status icon and its servers, then try again."
        }
    }
}

function Prepare-Upgrade {
    if ([IO.File]::Exists($receipt)) { throw 'Recover the earlier setup before starting again.' }
    $new = Full-Path $Destination
    Assert-PlainPath $new
    if ([IO.File]::Exists((Join-Path $new '.mp3-cleaner-install-root')) -or
        [IO.File]::Exists((Join-Path $new 'install.json'))) {
        throw 'This folder belongs to guided setup. Use guided setup there or choose an unused folder.'
    }
    $registration = @(Read-Registration)
    $location = Registration-Value $registration 'InstallLocation'
    $newExe = Join-Path $new 'BeatNeat Desktop.exe'
    Assert-PlainPath $newExe
    if ($Phase -eq 'Prepare' -and -not $location -and [IO.File]::Exists($newExe)) {
        Assert-UnregisteredInstall $new $newExe
        Assert-Stopped $new
        Assert-LaunchersIdle $new
        Read-Registration -RequireMissing
        [Console]::Out.WriteLine('restore-registration')
        return
    }
    $existingInstall = $location -and (Full-Path $location) -eq $new -and [IO.File]::Exists($newExe)
    if ($existingInstall -and $Phase -eq 'Prepare') {
        Assert-Stopped $new
        Assert-LaunchersIdle $new
        Save-ConsoleProof $new
    }
    Assert-NewShortcut (Join-Path $Programs 'BeatNeat.lnk') $newExe $existingInstall
    if (-not $SkipDesktop) {
        Assert-NewShortcut (Join-Path $Desktop 'BeatNeat.lnk') $newExe $existingInstall
    }
    if (-not $existingInstall -and [IO.Directory]::Exists($new)) {
        foreach ($item in Get-ChildItem -LiteralPath $new -Force) {
            if ($item.Name -ne '.beatneat-previous.json' -or $item.PSIsContainer -or
                ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'The selected program folder is not empty and is not a registered BeatNeat installation.'
            }
        }
    }
    if ($RepairDigest -and -not $existingInstall) { throw 'The program registration changed during repair. Run setup again.' }
    if (-not $location) { return }
    $old = Full-Path $location
    $oldExe = Join-Path $old 'MP3 Cleaner.exe'
    Assert-PlainPath $oldExe
    if (-not [IO.File]::Exists($oldExe)) {
        if ($RepairDigest) { throw 'The previous program changed during repair. Run setup again.' }
        return
    }
    $uninstaller = [string](Registration-Value $registration 'UninstallString')
    $uninstaller = $uninstaller.Trim('"')
    if ((Split-Path -LiteralPath $uninstaller) -ne $old -or
        (Split-Path -Leaf $uninstaller) -notmatch '^unins[0-9]{3}\.exe$' -or
        -not [IO.File]::Exists($uninstaller)) {
        throw 'Setup cannot verify the old installation registration.'
    }
    Assert-PlainPath $uninstaller
    if ($old -eq $new -and $existingInstall) {
        Invoke-Repair $old $RepairDigest
        return
    }
    if ($RepairDigest) { throw 'The program registration changed during repair. Run setup again.' }
    if ($old -eq $new -or $new.StartsWith($old + '\', 'OrdinalIgnoreCase') -or
        $old.StartsWith($new + '\', 'OrdinalIgnoreCase') -or (Test-Path -LiteralPath $new)) {
        throw 'Choose a separate, unused BeatNeat program folder.'
    }
    Assert-Stopped $old
    $entries = @(
        foreach ($slot in @('Programs', 'Startup')) { Snapshot-Link $slot '' $oldExe }
        if (-not $SkipDesktop) { Snapshot-Link 'Desktop' '' $oldExe }
        if ([IO.Directory]::Exists($Pins)) {
            Assert-PlainPath $Pins
            Get-ChildItem -File -LiteralPath $Pins -Filter 'MP3 Cleaner*.lnk' | ForEach-Object {
                if ($_.Name -match '^MP3 Cleaner(?: \([0-9]+\))?\.lnk$') {
                    Snapshot-Link 'Pin' $_.Name $oldExe
                }
            }
        }
    )
    $state = @{
        Version = 1; Stage = 'prepared'; Nonce = [Guid]::NewGuid().ToString('N')
        Old = $old; New = $new; OldHash = (Get-FileHash -LiteralPath $oldExe).Hash
        Reg = $registration; Entries = $entries; StartupAfter = $null; SkipDesktop = [bool]$SkipDesktop
    }
    Assert-Original $state $old
    if ($entries | Where-Object Slot -eq 'Startup') {
        $next = Join-Path $Startup 'BeatNeat automation server.lnk'
        Assert-PlainPath $next
        if (Test-Path -LiteralPath $next) { throw 'Another sign-in entry occupies the setup destination.' }
    }
    # Record everything before pausing sign-in or letting Inno write its new files and registration.
    Write-Receipt $state
    foreach ($entry in $entries) {
        if ($entry.Slot -eq 'Startup') {
            # The next desktop can offer this exact replacement after a crash, even before publish.
            $state.StartupAfter = Stage-Link $entry $newExe $newExe
            Write-Receipt $state
        }
    }
    $staged = $new + '.preparing-' + $state.Nonce
    Assert-PlainPath $staged
    [void](New-Item -ItemType Directory -Path $staged)
    Write-Atomic (Join-Path $staged '.beatneat-upgrade') ([Text.Encoding]::ASCII.GetBytes($state.Nonce)) $false
    Save-ProgramInventory $state $staged
    [IO.Directory]::Move($staged, $new)
    foreach ($entry in $entries) {
        if ($entry.Slot -eq 'Startup') { Move-OldLink $entry }
    }
}

function Stage-Link($Entry, [string]$Exe, [string]$Icon) {
    $temp = Join-Path $StateDirectory ([Guid]::NewGuid().ToString('N') + '.lnk')
    try {
        [IO.File]::WriteAllBytes($temp, [Convert]::FromBase64String($Entry.Before))
        $link = Shell-Link $temp
        $link.TargetPath = $Exe
        $link.WorkingDirectory = Split-Path -LiteralPath $Exe
        $link.IconLocation = $Icon
        $link.Save()
        return [Convert]::ToBase64String([IO.File]::ReadAllBytes($temp))
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

function Publish-Upgrade($State) {
    if ($State.Stage -ne 'prepared') { throw 'The program handoff is not ready to publish.' }
    $marker = Marker-Path $State
    Assert-PlainPath $marker
    if (-not [IO.File]::Exists($marker) -or [IO.File]::ReadAllText($marker) -ne $State.Nonce) {
        throw 'The new program folder changed after setup recorded it.'
    }
    $active = Registration-Value @(Read-Registration) 'InstallLocation'
    if (-not $active -or (Full-Path $active) -ne $State.New) {
        throw 'The new program registration is missing.'
    }
    Assert-Stopped $State.Old
    Assert-Original $State $State.Old
    $desktopExe = Join-Path $State.New 'BeatNeat Desktop.exe'
    $consoleExe = Join-Path $State.New 'beatneat.exe'
    foreach ($program in @($desktopExe, $consoleExe)) {
        Assert-PlainPath $program
        if (-not [IO.File]::Exists($program)) { throw "The new program is missing: $program" }
    }
    foreach ($entry in $State.Entries) {
        if ($entry.Slot -eq 'Pin') { $entry.After = Stage-Link $entry $desktopExe $desktopExe }
        if ($entry.Slot -eq 'Startup' -and -not $State.StartupAfter) {
            $State.StartupAfter = Stage-Link $entry $desktopExe $desktopExe
        }
    }
    $State.Stage = 'publishing'
    Write-Receipt $State
    [IO.Directory]::Move($State.Old, (Held-Path $State))
    foreach ($entry in $State.Entries) {
        if ($entry.Slot -eq 'Startup') { continue }
        if ($entry.Slot -eq 'Pin') {
            $path = Shortcut-Path $entry
            Assert-PlainPath $path
            if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($path)) -ne $entry.Before) {
                throw "The pinned shortcut changed during setup: $path"
            }
            Write-Atomic $path ([Convert]::FromBase64String($entry.After)) $true
        } else { Move-OldLink $entry }
    }
    if ($State.StartupAfter) {
        $next = Join-Path $Startup 'BeatNeat automation server.lnk'
        Assert-PlainPath $next
        Write-Atomic $next ([Convert]::FromBase64String($State.StartupAfter)) $false
    }
    $State.Stage = 'published'
    Write-Receipt $State
}

function Restore-Link($Entry) {
    $path = Shortcut-Path $Entry
    Assert-PlainPath $path
    $exists = [IO.File]::Exists($path)
    if ($exists) {
        $actual = [Convert]::ToBase64String([IO.File]::ReadAllBytes($path))
        if ($actual -eq $Entry.Before) { return }
        if ($actual -ne $Entry.After) {
            Write-Warning "Left a shortcut changed outside setup in place: $path"
            return
        }
    }
    Write-Atomic $path ([Convert]::FromBase64String($Entry.Before)) $exists
}

function Recover-Upgrade($State) {
    # A stale receipt is never authority to remove a new installation's sign-in link.
    $held = Held-Path $State
    if ([IO.Directory]::Exists($held)) {
        Assert-Original $State $held
        if (Test-Path -LiteralPath $State.Old) { throw 'The former program folder is in use.' }
    } else { Assert-Original $State $State.Old }
    $active = Registration-Value @(Read-Registration) 'InstallLocation'
    if ($active -and (Full-Path $active) -notin @($State.Old, $State.New)) {
        throw 'The registered install location changed during setup.'
    }
    $next = Join-Path $Startup 'BeatNeat automation server.lnk'
    Assert-PlainPath $next
    if ($State.StartupAfter -and [IO.File]::Exists($next) -and
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($next)) -eq $State.StartupAfter) {
        [IO.File]::Delete($next)
    }
    if ([IO.Directory]::Exists($held)) {
        [IO.Directory]::Move($held, $State.Old)
    }
    foreach ($entry in $State.Entries) { Restore-Link $entry }
    $folders = @($Programs)
    if (-not $State.SkipDesktop) { $folders += $Desktop }
    foreach ($folder in $folders) {
        $next = Join-Path $folder 'BeatNeat.lnk'
        if ([IO.File]::Exists($next)) {
            $link = Shell-Link $next
            if ($link.TargetPath -eq (Join-Path $State.New 'BeatNeat Desktop.exe') -and -not $link.Arguments) {
                [IO.File]::Delete($next)
            }
        }
    }
    Restore-Registration $State
    $marker = Marker-Path $State
    Assert-PlainPath $marker
    if ([IO.File]::Exists($marker) -and [IO.File]::ReadAllText($marker) -eq $State.Nonce) {
        [IO.Directory]::Move($State.New, ($State.New + '.interrupted-' + $State.Nonce))
    } else {
        $staged = $State.New + '.preparing-' + $State.Nonce
        $stagedMarker = Join-Path $staged '.beatneat-upgrade'
        Assert-PlainPath $stagedMarker
        if ([IO.File]::Exists($stagedMarker) -and [IO.File]::ReadAllText($stagedMarker) -eq $State.Nonce) {
            [IO.Directory]::Move($staged, ($State.New + '.interrupted-' + $State.Nonce))
        }
    }
    [IO.File]::Delete($receipt)
}

try {
    Assert-PlainPath $receipt
    Assert-ProtectedState $StateDirectory
    Assert-ProtectedState $receipt
    if ($Phase -eq 'Recover' -and -not [IO.File]::Exists($receipt)) { exit 0 }
    if ($RegistryFile) {
        $sandbox = (Split-Path -LiteralPath (Full-Path $StateDirectory)) + '\'
        foreach ($path in @($RegistryFile, $Programs, $Desktop, $Startup, $Pins, $Destination)) {
            if ($path -and -not (Full-Path $path).StartsWith($sandbox, 'OrdinalIgnoreCase')) {
                throw 'The registry fixture and its launch entries must share a temporary root.'
            }
        }
        Assert-PlainPath $RegistryFile
    }
    if ($RetireDigest -and ($Phase -ne 'Commit' -or $RetireDigest -notmatch '^[0-9a-f]{64}$' -or
            [IO.File]::Exists($receipt))) {
        throw 'Setup cannot verify this command retirement.'
    }
    if ($RestoreRegistration) {
        if ($Phase -ne 'Publish' -or [IO.File]::Exists($receipt)) {
            throw 'Setup cannot verify this registration repair.'
        }
        Assert-RestoredRegistration
    } elseif ($Phase -eq 'StartAfresh') {
        if ($ReceiptDigest -notmatch '^[0-9a-f]{64}$' -or
            (Get-FileHash -LiteralPath $receipt).Hash -ne $ReceiptDigest) {
            throw 'The earlier setup receipt changed. Open setup again.'
        }
        $archive = "upgrade-$Scope." + [Guid]::NewGuid().ToString('N') + '.previous.json'
        [IO.File]::Move($receipt, (Join-Path $StateDirectory $archive))
    } elseif ($Phase -eq 'Prepare' -or ($Phase -eq 'Commit' -and $RepairDigest)) {
        if ($Phase -eq 'Prepare' -and $RepairDigest) { throw 'Unexpected repair request.' }
        Prepare-Upgrade
    } elseif ([IO.File]::Exists($receipt)) {
        if ($Phase -eq 'Recover') { $attempt = (Get-FileHash -LiteralPath $receipt).Hash }
        $state = Get-Content -Encoding UTF8 -Raw -LiteralPath $receipt | ConvertFrom-Json
        if ($state.Version -ne 1 -or $state.Nonce -notmatch '^[a-f0-9]{32}$' -or
            $state.Stage -notin @('prepared', 'publishing', 'published', 'committed')) {
            throw 'The setup recovery receipt is invalid.'
        }
        Assert-PlainPath $state.Old
        Assert-PlainPath $state.New
        if ($Destination -and (Full-Path $Destination) -ne $state.New) {
            throw 'The program location does not match the setup receipt.'
        }
        if ($Phase -eq 'Publish') {
            Publish-Upgrade $state
        } elseif ($Phase -eq 'Commit') {
            if ($state.Stage -ne 'published') { throw 'The upgrade has not been published.' }
            $state.Stage = 'committed'
            Write-Receipt $state
        } elseif ($state.Stage -ne 'committed') {
            Recover-Upgrade $state
        }
        if ($state.Stage -eq 'committed') {
            $marker = Marker-Path $state
            if ([IO.File]::Exists($marker) -and [IO.File]::ReadAllText($marker) -eq $state.Nonce) {
                [IO.File]::Delete($marker)
            }
            [IO.File]::Delete($receipt)
            if ($Phase -eq 'Commit') { [Console]::Out.WriteLine($state.Nonce) }
        }
    }
    if ($RetireDigest) { Remove-PreviousConsole }
    # A refused setup returns only the reason, never a partial proof.
    if ($consoleProof) { [Console]::Out.WriteLine('retire-' + $consoleProof) }
    exit 0
} catch {
    if ($attempt) { [Console]::Out.WriteLine($attempt) }
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
