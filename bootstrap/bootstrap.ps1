#Requires -Version 5.1
<#
.SYNOPSIS
    Windows AI Bridge bootstrap installer.

.DESCRIPTION
    Idempotent installer that turns a fresh Windows VPS into an AI-controllable
    host by installing the bridge. Installs OpenSSH Server, Python 3.12, the
    bridge files, generates an auth token, and registers two scheduled tasks
    (service-mode + desktop-mode bridges).

.PARAMETER BridgeBaseUrl
    Base URL where the bridge files live. Defaults to the GitHub raw URL.

.PARAMETER ControlServer
    Optional HTTPS phone-home URL. Receives JSON with the install token.

.PARAMETER Force
    Reinstall even if components are already present. Does NOT rotate the token.

.PARAMETER SkipOpenSSH
    Skip OpenSSH Server installation.

.PARAMETER SkipPython
    Skip Python 3.12 installation.
#>

param(
    [string]$BridgeBaseUrl = "https://raw.githubusercontent.com/mkisontop/windows-ai-bridge/main/bridge",
    [string]$ControlServer = "",
    [switch]$Force,
    [switch]$SkipOpenSSH,
    [switch]$SkipPython
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# --- Constants -------------------------------------------------------------

$InstallRoot   = "C:\ai-agent"
$LogsDir       = Join-Path $InstallRoot "logs"
$VenvDir       = Join-Path $InstallRoot "venv"
$TokenFile     = Join-Path $InstallRoot "token.txt"
$ReqFile       = Join-Path $InstallRoot "requirements.txt"
$BridgePy      = Join-Path $InstallRoot "windows_bridge.py"
$StartBridge   = Join-Path $InstallRoot "start_bridge.ps1"
$StartService  = Join-Path $InstallRoot "start_service.ps1"
$VenvPython    = Join-Path $VenvDir     "Scripts\python.exe"
$VenvPip       = Join-Path $VenvDir     "Scripts\pip.exe"
$ServiceTask   = "WindowsAIBridge-Service"
$DesktopTask   = "WindowsAIBridge-Desktop"
$Version       = "0.1.0"

# --- Helpers ---------------------------------------------------------------

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Info {
    param([string]$Message)
    Write-Host "    $Message" -ForegroundColor Gray
}

function Fail-Step {
    param([string]$Step, [string]$ErrorMsg)
    Write-Host ""
    Write-Host "FAILED: $Step" -ForegroundColor Red
    Write-Host "  $ErrorMsg" -ForegroundColor Red
    exit 1
}

function Test-Administrator {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Download-File {
    param([string]$Url, [string]$Destination)
    $tmp = "$Destination.tmp"
    Invoke-WebRequest -Uri $Url -OutFile $tmp -UseBasicParsing -TimeoutSec 60
    if ((Get-Item $tmp).Length -le 0) {
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
        throw "Downloaded file is empty: $Url"
    }
    Move-Item -Path $tmp -Destination $Destination -Force
}

# --- Step 1: Privilege check ----------------------------------------------

Write-Step "Step 1/12: Verifying Administrator privileges"
if (-not (Test-Administrator)) {
    Fail-Step "Privilege check" "This script must be run from an elevated Administrator PowerShell."
}
Write-Info "Running as Administrator."

# --- Step 2: Directory tree -----------------------------------------------

Write-Step "Step 2/12: Creating directory tree at $InstallRoot"
try {
    foreach ($d in @($InstallRoot, $LogsDir)) {
        if (-not (Test-Path $d)) {
            New-Item -ItemType Directory -Path $d -Force | Out-Null
            Write-Info "Created $d"
        } else {
            Write-Info "Exists  $d"
        }
    }
} catch {
    Fail-Step "Create directory tree" $_.Exception.Message
}

# --- Step 3: OpenSSH Server -----------------------------------------------

Write-Step "Step 3/12: OpenSSH Server"
if ($SkipOpenSSH) {
    Write-Info "Skipped (-SkipOpenSSH)."
} else {
    try {
        $cap = Get-WindowsCapability -Online -Name "OpenSSH.Server*" | Select-Object -First 1
        if ($cap -and $cap.State -eq "Installed") {
            Write-Info "Already installed."
        } else {
            Write-Info "Installing OpenSSH.Server~~~~0.0.1.0 ..."
            Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0 | Out-Null
        }

        Set-Service -Name sshd -StartupType Automatic
        if ((Get-Service sshd).Status -ne "Running") {
            Start-Service sshd
        }
        Write-Info "sshd: Running, StartupType=Automatic"

        $rule = Get-NetFirewallRule -Name "sshd" -ErrorAction SilentlyContinue
        if (-not $rule) {
            New-NetFirewallRule -Name "sshd" -DisplayName "OpenSSH Server (sshd)" `
                -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null
            Write-Info "Firewall rule 'sshd' created."
        } else {
            Write-Info "Firewall rule 'sshd' already present."
        }
    } catch {
        Fail-Step "OpenSSH Server" $_.Exception.Message
    }
}

# --- Step 4: Python 3.12 ---------------------------------------------------

Write-Step "Step 4/12: Python 3.12"
if ($SkipPython) {
    Write-Info "Skipped (-SkipPython)."
} else {
    try {
        $haveIt = $false
        try {
            $v = & py -3.12 -V 2>&1
            if ($LASTEXITCODE -eq 0 -and $v -match "Python 3\.12") {
                $haveIt = $true
                Write-Info "Detected: $v"
            }
        } catch { }

        if (-not $haveIt) {
            $winget = Get-Command winget -ErrorAction SilentlyContinue
            if (-not $winget) {
                Fail-Step "Python install" "winget not found. Install winget (App Installer) or use -SkipPython and install Python 3.12 manually."
            }
            Write-Info "Installing via winget: Python.Python.3.12 ..."
            & winget install --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements --scope machine 2>&1 | Out-Host
            if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {
                # -1978335189 = APPINSTALLER_CLI_ERROR_UPDATE_NOT_APPLICABLE (already installed)
                throw "winget install Python.Python.3.12 returned exit code $LASTEXITCODE"
            }

            # Re-probe; py launcher may need PATH refresh in this session.
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
            $v = & py -3.12 -V 2>&1
            if ($LASTEXITCODE -ne 0 -or $v -notmatch "Python 3\.12") {
                throw "Python 3.12 not detectable after install. Output: $v"
            }
            Write-Info "Installed: $v"
        }
    } catch {
        Fail-Step "Python install" $_.Exception.Message
    }
}

# --- Step 5: venv ----------------------------------------------------------

Write-Step "Step 5/12: Python venv at $VenvDir"
try {
    $venvOk = (Test-Path $VenvPython)
    if ($venvOk -and -not $Force) {
        Write-Info "venv already present (use -Force to recreate)."
    } else {
        if ($venvOk -and $Force) {
            Write-Info "Removing existing venv (-Force)."
            Remove-Item -Recurse -Force $VenvDir
        }
        Write-Info "Creating venv ..."
        & py -3.12 -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw "py -3.12 -m venv exited with $LASTEXITCODE" }

        Write-Info "Upgrading pip ..."
        & $VenvPython -m pip install --upgrade pip 2>&1 | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed with $LASTEXITCODE" }
    }
} catch {
    Fail-Step "Create venv" $_.Exception.Message
}

# --- Step 6: Download bridge files ----------------------------------------

Write-Step "Step 6/12: Downloading bridge files from $BridgeBaseUrl"
try {
    $files = @(
        @{ Name = "windows_bridge.py";  Path = $BridgePy     },
        @{ Name = "start_bridge.ps1";   Path = $StartBridge  },
        @{ Name = "start_service.ps1";  Path = $StartService },
        @{ Name = "requirements.txt";   Path = $ReqFile      }
    )
    foreach ($f in $files) {
        $url = "$BridgeBaseUrl/$($f.Name)"
        Write-Info "GET $url"
        Download-File -Url $url -Destination $f.Path
    }
    Write-Info "All 4 bridge files downloaded."
} catch {
    Fail-Step "Download bridge files" $_.Exception.Message
}

# --- Step 7: pip install --------------------------------------------------

Write-Step "Step 7/12: Installing Python dependencies"
try {
    & $VenvPip install -r $ReqFile 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "pip install -r requirements.txt failed with $LASTEXITCODE" }
    Write-Info "Dependencies installed."
} catch {
    Fail-Step "Install Python deps" $_.Exception.Message
}

# --- Step 8: Token --------------------------------------------------------

Write-Step "Step 8/12: Auth token"
try {
    if ((Test-Path $TokenFile) -and -not $Force) {
        $token = Get-Content -Path $TokenFile -Raw
        $token = $token.Trim()
        Write-Info "Existing token preserved (use -Force to rotate)."
    } else {
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
        $token = [Convert]::ToBase64String($bytes)
        Set-Content -Path $TokenFile -Value $token -NoNewline -Encoding ASCII
        Write-Info "Generated new token (32 bytes, base64)."
    }

    # Lock down ACL: only current user + SYSTEM get read access.
    $acctName = "$env:USERDOMAIN\$env:USERNAME"
    & icacls $TokenFile /inheritance:r 2>&1 | Out-Null
    & icacls $TokenFile /grant:r "${acctName}:(R)" 2>&1 | Out-Null
    & icacls $TokenFile /grant:r "SYSTEM:(R)" 2>&1 | Out-Null
    & icacls $TokenFile /grant:r "Administrators:(R)" 2>&1 | Out-Null
    Write-Info "ACL: $acctName (R), SYSTEM (R), Administrators (R)."
} catch {
    Fail-Step "Token" $_.Exception.Message
}

# --- Step 9: Scheduled tasks ----------------------------------------------

Write-Step "Step 9/12: Registering scheduled tasks"
try {
    $commonSettings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable `
        -DontStopOnIdleEnd `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1)

    # --- Service-mode task (ONSTART, SYSTEM, HIGHEST) ---
    $svcAction = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$StartService`""
    $svcTrigger = New-ScheduledTaskTrigger -AtStartup
    $svcPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $ServiceTask `
        -Action $svcAction -Trigger $svcTrigger -Principal $svcPrincipal -Settings $commonSettings `
        -Description "Windows AI Bridge - service mode (headless: shell, files, processes)" `
        -Force | Out-Null
    Write-Info "Registered $ServiceTask (ONSTART, SYSTEM, HIGHEST)."

    # --- Desktop-mode task (ONLOGON of any user, that user, LIMITED) ---
    $dskAction = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$StartBridge`""
    $dskTrigger = New-ScheduledTaskTrigger -AtLogOn
    # GroupId 'Users' = onlogon of any interactive user; LogonType Interactive => runs in their session.
    $dskPrincipal = New-ScheduledTaskPrincipal -GroupId "S-1-5-32-545" -RunLevel Limited
    Register-ScheduledTask -TaskName $DesktopTask `
        -Action $dskAction -Trigger $dskTrigger -Principal $dskPrincipal -Settings $commonSettings `
        -Description "Windows AI Bridge - desktop mode (screenshot, mouse, keyboard, UI Automation)" `
        -Force | Out-Null
    Write-Info "Registered $DesktopTask (ONLOGON of any user, LIMITED)."
} catch {
    Fail-Step "Register scheduled tasks" $_.Exception.Message
}

# --- Step 10: Start service bridge ----------------------------------------

Write-Step "Step 10/12: Starting service bridge"
$serviceOnline = $false
try {
    Start-ScheduledTask -TaskName $ServiceTask
    Write-Info "Started $ServiceTask. Probing http://127.0.0.1:8765/ ..."

    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8765/" -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) {
                $serviceOnline = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }

    if ($serviceOnline) {
        Write-Host "    service bridge online" -ForegroundColor Green
    } else {
        Write-Host "    service bridge did not respond within 15s; check $LogsDir\service.log" -ForegroundColor Yellow
    }
} catch {
    # Non-fatal: tasks will fire on next boot.
    Write-Host "    Could not start service task immediately: $($_.Exception.Message)" -ForegroundColor Yellow
}

# --- Step 11: Phone home --------------------------------------------------

Write-Step "Step 11/12: Phone home"
if ([string]::IsNullOrWhiteSpace($ControlServer)) {
    Write-Info "Skipped (no -ControlServer)."
} else {
    if ($ControlServer -notmatch "^https://") {
        Write-Host "    REFUSED: -ControlServer must be HTTPS. Token will not be sent over $ControlServer." -ForegroundColor Yellow
    } else {
        try {
            $ipExternal = ""
            try {
                $ipExternal = (Invoke-WebRequest -Uri "https://api.ipify.org" -UseBasicParsing -TimeoutSec 5).Content.Trim()
            } catch {
                try {
                    $ipExternal = (Invoke-WebRequest -Uri "https://ifconfig.me/ip" -UseBasicParsing -TimeoutSec 5).Content.Trim()
                } catch { $ipExternal = "" }
            }

            $payload = @{
                host         = $env:COMPUTERNAME
                ip_external  = $ipExternal
                token        = $token
                ports        = @{
                    "8765" = "service-bridge"
                    "8766" = "desktop-bridge"
                    "22"   = "openssh"
                }
                installed_at = (Get-Date).ToUniversalTime().ToString("o")
                version      = $Version
            } | ConvertTo-Json -Compress

            Invoke-WebRequest -Uri $ControlServer -Method POST `
                -Body $payload -ContentType "application/json" `
                -UseBasicParsing -TimeoutSec 10 | Out-Null
            Write-Info "Phoned home to $ControlServer."
        } catch {
            Write-Host "    Phone-home failed: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
}

# --- Step 12: Summary -----------------------------------------------------

Write-Step "Step 12/12: Done"

$serviceLine = if ($serviceOnline) { "http://127.0.0.1:8765   (started)" } else { "http://127.0.0.1:8765   (will start on next boot)" }

$summary = @"
========================================
Windows AI Bridge installed.

Token (treat like a password):
    $token

Service bridge:  $serviceLine
Desktop bridge:  http://127.0.0.1:8766   (starts on next user logon)

Reach the bridge by tunneling SSH:
    ssh -L 8765:127.0.0.1:8765 $env:USERNAME@<this-host>
========================================
"@

Write-Host ""
Write-Host $summary -ForegroundColor Green
exit 0
