# Desktop-mode bridge launcher.
# Reads token from C:\ai-agent\token.txt and starts the bridge on port 8766.
# Run by scheduled task "WindowsAIBridge-Desktop" at logon, as the logged-in user.

$ErrorActionPreference = "Stop"
$AgentRoot = "C:\ai-agent"
$Token = Get-Content "$AgentRoot\token.txt" -Raw
$env:WIN_AGENT_TOKEN = $Token.Trim()
$env:WIN_AGENT_MODE = "desktop"
$env:WIN_AGENT_PORT = "8766"
Set-Location $AgentRoot
& "$AgentRoot\venv\Scripts\python.exe" "$AgentRoot\windows_bridge.py" *>&1 | Out-File -Append "$AgentRoot\logs\desktop-stdout.log"
