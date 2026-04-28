# Security model

## Threat model

The bridge gives whoever holds its token full programmatic control of the
Windows VPS — shell, mouse/keyboard, file read/write. Treat it like SSH root.

## Assumptions

- The control box is trusted and reachable over SSH or VPN.
- The bridge's token is treated as a root credential.
- The Windows VPS firewall blocks inbound on `8765` / `8766` from the public
  internet. The bridge binds to `127.0.0.1` to enforce this even if the
  firewall is misconfigured.

## Hard rules

1. **Never bind the bridge to `0.0.0.0`.** The default is `127.0.0.1` and there
   is no flag to change it. If you need remote access, tunnel over SSH:
   ```bash
   ssh -L 8765:127.0.0.1:8765 user@vps
   ```
2. **Tokens never leave the VPS in plaintext over the network unless inside an
   SSH tunnel or HTTPS.** During bootstrap, the token is generated on the VPS
   itself and only the autopilot reads it back over the same channel that ran
   the bootstrap (WinRM/SSH/PsExec/RDP).
3. **Hooks and shell endpoints accept arbitrary PowerShell.** This is by design
   — the bridge is a remote-control tool. Anyone with the token can do anything
   the bridge process can do. Protect the token accordingly.
4. **The desktop bridge must NOT run as Administrator.** Use a dedicated
   low-privilege user. Use the service bridge (running as SYSTEM) only for
   admin-required commands, and audit those calls.

## Token handling

- Generated on the target VPS during bootstrap (`[Convert]::ToBase64String`
  over 32 bytes from `RNGCryptoServiceProvider`).
- Stored at `C:\ai-agent\token.txt` with NTFS ACL: only the installing user
  has read access.
- Loaded into the bridge process via the `WIN_AGENT_TOKEN` env var. The
  scheduled-task XML stores the env var; the file `token.txt` is the canonical
  copy.
- Reported back to the autopilot in the bootstrap return channel, written to
  the autopilot's local `inventory/results.json`.

## Auditing

The bridge logs every call to `C:\ai-agent\logs\bridge.log` with timestamp,
endpoint, source IP (always 127.0.0.1), and outcome. PowerShell command bodies
are logged as well. Treat the log file as sensitive.

## What the bridge intentionally does NOT do

- It does **not** support remote-bound TCP listeners.
- It does **not** auto-update itself.
- It does **not** write its token to anywhere networked (no telemetry, no
  cloud sync).
- It does **not** click through UAC or login prompts. Use the service bridge
  for admin operations instead.
