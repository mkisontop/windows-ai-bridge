# Architecture

## Two halves

```
┌─────────────────────────────────────────────────────────────────┐
│                        CONTROL BOX (Linux/WSL)                  │
│                                                                 │
│   inventory.csv  ──►  autopilot.py  ──►  probe ──► connector    │
│                                              │       (winrm /   │
│                                              │        ssh /     │
│                                              │        psexec /  │
│                                              │        rdp)      │
│                                              ▼                  │
│                                         bootstrap.ps1           │
└──────────────────────────────────┬──────────────────────────────┘
                                   │ runs on target
                                   ▼
┌─────────────────────────────────────────────────────────────────┐
│                       WINDOWS VPS (target)                      │
│                                                                 │
│   bootstrap.ps1                                                 │
│      │                                                          │
│      ├─ install OpenSSH, Python, deps                           │
│      ├─ download windows_bridge.py                              │
│      ├─ generate token  (C:\ai-agent\token.txt)                 │
│      └─ register scheduled tasks:                               │
│           • ONLOGON  → start_bridge.ps1   (desktop session)     │
│           • ONSTART  → start_service.ps1  (headless shell)      │
│                                                                 │
│                  ┌──────────────────────────┐                   │
│                  │   FastAPI on 127.0.0.1   │                   │
│                  │   :8765                  │                   │
│                  │                          │                   │
│                  │   /shell                 │                   │
│                  │   /observe/screenshot    │                   │
│                  │   /observe/processes     │                   │
│                  │   /observe/services      │                   │
│                  │   /observe/event_logs    │                   │
│                  │   /observe/windows       │                   │
│                  │   /observe/window_controls                    │
│                  │   /act/click             │                   │
│                  │   /act/type              │                   │
│                  │   /act/hotkey            │                   │
│                  │   /fs/read               │                   │
│                  │   /fs/write              │                   │
│                  └──────────────────────────┘                   │
└─────────────────────────────────────────────────────────────────┘
              ▲
              │  reached via SSH local-forward or VPN
              │
        AI agent / human
```

## Why two scheduled tasks?

Windows services run in **Session 0**, isolated from interactive desktop
sessions. A service-mode bridge can run shell commands, read files, and inspect
processes — but cannot capture the desktop or move the mouse.

So the bridge runs in two modes:

- **Service bridge** (`ONSTART`, runs as SYSTEM): shell, files, processes,
  services, event logs. Listens on `127.0.0.1:8765`.
- **Desktop bridge** (`ONLOGON`, runs as the logged-in user): screenshot,
  UI Automation tree, mouse, keyboard. Listens on `127.0.0.1:8766`.

Tools dispatch to whichever bridge can serve the request. Some agents will only
need the service bridge; others need both.

## Bootstrap protocol fallback order

```
probe(host) → open ports
  │
  ├─ 5985 / 5986 open  → WinRM (pywinrm)        ← preferred
  ├─ 22 open            → SSH (paramiko)
  ├─ 445 open           → PsExec (impacket)
  └─ 3389 open          → RDP automation
                            (xfreerdp + xdotool inside Xvfb)
```

The RDP fallback is the slowest and most fragile — it drives a real desktop
session with virtual mouse/keyboard. Used only when no headless management
protocol is available.

## Authentication

Each bridge generates a 32-byte random token at install time. The token is
stored at `C:\ai-agent\token.txt` (file ACL'd to the installing user only) and
exported to the bridge process via `WIN_AGENT_TOKEN` environment variable.

Clients pass the token in `Authorization: Bearer <token>`. Constant-time
comparison is used in the auth dependency.

## Files & directory layout (on target VPS)

```
C:\ai-agent\
  ├─ windows_bridge.py
  ├─ start_bridge.ps1     # desktop bridge launcher
  ├─ start_service.ps1    # service bridge launcher
  ├─ token.txt            # 32-byte random token (chmod-equivalent: install user only)
  ├─ logs\
  │   ├─ bridge.log
  │   └─ service.log
  └─ venv\                # isolated Python env
```
