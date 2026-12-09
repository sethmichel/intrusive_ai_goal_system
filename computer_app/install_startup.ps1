# Installs how the Activity Tracker starts. Runs ActivityTracker.exe if it's been built (build_exe.py),
# otherwise launcher.py with pythonw.exe. No console window either way.
#
#   .\install_startup.ps1               normal (no lockdown):
#                                         - shell:startup "Activity Tracker.lnk": starts monitoring + tray at logon
#                                         - Start menu "Activity Tracker.lnk": searchable; --open starts it if it
#                                           isn't running and opens the window
#   .\install_startup.ps1 -Lockdown     LOCKDOWN (v1.5 part 1) -- run from an ADMIN PowerShell. In use on the PC.
#                                         - replaces the startup shortcut with a scheduled task "Activity Tracker"
#                                           that runs as you (not SYSTEM, not elevated) at logon and every minute,
#                                           and only starts the tracker if it isn't running (--watchdog). Startup
#                                           apps in Task Manager can't switch it off; disabling it needs admin.
#                                         - keeps the Start menu shortcut
#                                         Also set LOCKDOWN_ON_PC / LOCKDOWN_ON_LAPTOP = True in monitoring_system/Config.py (tray menu
#                                         gone, tampered browsers closed). See design_docs/v1.5_how_work_mode_works.md, "Turning on lockdown".
#   .\install_startup.ps1 -Uninstall    removes the shortcuts, and the task if there is one (that part needs admin)
#   add -DryRun to any of them to print what would happen without changing anything
#
# Turning it off for an update while locked down: in an admin PowerShell,
#   Disable-ScheduledTask -TaskName "Activity Tracker"   then end ActivityTracker.exe in Task Manager.
#   Enable-ScheduledTask -TaskName "Activity Tracker" afterwards (it starts within a minute).

param([switch]$Uninstall, [switch]$Lockdown, [switch]$DryRun)

$TaskName = "Activity Tracker"
$launcher = Join-Path $PSScriptRoot "launcher.py"
$exe = Join-Path $PSScriptRoot "dist\ActivityTracker\ActivityTracker.exe"
$icon = Join-Path $PSScriptRoot "icon.ico"
$startupLnk = Join-Path ([Environment]::GetFolderPath("Startup")) "Activity Tracker.lnk"
$startMenuLnk = Join-Path ([Environment]::GetFolderPath("Programs")) "Activity Tracker.lnk"

function Test-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-Task { Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }

if ($Uninstall) {
    foreach ($p in @($startupLnk, $startMenuLnk)) {
        if (Test-Path $p) {
            if ($DryRun) { Write-Host "would remove: $p" } else { Remove-Item $p; Write-Host "Removed: $p" }
        }
    }
    if (Get-Task) {
        if ($DryRun) { Write-Host "would unregister scheduled task '$TaskName'" }
        elseif (Test-Admin) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false; Write-Host "Removed scheduled task '$TaskName'." }
        else { Write-Warning "The scheduled task '$TaskName' is still there: removing it needs an admin PowerShell." }
    }
    Write-Host "If it's running now, end ActivityTracker.exe (or pythonw.exe) in Task Manager."
    exit 0
}

if ($Lockdown -and -not $DryRun -and -not (Test-Admin)) {
    Write-Error "-Lockdown has to be run from an admin PowerShell (so that turning the task off needs admin too)."
    exit 1
}

# ── what to run ──
if (Test-Path $exe) {
    $target = $exe
    $baseArgs = ""
    $iconSource = "$exe,0"
    Write-Host "Using $exe"
} else {
    # The python.exe / pythonw.exe on PATH may be stand-ins (the Python install manager's Python\bin\python.exe,
    # or WindowsApps aliases) that start the real one, so ask Python where it really is and point the
    # shortcuts/task at the real pythonw.exe beside it (signed by the PSF, so Smart App Control allows it).
    $pyOnPath = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if (-not $pyOnPath) { Write-Error "python.exe isn't on PATH. Install Python from python.org (it ships pythonw.exe)."; exit 1 }
    $python = (& $pyOnPath -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
    if (-not $python -or -not (Test-Path $python)) { Write-Error "Couldn't find the real python.exe behind $pyOnPath."; exit 1 }
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
    if (-not (Test-Path $pythonw)) { Write-Error "There's no pythonw.exe next to $python. Install Python from python.org (it ships pythonw.exe)."; exit 1 }
    # make sure that Python has the tray deps, otherwise it would fail at every login (with a popup, but still)
    & $python -c "import pystray, PIL" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "$python is missing the tray dependencies. Run:  `"$python`" -m pip install -r `"$(Join-Path $PSScriptRoot 'requirements.txt')`""
        exit 1
    }
    if (-not $DryRun) { & $python $launcher --write-icon $icon }  # same drawing as the tray icon
    $target = $pythonw
    $baseArgs = "`"$launcher`" "
    $iconSource = "$icon,0"
    Write-Host "Using $pythonw (build ActivityTracker.exe with build_exe.py to have it show under its own name)"
}

function New-Shortcut($path, $arguments, $description) {
    if ($DryRun) { Write-Host "would create: $path -> $target $arguments"; return }
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $target
    $lnk.Arguments = $arguments.Trim()
    $lnk.WorkingDirectory = $PSScriptRoot
    $lnk.IconLocation = $iconSource
    $lnk.Description = $description
    $lnk.Save()
    Write-Host "Installed: $path"
}

New-Shortcut $startMenuLnk "$baseArgs--open" "Activity Tracker: goals, work mode + monitoring data"

if (-not $Lockdown) {
    New-Shortcut $startupLnk $baseArgs "Activity Tracker: start monitoring + tray at login"
    if (Get-Task) { Write-Warning "The lockdown scheduled task '$TaskName' is still installed. Remove it with -Uninstall from an admin PowerShell if you meant to turn lockdown off." }
    Write-Host "Monitoring starts at every login. To open it now, search 'Activity Tracker' in the Start menu."
    exit 0
}

# ── lockdown: the once-a-minute scheduled task ──
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$userSid = $identity.User.Value
function Escape-Xml($text) { [Security.SecurityElement]::Escape($text) }
# SYSTEM + Administrators: full control. You (unelevated): read + run only, so disabling/deleting needs admin.
$sddl = "D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;$userSid)"
$taskXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Activity Tracker: starts the tracker at logon and restarts it within a minute if it stops. Only starts it if it isn't already running.</Description>
    <SecurityDescriptor>$sddl</SecurityDescriptor>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$(Escape-Xml $identity.Name)</UserId>
    </LogonTrigger>
    <TimeTrigger>
      <Repetition>
        <Interval>PT1M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$userSid</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$(Escape-Xml $target)</Command>
      <Arguments>$(Escape-Xml "$baseArgs--watchdog")</Arguments>
      <WorkingDirectory>$(Escape-Xml $PSScriptRoot)</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

if ($DryRun) {
    Write-Host "would remove the startup shortcut (the task replaces it): $startupLnk"
    Write-Host "would register scheduled task '$TaskName':"
    Write-Host $taskXml
    exit 0
}
Register-ScheduledTask -TaskName $TaskName -Xml $taskXml -Force | Out-Null
Write-Host "Registered scheduled task '$TaskName' (logon + every minute, runs as you, not elevated)."
if (Test-Path $startupLnk) { Remove-Item $startupLnk; Write-Host "Removed the startup shortcut (the task replaces it): $startupLnk" }
Write-Host "Lockdown restart task is on. Remember LOCKDOWN_ON_PC / LOCKDOWN_ON_LAPTOP = True (this machine's) in monitoring_system/Config.py for the rest."
