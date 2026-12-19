# No Pester dependency. Replace all Windows mutation points with in-memory doubles.
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'manage_turzx.ps1')
$StateDir = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($StateDir) | Out-Null
$Startup = $StateDir
$Pythonw = Join-Path $StateDir 'standin.exe'
$Journal = Join-Path $StateDir 'install.json'
[IO.File]::WriteAllText($Pythonw, '')
function Assert-Test($Condition, $Message) { if (-not $Condition) { throw $Message } }
function Invoke-HudPython([string[]]$Options) { Assert-Test ($Options[0] -eq '--doctor') 'Expected a preflight' }
function Get-Process { return $null }
function Get-VendorState {
    return [pscustomobject]@{Found=$script:found; Running=$script:running
        Enabled=$script:enabled; Target='TURZX.exe'}
}
function Invoke-SystemTool($Name, $Arguments) {
    Assert-Test ($Name -eq 'schtasks.exe') 'Unexpected system command'
    if ($Arguments -match '/Disable') { $script:enabled = $false }
    elseif ($Arguments -match '/Enable') { $script:enabled = $true }
    elseif ($Arguments -match '/End') { $script:running = $false }
    elseif ($Arguments -match '/Run') { $script:running = $true }
    else { throw 'Unexpected task operation' }
}
function Start-Sleep {}
function Start-Hud($Record) {
    if ($script:failLaunch) { throw 'Simulated timeout' }
    $script:live = $true
}
function Stop-Hud($Record) { $script:live = $false }
function Add-Shortcut($Record) { $script:shortcut = $true }
function Remove-Shortcut($Record) { $script:shortcut = $false }
try {
    foreach ($case in @('running', 'disabled', 'missing', 'idle', 'timeout')) {
        $script:found = $case -ne 'missing'
        $script:enabled = $case -in @('running','timeout','idle')
        $script:running = $case -in @('running','timeout')
        $script:failLaunch = $case -eq 'timeout'
        $script:shortcut = $false
        $script:live = $false
        $before = Get-VendorState
        $failed = $false
        try { Install-Hud }
        catch {
            if ($_.Exception.Message -ne 'Simulated timeout') { throw }
            $failed = $true
        }
        Assert-Test ($failed -eq $script:failLaunch) 'Incorrect launch status'
        if (-not $failed) {
            Assert-Test ($script:live -and $script:shortcut -and -not $script:enabled) 'Takeover failed'
            Restore-Installation (Get-Journal)
        }
        Assert-Test (-not $script:live -and -not $script:shortcut) 'Unexpected startup'
        Assert-Test ($script:enabled -eq $before.Enabled) 'Enable state mismatch'
        Assert-Test ($script:running -eq $before.Running) 'Running state mismatch'
        Assert-Test (-not (Test-Path -LiteralPath $Journal)) 'Unconsumed snapshot'
        Write-Host "OK: $case"
    }
} finally {
    if (Test-Path -LiteralPath $Journal) { Remove-Item -LiteralPath $Journal }
    Remove-Item -LiteralPath $Pythonw
    [IO.Directory]::Delete($StateDir, $false)
}
