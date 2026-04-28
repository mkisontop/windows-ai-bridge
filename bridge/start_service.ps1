# Service-mode bridge launcher.
# Reads token from C:\ai-agent\token.txt and starts the bridge on port 8765.
# Run by scheduled task "WindowsAIBridge-Service" at boot, as SYSTEM.

$ErrorActionPreference = "Stop"
$AgentRoot = "C:\ai-agent"
$Token = Get-Content "$AgentRoot\token.txt" -Raw
$env:WIN_AGENT_TOKEN = $Token.Trim()
$env:WIN_AGENT_MODE = "service"
$env:WIN_AGENT_PORT = "8765"
Set-Location $AgentRoot
& "$AgentRoot\venv\Scripts\python.exe" "$AgentRoot\windows_bridge.py" *>&1 | Out-File -Append "$AgentRoot\logs\service-stdout.log"
