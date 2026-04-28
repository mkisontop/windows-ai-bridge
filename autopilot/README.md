# Autopilot

Linux/WSL CLI that takes a CSV of `host,user,password` rows and bootstraps the
Windows AI Bridge on each host. For each host it probes the usual
remote-management ports, picks the cleanest available protocol, and runs the
bootstrap PowerShell one-liner.

## Quick start

```bash
cd autopilot
pip install -r requirements.txt

python autopilot.py \
    --inventory inventory/example.csv \
    --bridge-base-url https://control.example.com/bridge \
    --parallel 5
```

The bootstrap one-liner that gets run on each host is:

```powershell
iwr <bridge-base-url>/bootstrap.ps1 -UseBasicParsing | iex
```

If you pass `--control-server <url>`, the autopilot wraps the script and
forwards `-ControlServer <url>` so the bootstrap can phone home.

## Connector fallback order

1. **WinRM** (5985 / 5986) — preferred. Cleanest, structured, captures stdout.
2. **SSH** (22) — works on Windows hosts running OpenSSH server. Runs
   PowerShell via `-EncodedCommand` (UTF-16-LE base64).
3. **PsExec** (445) — requires impacket and `psexec.py` on the control box.
   Subprocess shell-out (see `connectors/psexec_conn.py` for the rationale).
4. **RDP** (3389) — last resort. Drives FreeRDP inside Xvfb and types the
   command into the Run dialog. Best-effort, fire-and-forget.

A connector is "available" only if its port is open AND its prerequisites
exist on the control box (e.g. RDP needs `xfreerdp`, `xdotool`, `Xvfb` on
PATH; PsExec needs `psexec.py` on PATH and impacket installed).

## Output

- Console prints one line per host as it completes:
  `[OK] 192.0.2.10  method=winrm  duration=42s`
- A summary at the end: `OK: N | FAILED: N | UNREACHABLE: N`.
- A `results.json` (default `inventory/results.json`) with one record per host,
  enough info to retry failures. `stdout`/`stderr` are tailed to 2 KB. **No
  passwords are written** to results.json or logged.

## CLI flags

| Flag | Default | Notes |
|------|---------|-------|
| `--inventory` | (required) | CSV with header `host,username,password` |
| `--bridge-base-url` | (required) | Base URL serving `bootstrap.ps1` |
| `--control-server` | (none) | Phone-home URL passed into bootstrap |
| `--parallel` | 5 | Concurrent hosts |
| `--results` | `inventory/results.json` | Output JSON path |
| `--probe-timeout` | 3 | Per-port TCP probe timeout, seconds |
| `--bootstrap-timeout` | 600 | Per-host bootstrap timeout, seconds |

## CSV format

```csv
host,username,password
192.0.2.10,Administrator,pass1
192.0.2.11,admin,"pass,with,commas"
# comments and blank lines OK
```

Duplicate hosts after the first occurrence are skipped with a warning.

## Caveats

- **RDP fallback is best-effort.** It dispatches the command into the Run
  dialog and tears down the session; it cannot capture stdout/stderr. Rely on
  the bootstrap's phone-home (`--control-server`) when this connector fires.
  Requires `xfreerdp`, `xdotool`, and `Xvfb` on PATH (Linux only).
- **PsExec falls back to subprocess.** It shells out to `psexec.py` (impacket
  example script) rather than driving the impacket library in-process. If
  `psexec.py` is not on PATH the connector reports unavailable.
- **WinRM tries HTTPS NTLM, HTTP NTLM, then HTTP basic** in that order. Cert
  validation is disabled for the HTTPS attempt — if you have a corporate CA,
  pin it at the firewall or VPN layer instead.
- **Tokens never come back through results.json.** The bootstrap is responsible
  for reporting tokens to the optional control server.
