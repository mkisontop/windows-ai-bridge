#Requires -Version 5.1
<#
.SYNOPSIS
    Windows AI Bridge uninstaller. Removes scheduled tasks, processes,
    and the C:\ai-agent\ directory.

.PARAMETER RemoveOpenSSH
    Also stop sshd and remove the OpenSSH.Server Windows capability.

.PARAMETER RemovePython
    Also winget-uninstall Python 3.12.
#>

param(
    [switch]$RemoveOpenSSH,
    [switch]$RemovePython
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"

# Hard-coded path. Do NOT accept this as a parameter.
$InstallRoot = "C:\ai-agent"
$ServiceTask = "WindowsAIBridge-Service"
$DesktopTask = "WindowsAIBridge-Desktop"

function Test-Administrator {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Info {
    param([string]$Message)
    Write-Host "    $Message" -ForegroundColor Gray
}

if (-not (Test-Administrator)) {
    Write-Host "ERROR: must be run as Administrator." -ForegroundColor Red
    exit 1
}

$removed = New-Object System.Collections.ArrayList

# --- Step 1: Stop & unregister scheduled tasks ----------------------------

Write-Step "Stopping and unregistering scheduled tasks"
foreach ($t in @($ServiceTask, $DesktopTask)) {
    $task = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
    if ($task) {
        try { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue } catch { }
        try {
            Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction Stop
            Write-Info "Removed task: $t"
            [void]$removed.Add("scheduled task '$t'")
        } catch {
            Write-Info "Could not remove task ${t}: $($_.Exception.Message)"
        }
    } else {
        Write-Info "Task not present: $t"
    }
}

# --- Step 2: Kill bridge python processes ---------------------------------

Write-Step "Killing running bridge processes"
$killed = 0
try {
    $procs = Get-CimInstance -ClassName Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine -match "windows_bridge\.py") {
            try {
                Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
                Write-Info "Killed PID $($p.ProcessId)"
                $killed++
            } catch {
                Write-Info "Could not kill PID $($p.ProcessId): $($_.Exception.Message)"
            }
        }
    }
} catch {
    Write-Info "Process enumeration failed: $($_.Exception.Message)"
}
if ($killed -gt 0) {
    [void]$removed.Add("$killed bridge python process(es)")
} else {
    Write-Info "No matching processes found."
}

# --- Step 3: Remove install directory -------------------------------------

Write-Step "Removing $InstallRoot"
if (Test-Path $InstallRoot) {
    try {
        Remove-Item -Path $InstallRoot -Recurse -Force -ErrorAction Stop
        Write-Info "Deleted $InstallRoot"
        [void]$removed.Add("directory $InstallRoot")
    } catch {
        Write-Host "    ERROR removing ${InstallRoot}: $($_.Exception.Message)" -ForegroundColor Red
    }
} else {
    Write-Info "Not present: $InstallRoot"
}

# --- Step 4: Optional OpenSSH removal -------------------------------------

if ($RemoveOpenSSH) {
    Write-Step "Removing OpenSSH Server"
    try {
        if ((Get-Service sshd -ErrorAction SilentlyContinue)) {
            Stop-Service sshd -Force -ErrorAction SilentlyContinue
            Set-Service -Name sshd -StartupType Disabled -ErrorAction SilentlyContinue
            Write-Info "Stopped & disabled sshd."
        }
        $cap = Get-WindowsCapability -Online -Name "OpenSSH.Server*" | Select-Object -First 1
        if ($cap -and $cap.State -eq "Installed") {
            Remove-WindowsCapability -Online -Name $cap.Name -ErrorAction Stop | Out-Null
            Write-Info "Removed capability $($cap.Name)."
            [void]$removed.Add("OpenSSH.Server capability")
        } else {
            Write-Info "OpenSSH.Server already absent."
        }
        $rule = Get-NetFirewallRule -Name "sshd" -ErrorAction SilentlyContinue
        if ($rule) {
            Remove-NetFirewallRule -Name "sshd" -ErrorAction SilentlyContinue
            Write-Info "Removed firewall rule 'sshd'."
        }
    } catch {
        Write-Host "    OpenSSH removal error: $($_.Exception.Message)" -ForegroundColor Yellow
    }
} else {
    Write-Info "OpenSSH retained (use -RemoveOpenSSH to remove)."
}

# --- Step 5: Optional Python removal --------------------------------------

if ($RemovePython) {
    Write-Step "Uninstalling Python 3.12 via winget"
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        Write-Host "    winget not available; skipping." -ForegroundColor Yellow
    } else {
        try {
            & winget uninstall --id Python.Python.3.12 --silent --accept-source-agreements 2>&1 | Out-Host
            if ($LASTEXITCODE -eq 0) {
                Write-Info "Python.Python.3.12 uninstalled."
                [void]$removed.Add("Python 3.12")
            } else {
                Write-Host "    winget exited with $LASTEXITCODE" -ForegroundColor Yellow
            }
        } catch {
            Write-Host "    Python uninstall error: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
} else {
    Write-Info "Python retained (use -RemovePython to remove)."
}

# --- Summary --------------------------------------------------------------

Write-Step "Summary"
if ($removed.Count -eq 0) {
    Write-Host "    Nothing was removed (already clean)." -ForegroundColor Yellow
} else {
    Write-Host "    Removed:" -ForegroundColor Green
    foreach ($r in $removed) {
        Write-Host "      - $r" -ForegroundColor Green
    }
}
Write-Host ""
exit 0
