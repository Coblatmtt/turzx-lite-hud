#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet("help", "takeover", "flip", "reset", "restore")]
    [string]$Action = "help"
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = $PSScriptRoot
$Main = Join-Path $Root "main.py"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Pythonw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$StateDir = Join-Path $env:LOCALAPPDATA "TurzxLiteHud"
$Journal = Join-Path $StateDir "install.json"
$Startup = [Environment]::GetFolderPath("Startup")
$TaskName = "TempMonitor_8"
$SystemDir = [Environment]::SystemDirectory

function Invoke-HudPython([string[]]$Options) {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "Create .venv and install requirements.txt first. See README."
    }
    & $Python $Main @Options
    if ($LASTEXITCODE -ne 0) { throw "HUD command failed ($LASTEXITCODE)." }
}

function Invoke-SystemTool([string]$Name, [string]$Arguments) {
    # Never elevate this script, the renderer, or an interpreter.
    if ($Name -notin @('schtasks.exe', 'pnputil.exe')) { throw "Unexpected tool" }
    $proc = Start-Process -FilePath (Join-Path $SystemDir $Name) -ArgumentList $Arguments `
        -WorkingDirectory $SystemDir -WindowStyle Hidden -Verb RunAs -Wait -PassThru
    if ($proc.ExitCode -ne 0) { throw "$Name failed ($($proc.ExitCode))." }
}

function Get-VendorState {
    $tasks = @(Get-ScheduledTask -TaskPath '\' -ErrorAction Stop |
        Where-Object { $_.TaskName -eq $TaskName })
    if ($tasks.Count -eq 0) {
        return [pscustomobject]@{ Found=$false; Enabled=$false; Running=$false; Target='' }
    }
    $task = $tasks[0]
    if (@($task.Actions).Count -ne 1) { throw "Unexpected task actions. Use manual mode." }
    $target = [Environment]::ExpandEnvironmentVariables($task.Actions[0].Execute.Trim('"'))
    if ($target -notmatch '^[a-zA-Z]:\\' -or
        [IO.Path]::GetFileName($target) -ne 'TURZX.exe' -or
        -not (Test-Path -LiteralPath $target -PathType Leaf)) {
        throw "Cannot verify the official task executable. Use manual mode."
    }
    $running = $task.State -eq 'Running'
    return [pscustomobject]@{ Found=$true; Enabled=[bool]$task.Settings.Enabled
        Running=$running; Target=$target }
}

function Confirm-VendorTask($Original) {
    $now = Get-VendorState
    if (-not $now.Found -or $now.Target -ne $Original.Target) {
        throw "Task changed. Review TempMonitor_8 before restoring."
    }
    return $now
}

function Set-VendorTask([string]$Mode, $Original) {
    $null = Confirm-VendorTask $Original
    $parameters = switch ($Mode) {
        "disable" { '/Change /TN "\TempMonitor_8" /Disable' }
        "enable"  { '/Change /TN "\TempMonitor_8" /Enable' }
        "end"     { '/End /TN "\TempMonitor_8"' }
        "run"     { '/Run /TN "\TempMonitor_8"' }
        default   { throw "Invalid task action" }
    }
    Invoke-SystemTool 'schtasks.exe' $parameters
    for ($i=0; $i -lt 24; $i++) {
        Start-Sleep -Milliseconds 250
        $now = Confirm-VendorTask $Original
        if (($Mode -eq 'disable' -and -not $now.Enabled) -or
            ($Mode -eq 'enable' -and $now.Enabled) -or
            ($Mode -eq 'run' -and $now.Running) -or
            ($Mode -eq 'end' -and -not $now.Running)) { return }
    }
    throw "Task did not reach the requested state ($Mode)."
}

function Get-Journal {
    $record = Get-Content -Raw -LiteralPath $Journal -Encoding UTF8 | ConvertFrom-Json
    if ($record.Tag -cnotmatch '^[a-f0-9]{32}$' -or $record.Main -ne $Main -or
        $record.Version -ne 1) {
        throw "This install belongs to a different folder or version. Restore it there first."
    }
    return $record
}

function New-Journal($Vendor) {
    $record = [pscustomobject]@{ Version=1; Main=$Main; Tag=[guid]::NewGuid().ToString("N")
        Vendor=$Vendor }
    $temp = Join-Path $StateDir ($record.Tag + '.tmp')
    [IO.File]::WriteAllText($temp, ($record | ConvertTo-Json -Depth 5), [Text.Encoding]::UTF8)
    [IO.File]::Move($temp, $Journal)
    return $record
}

function Get-ShortcutPath($Record) {
    if (-not $Startup) { throw "Windows Startup folder unavailable." }
    return Join-Path $Startup ("TURZX Lite HUD " + $Record.Tag + ".lnk")
}

function Get-LaunchArguments($Record) {
    return ('"{0}" --display --managed {1}' -f $Main, $Record.Tag)
}

function Add-Shortcut($Record) {
    $path = Get-ShortcutPath $Record
    if (Test-Path -LiteralPath $path) { throw "Startup shortcut already exists." }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
    $link.TargetPath = $Pythonw
    $link.WorkingDirectory = $Root
    $link.Arguments = Get-LaunchArguments $Record
    $link.Save()
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Shortcut not saved." }
}

function Remove-Shortcut($Record) {
    $path = Get-ShortcutPath $Record
    if (Test-Path -LiteralPath $path) {
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
        if ($link.Arguments -ne (Get-LaunchArguments $Record) -or $link.TargetPath -ne $Pythonw) {
            throw "Shortcut changed externally. Check it before restoring."
        }
        Remove-Item -LiteralPath $path -Force
    }
}

function Get-HudStatus($Record) {
    $file = Join-Path $StateDir ($Record.Tag + '.json')
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    try {
        $info = Get-Content -LiteralPath $file -Encoding UTF8 -Raw | ConvertFrom-Json
    } catch [System.IO.FileNotFoundException] { return $null }
    $processId = [int]$info.pid
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$processId"
    if (-not $proc) { return $null }
    if ($proc.Name -ne "pythonw.exe" -or -not $proc.CommandLine -or
        -not $proc.CommandLine.Replace('"','').EndsWith((Get-LaunchArguments $Record).Replace('"',''), [StringComparison]::OrdinalIgnoreCase)) {
        throw "Cannot verify the managed process."
    }
    return $info
}

function Stop-Hud($Record) {
    $stopFile = Join-Path $StateDir ($Record.Tag + '.stop')
    if ($null -ne (Get-HudStatus $Record)) {
        [IO.File]::WriteAllText($stopFile,'stop')
        for ($i=0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 250
            if ($null -eq (Get-HudStatus $Record)) { return }
        }
        throw "HUD did not acknowledge stop. Close the HUD before retrying."
    }
}

function Start-Hud($Record) {
    $stopFile = Join-Path $StateDir ($Record.Tag + '.stop')
    if (Test-Path -LiteralPath $stopFile) { Remove-Item -LiteralPath $stopFile }
    $proc = Start-Process -FilePath $Pythonw -ArgumentList (Get-LaunchArguments $Record) `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    for ($i=0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 250
        $status = Get-HudStatus $Record
        if ($null -ne $status -and $status.state -eq 'ready') { return }
        if ($proc.HasExited) { break }
    }
    # Also cover a launch delayed before the Python interpreter opened its status file.
    [IO.File]::WriteAllText($stopFile,'stop')
    throw "No first-frame confirmation. Run main.py --doctor from the terminal."
}

