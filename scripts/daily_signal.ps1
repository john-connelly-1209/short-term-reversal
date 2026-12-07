<#
.SYNOPSIS
    Generate the next session's order ticket, unattended.

.DESCRIPTION
    The wrapper around `backtest.py live-signal`, driven by Windows Task
    Scheduler after the US close.

    Why after the close, and not in the morning: the ticket is built from the
    session that has just finished, held over the skip day, and traded at the
    NEXT open. Run pre-open instead and the tool would still work, but it would
    name an entry that is hours away rather than one you can prepare for.

    Behaviour that matters for an unattended job:

    * Idempotent. `live-signal` refuses to overwrite an existing ticket, so a
      re-run on the same evening logs "already exists" and exits 0. Nothing is
      regenerated over a ticket that may already carry fills.
    * Fail-CLOSED trading-day guard -- the opposite of Gex_calc's. There, a
      missed day is a permanent hole in an unrepeatable dataset, so any doubt
      proceeds. Here the data is yfinance daily bars that will still be there
      tomorrow, and the cost of acting on doubt is a real order placed into a
      market that was closed. Nothing is lost by skipping; something is lost by
      guessing. On a holiday the signal simply does not move.
    * Never places an order. It writes a ticket and stops. Execution and the
      fill log stay manual, because a fill price and its true timestamp cannot
      be reconstructed and must not be invented.
    * Appends to a monthly log so a silent failure is visible after the fact.

.PARAMETER Universe
    A (liquid, the default) or B. Universe B is research-only until the
    competition platform confirms sub-$5 shorting is permitted -- see
    findings.md section 9.

.PARAMETER Equity
    Live account equity the basket is sized against. This is the number that
    must track the real account; a stale value silently mis-sizes every order.

.PARAMETER Python
    Interpreter with the project's dependencies. Defaults to the one this
    project runs under.

.EXAMPLE
    powershell -File scripts\daily_signal.ps1
    powershell -File scripts\daily_signal.ps1 -Universe A -Equity 125000
#>
[CmdletBinding()]
param(
    [ValidateSet('A', 'B')]
    [string]$Universe = 'A',
    [double]$Equity = 100000,
    [string]$ProjectRoot,
    [string]$Python = 'C:\Users\jconn\AppData\Local\Python\pythoncore-3.14-64\python.exe',
    [switch]$IgnoreTradingDayCheck
)

Set-StrictMode -Version Latest

# $PSScriptRoot is empty while parameter defaults are being bound under
# `powershell -File`, which is exactly how Task Scheduler invokes this. Resolve
# the location here in the body instead, where $MyInvocation is populated.
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}

if (-not (Test-Path $Python)) { $Python = 'python' }

$logDir = Join-Path $ProjectRoot 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir ("live-signal-{0}.log" -f (Get-Date -Format 'yyyy-MM'))

function Write-Log {
    <#
        Write-Host, not Write-Output: Write-Output would put every log line on
        the success stream, so a function that logs would return its messages
        alongside its actual value. That is the bug that made Gex_calc's
        Test-TradingDay return a truthy array instead of $false.
    #>
    param([string]$Message)
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss K'), $Message
    Add-Content -Path $logFile -Value $line -Encoding utf8
    Write-Host $line
}

function Invoke-Native {
    <#
        Run the interpreter and capture both streams as plain text.

        In-process `2>&1` is not usable here: PowerShell 5.1 wraps each native
        stderr line in an ErrorRecord and stamps the log with NativeCommandError
        boilerplate. yfinance writes progress and delisting warnings to stderr,
        so a successful run would be buried in that noise and $? would lie.
    #>
    param([string[]]$Arguments)

    $outFile = [IO.Path]::GetTempFileName()
    $errFile = [IO.Path]::GetTempFileName()
    try {
        $quoted = $Arguments | ForEach-Object {
            if ($_ -match '\s') { '"{0}"' -f $_ } else { $_ }
        }
        $proc = Start-Process -FilePath $Python -ArgumentList $quoted `
            -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $outFile -RedirectStandardError $errFile

        $stdout = (Get-Content $outFile -Raw)
        $stderr = (Get-Content $errFile -Raw)
        $combined = @($stdout, $stderr | Where-Object { $_ }) -join "`n"
        return [pscustomobject]@{
            Stdout   = $stdout
            Stderr   = $stderr
            Output   = $combined   # for logging only -- never parse this
            ExitCode = $proc.ExitCode
        }
    } finally {
        Remove-Item $outFile, $errFile -ErrorAction SilentlyContinue
    }
}

