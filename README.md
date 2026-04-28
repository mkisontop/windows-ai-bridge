# Windows AI Bridge & VPS Autopilot

A two-part toolkit that turns ordinary Windows VPSs into AI-controllable hosts.

```
AI agent  ──HTTP──►  Windows AI Bridge (on each VPS)
                       │
                       ├─ shell (PowerShell)
                       ├─ screenshot
                       ├─ UI Automation tree
                       ├─ click / type / hotkey
                       ├─ files / processes / services / event logs

Control box ──auto-bootstrap──►  Many Windows VPSs
                                  (WinRM → SSH → PsExec → RDP fallback)
```

## Components

| Folder       | What it is                                                                 |
|--------------|----------------------------------------------------------------------------|
| `bridge/`    | FastAPI service installed on each Windows VPS. Exposes structured tools.   |
| `bootstrap/` | PowerShell scripts that install the bridge on a fresh Windows VPS.         |
| `autopilot/` | Linux/WSL CLI that takes a CSV of `host,user,pass` and bootstraps in bulk. |
| `docs/`      | Architecture, security, deploy notes.                                      |
| `tests/`     | Smoke + unit tests.                                                        |

## Quick start

### Install the bridge on a Windows VPS

From an Administrator PowerShell on the VPS:

```powershell
iwr https://YOUR-CONTROL-SERVER/bootstrap.ps1 -UseBasicParsing | iex
```

That script installs OpenSSH, Python, the bridge dependencies, downloads the
bridge, generates a token, and registers two scheduled tasks (one ONLOGON for
desktop interaction, one ONSTART for headless shell access).

### Use the autopilot

From a Linux/WSL control box:

```bash
cd autopilot
pip install -r requirements.txt
python autopilot.py --inventory inventory/example.csv --bootstrap-url https://YOUR-CONTROL-SERVER/bootstrap.ps1 --parallel 10
```

The autopilot probes each VPS for open management ports, picks the best
available protocol, and runs the bootstrap.

### Talk to a bridge

```bash
ssh -L 8765:127.0.0.1:8765 user@VPS_IP
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
```

## Security

- The bridge binds to `127.0.0.1` only. Always reach it through SSH tunnel or VPN.
- Use a dedicated low-privilege Windows account for the desktop bridge.
- Token is generated per-VPS during bootstrap and stored at `C:\ai-agent\token.txt`.
- Never expose the bridge port to the public internet.

See `docs/SECURITY.md` for the full threat model.

## Status

Pre-alpha. Built component-by-component; see `docs/ARCHITECTURE.md` for design.