function Restore-Installation($Record) {
    Remove-Shortcut $Record
    Stop-Hud $Record
    $original = $Record.Vendor
    if ($original.Found -and $original.Enabled) {
        $now = Confirm-VendorTask $original
        if ($original.Enabled -and -not $now.Enabled) { Set-VendorTask enable $original }
        if ($original.Running -and -not (Confirm-VendorTask $original).Running) {
            Set-VendorTask run $original
        }
    }
    Remove-Item -LiteralPath $Journal -Force
    Write-Host "Managed startup removed. Recorded task settings restored."
}

function Install-Hud {
    if (Test-Path -LiteralPath $Journal) {
        throw "Install snapshot already exists. Run restore before another takeover."
    }
    if (-not $Startup -or (Test-Path -LiteralPath (Join-Path $Startup 'TURZX_Lite_HUD.vbs'))) {
        throw "Check the Startup folder and remove any legacy HUD launcher first."
    }
    if (-not (Test-Path -LiteralPath $Pythonw -PathType Leaf)) { throw "Missing .venv pythonw." }
    Invoke-HudPython @('--doctor')
    $vendor = Get-VendorState
    if ($vendor.Running -and -not $vendor.Enabled) {
        throw "A disabled task is still running. Close the vendor app manually first."
    }
    if ((Get-Process -Name TURZX -ErrorAction SilentlyContinue) -and -not $vendor.Running) {
        throw "Close the manually started TURZX app before takeover."
    }
    $record = New-Journal $vendor
    try {
        if ($vendor.Running) { Set-VendorTask end $vendor }
        if ($vendor.Enabled) { Set-VendorTask disable $vendor }
        if (Get-Process -Name TURZX -ErrorAction SilentlyContinue) {
            throw "TURZX is still running. Close it before retrying."
        }
        Start-Hud $record
        Add-Shortcut $record
        Write-Host "First frame written. Current-user startup enabled."
    } catch {
        $reason = $_.Exception.Message
        try { Restore-Installation $record }
        catch { throw "$reason Rollback incomplete. Run restore again. $($_.Exception.Message)" }
        throw $reason
    }
}