function Test-TradingDay {
    <#
        True only when today's session is confirmed to have happened.

        Fail-CLOSED, unlike the Gex_calc twin of this function. A ticket
        generated on a holiday would be built from a stale row and would name an
        entry open that does not exist; acting on it places real orders. The
        asymmetry runs the other way from the snapshot job: skipping costs
        nothing, because the same bars are still there tomorrow.
    #>
    param([string]$Ticker = 'SPY')

    $probe = @'
import sys
import yfinance as yf
bars = yf.Ticker(sys.argv[1]).history(period="7d", interval="1d")
if bars is None or bars.empty:
    print("UNKNOWN")
else:
    print(bars.index[-1].date().isoformat())
'@
    $probeFile = Join-Path $env:TEMP ("strev_trading_day_{0}.py" -f [guid]::NewGuid())
    try {
        Set-Content -Path $probeFile -Value $probe -Encoding utf8
        $result = Invoke-Native @($probeFile, $Ticker)
        # Parse stdout only. yfinance chatters on stderr, and folding that in
        # made the last line an error message rather than the date.
        $answer = ($result.Stdout -split "`r?`n" |
            Where-Object { $_.Trim() } |
            Select-Object -Last 1)
        $answer = if ($answer) { $answer.Trim() } else { 'UNKNOWN' }

        if ($result.ExitCode -ne 0 -or $answer -eq 'UNKNOWN') {
            Write-Log "trading-day check inconclusive (exit $($result.ExitCode)); skipping - a ticket built on doubt becomes a real order"
            return $false
        }
        $today = (Get-Date).ToString('yyyy-MM-dd')
        if ($answer -eq $today) { return $true }

        Write-Log "last $Ticker daily bar is $answer, not $today - market closed today, or the feed has not updated yet"
        return $false
    } catch {
        Write-Log "trading-day check failed ($($_.Exception.Message)); skipping"
        return $false
    } finally {
        Remove-Item $probeFile -ErrorAction SilentlyContinue
    }
}

# --------------------------------------------------------------------------

Set-Location $ProjectRoot
Write-Log "=== live-signal starting: universe $Universe, equity `$$Equity ==="

if (-not $IgnoreTradingDayCheck) {
    if (-not (Test-TradingDay)) {
        Write-Log "no session today - no ticket generated (use -IgnoreTradingDayCheck to force)"
        Write-Log "=== done (skipped) ==="
        exit 0
    }
}

$run = Invoke-Native @('backtest.py', 'live-signal',
                       '--universe', $Universe,
                       '--equity', ([string]$Equity))
foreach ($line in ($run.Output -split "`r?`n")) {
    if ($line.Trim()) { Write-Log $line }
}

if ($run.ExitCode -eq 0) {
    Write-Log "ticket written - fill in fill_price and fill_timestamp after trading the open, then: python backtest.py live-log-fills --ticket <name>"
    Write-Log "=== done ==="
    exit 0
}

# Exit 2 is the deliberate refusal path (stale ticket, or one that already
# exists). It is not a crash and must not read like one in the log, or a real
# failure will be lost among the noise of expected refusals.
if ($run.ExitCode -eq 2) {
    Write-Log "refused to write a ticket (see message above) - this is a guard firing, not a crash"
    Write-Log "=== done (refused) ==="
    exit 0
}

Write-Log "FAILED with exit code $($run.ExitCode)"
Write-Log "=== done with failure ==="
exit 1
