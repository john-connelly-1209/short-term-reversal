<#
.SYNOPSIS
    Register (or remove) the Windows scheduled task that generates the daily
    order ticket.

.DESCRIPTION
    Creates a weekday task that runs scripts\daily_signal.ps1 after the US
    close. Re-running replaces the existing registration, so this file -- not
    the Task Scheduler GUI -- is the source of truth for the schedule.

    The machine runs on US Eastern time, so the trigger time is market time and
    Windows handles the DST shift; nothing needs adjusting twice a year.

    Runs under the current user with an interactive logon, which needs no stored
    password and no elevation, but only fires while that user is logged on.

    StartWhenAvailable is deliberately NOT set, and that is the one place this
    differs from the Gex_calc registration. There, a catch-up run still archives
    something useful. Here a catch-up that fires the next morning would generate
    a ticket for an open that has already passed -- the tool refuses it, so the
    catch-up could only ever produce a refusal in the log. The honest signal is
    a task that simply did not run that day.

.PARAMETER At
    Local (Eastern) time of day to run. Default 17:00, ninety minutes after the
    close: late enough that yfinance has settled the daily bar, early enough to
    leave the evening to review the basket before the next open.

.PARAMETER Equity
    Live account equity the basket is sized against. Re-run this script whenever
    the account value moves materially -- the task stores the number, and a
    stale one silently mis-sizes every order.

.PARAMETER Unregister
    Remove the task instead of creating it.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1
    powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1 -At 17:30 -Equity 125000
    powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1 -Unregister
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'STREV Daily Order Ticket',
    [ValidateSet('A', 'B')]
    [string]$Universe = 'A',
    [double]$Equity = 100000,
    [datetime]$At = '17:00',
    [string]$ProjectRoot,
    [switch]$Unregister
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# $PSScriptRoot is not populated during parameter binding under `-File`; resolve
# it in the body so this works however it is invoked.
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed scheduled task '$TaskName'."
    return
}

$scriptPath = Join-Path $ProjectRoot 'scripts\daily_signal.ps1'
if (-not (Test-Path $scriptPath)) { throw "cannot find $scriptPath" }

$argumentList = @(
    '-NoProfile'
    '-NonInteractive'
    '-ExecutionPolicy', 'Bypass'
    '-File', "`"$scriptPath`""
    '-Universe', $Universe
    '-Equity', ([string]$Equity)
) -join ' '

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument $argumentList -WorkingDirectory $ProjectRoot

$trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 `
    -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $At

# No StartWhenAvailable: see the .DESCRIPTION note. A missed evening is a missed
# day, and that is the correct outcome -- a late catch-up can only generate a
# ticket the tool will refuse as stale.
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal `
    -Description "Generates the next session's short-term-reversal order ticket into live_tickets\ after the US close (universe $Universe, equity `$$Equity). Writes a ticket only -- it never places an order, and fills are logged by hand because a fill price and its true timestamp cannot be reconstructed." `
    -Force | Out-Null

$info = Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo
Write-Output "Registered '$TaskName' for universe $Universe at $($At.ToString('HH:mm')) Eastern, Mon-Fri."
Write-Output "Equity assumed: `$$Equity  (re-run this script when the account value moves)"
Write-Output "Next run: $($info.NextRunTime)"
Write-Output ""
Write-Output "The task writes a ticket; it does not trade. Each morning:"
Write-Output "  1. review live_tickets\ticket_<date>_U$Universe.csv"
Write-Output "  2. trade it at the open"
Write-Output "  3. python backtest.py live-log-fills --ticket ticket_<date>_U$Universe.csv"