function Restart-Panel {
    if ([Environment]::OSVersion.Version.Build -lt 19041) {
        throw "Device restart requires Windows 10 version 2004 or later."
    }
    $devices = @(Get-PnpDevice -PresentOnly | Where-Object {
        $_.InstanceId -match '^USB\\VID_1CBE&PID_0080\\[a-z0-9_.&-]+$'
    })
    if (-not $devices.Count) { throw "No matching panel found." }
    $index = 0
    if ($devices.Count -gt 1) {
        for ($i=0; $i -lt $devices.Count; $i++) {
            $location = Get-PnpDeviceProperty -InstanceId $devices[$i].InstanceId -KeyName DEVPKEY_Device_LocationInfo
            Write-Host "[$i] $($devices[$i].FriendlyName) $($location.Data)"
        }
        $reply = Read-Host 'Select one panel by number'
        if ($reply -notmatch '^\d+$' -or [int]$reply -ge $devices.Count) { throw "Invalid index." }
        $index = [int]$reply
    }
    $deviceId = $devices[$index].InstanceId
    $record = $null
    $restart = $false
    if (Test-Path -LiteralPath $Journal) {
        $record = Get-Journal
        $restart = $null -ne (Get-HudStatus $record)
        if ($restart) { Stop-Hud $record }
    }
    try {
        Invoke-SystemTool 'pnputil.exe' ('/restart-device "{0}"' -f $deviceId)
        $ok = $false
        for ($i=0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            $dev = Get-PnpDevice -PresentOnly -InstanceId $deviceId -ErrorAction SilentlyContinue
            if ($dev -and $dev.Status -eq 'OK') { $ok = $true; break }
        }
        if (-not $ok) { throw "Device did not return to OK state." }
    } finally {
        if ($restart) { Start-Hud $record }
    }
    Write-Host "The selected panel reports OK."
}

if ($MyInvocation.InvocationName -eq '.') { return }
if ($Action -eq 'help') {
    Write-Host "Usage: manage_turzx.ps1 -Action takeover | flip | reset | restore"
    exit 0
}
try {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Use a standard, non-elevated terminal. Only system tools request elevation."
    }
    if ($Action -eq 'flip') {
        Invoke-HudPython @('--flip')
        exit 0
    }
    [IO.Directory]::CreateDirectory($StateDir) | Out-Null
    $lock = [IO.File]::Open((Join-Path $StateDir 'manage.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        switch ($Action) {
            'takeover' { Install-Hud }
            'reset' { Restart-Panel }
            'restore' {
                if (Test-Path -LiteralPath $Journal) { Restore-Installation (Get-Journal) }
                else { Write-Host "No recorded installation. Nothing changed." }
            }
        }
    } finally { $lock.Dispose() }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
