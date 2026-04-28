"""VPS Autopilot — bulk-bootstrap the Windows AI Bridge across many VPSs.

Reads a CSV of host,user,password rows. For each row:
  1. Probe the standard remote-management ports.
  2. Pick the best-available connector (winrm > ssh > psexec > rdp).
  3. Run the bridge bootstrap PowerShell over that connector.
  4. Record the outcome.

Run with --help for CLI args.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from connectors import CONNECTORS
from connectors.base import Connector, ConnectorResult
from probe import probe

PORTS = [22, 445, 3389, 5985, 5986]
TAIL_BYTES = 2048


@dataclass
class HostRow:
    host: str
    user: str
    password: str = field(repr=False)


def load_inventory(path: Path) -> list[HostRow]:
    """Load CSV. Skip blank lines and comments. Dedupe hosts (first wins, warn)."""
    rows: list[HostRow] = []
    seen: dict[str, HostRow] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        # Filter out comments / blank lines before handing to DictReader.
        cleaned = [
            line for line in f
            if line.strip() and not line.lstrip().startswith("#")
        ]
        reader = csv.DictReader(cleaned)
        if not reader.fieldnames or not {"host", "username", "password"}.issubset(reader.fieldnames):
            raise SystemExit(
                f"inventory must have header: host,username,password (got {reader.fieldnames})"
            )
        for line_no, raw in enumerate(reader, start=2):
            host = (raw.get("host") or "").strip()
            user = (raw.get("username") or "").strip()
            pw = raw.get("password") or ""
            if not host:
                continue
            if host in seen:
                print(f"[warn] duplicate host {host!r} on line {line_no}, skipping", file=sys.stderr)
                continue
            row = HostRow(host=host, user=user, password=pw)
            seen[host] = row
            rows.append(row)
    return rows


def pick_connector(
    row: HostRow,
    open_ports: dict[int, bool],
) -> Connector | None:
    for cls in CONNECTORS:
        c = cls(row.host, row.user, row.password, open_ports)
        if c.is_available():
            return c
    return None


def build_bootstrap_command(bridge_base_url: str, control_server: str | None) -> str:
    """Return the PowerShell command that fetches bootstrap.ps1 and runs it
    with parameters.

    `iwr ... | iex` cannot pass arguments to a script that has a `param(...)`
    block. Use `[scriptblock]::Create(...)` and invoke with `& $sb -Param val`
    so PowerShell binds the named parameters correctly.
    """
    base = bridge_base_url.rstrip("/")
    url = f"{base}/bootstrap.ps1"

    # Single-quoted PS strings escape ' as ''.
    def _q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    args = [f"-BridgeBaseUrl {_q(base)}"]
    if control_server:
        args.append(f"-ControlServer {_q(control_server)}")
    args_str = " ".join(args)

    return (
        f"$sb = [scriptblock]::Create((iwr {url} -UseBasicParsing).Content); "
        f"& $sb {args_str}"
    )


def _tail(text: str, n: int = TAIL_BYTES) -> str:
    if not text:
        return ""
    b = text.encode("utf-8", errors="replace")
    if len(b) <= n:
        return text
    return b[-n:].decode("utf-8", errors="replace")


def bootstrap_host(
    row: HostRow,
    bridge_base_url: str,
    control_server: str | None,
    probe_timeout: float,
    bootstrap_timeout: int,
) -> dict:
    started_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")

    open_ports = probe(row.host, PORTS, timeout=probe_timeout)
    base = {
        "host": row.host,
        "user": row.user,
        # Stringify port keys so JSON is consistent.
        "open_ports": {str(p): open_ports.get(p, False) for p in PORTS},
        "started_at": started_at,
    }

    chosen = pick_connector(row, open_ports)
    if chosen is None:
        return {
            **base,
            "chosen_method": None,
            "status": "unreachable",
            "returncode": None,
            "stdout_tail": "",
            "stderr_tail": "",
            "duration_seconds": 0.0,
            "error": "no available connector (all ports closed or prereqs missing)",
        }

    cmd = build_bootstrap_command(bridge_base_url, control_server)
    result: ConnectorResult = chosen.run_powershell(cmd, timeout=bootstrap_timeout)

    if not result.success:
        status = "failed"
    elif result.returncode == 0:
        status = "ok"
    elif result.returncode is None and chosen.name == "rdp":
        # RDP is fire-and-forget; treat dispatched as ok.
        status = "ok"
    else:
        status = "failed"

    return {
        **base,
        "chosen_method": chosen.name,
        "status": status,
        "returncode": result.returncode,
        "stdout_tail": _tail(result.stdout),
        "stderr_tail": _tail(result.stderr),
        "duration_seconds": round(result.duration_seconds, 2),
        "error": result.error,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="autopilot",
        description="Bulk-bootstrap the Windows AI Bridge across many VPSs.",
    )
    p.add_argument("--inventory", required=True, type=Path,
                   help="CSV with header: host,username,password")
    p.add_argument("--bridge-base-url", required=True,
                   help="Base URL hosting bootstrap.ps1, e.g. https://control.example.com/bridge")
    p.add_argument("--control-server", default=None,
                   help="Phone-home URL passed to bootstrap (optional)")
    p.add_argument("--parallel", type=int, default=5,
                   help="Number of hosts to bootstrap in parallel (default: 5)")
    p.add_argument("--results", type=Path, default=Path("inventory/results.json"),
                   help="Where to write the JSON results (default: inventory/results.json)")
    p.add_argument("--probe-timeout", type=float, default=3.0,
                   help="Per-port TCP probe timeout in seconds (default: 3)")
    p.add_argument("--bootstrap-timeout", type=int, default=600,
                   help="Per-host bootstrap timeout in seconds (default: 600)")
    args = p.parse_args(argv)

    if not args.inventory.exists():
        print(f"[error] inventory not found: {args.inventory}", file=sys.stderr)
        return 2

    rows = load_inventory(args.inventory)
    if not rows:
        print("[error] inventory has no host rows", file=sys.stderr)
        return 2

    print(f"[info] {len(rows)} host(s) to bootstrap, parallel={args.parallel}")
    results: list[dict] = []
    counts = {"ok": 0, "failed": 0, "unreachable": 0}

    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as ex:
        future_to_row = {
            ex.submit(
                bootstrap_host,
                row,
                args.bridge_base_url,
                args.control_server,
                args.probe_timeout,
                args.bootstrap_timeout,
            ): row
            for row in rows
        }
        for fut in as_completed(future_to_row):
            row = future_to_row[fut]
            try:
                rec = fut.result()
            except Exception as e:
                rec = {
                    "host": row.host,
                    "user": row.user,
                    "open_ports": {str(p): False for p in PORTS},
                    "chosen_method": None,
                    "status": "failed",
                    "returncode": None,
                    "stdout_tail": "",
                    "stderr_tail": "",
                    "duration_seconds": 0.0,
                    "started_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                    "error": f"unhandled exception: {e}",
                }
            results.append(rec)
            counts[rec["status"]] = counts.get(rec["status"], 0) + 1
            tag = {"ok": "OK", "failed": "FAIL", "unreachable": "DEAD"}.get(rec["status"], rec["status"].upper())
            method = rec.get("chosen_method") or "-"
            dur = rec.get("duration_seconds") or 0
            print(f"[{tag}] {rec['host']}  method={method}  duration={dur:.1f}s")

    # Stable order for the output file.
    results.sort(key=lambda r: r["host"])
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print(
        f"\nOK: {counts.get('ok', 0)} | "
        f"FAILED: {counts.get('failed', 0)} | "
        f"UNREACHABLE: {counts.get('unreachable', 0)}"
    )
    print(f"[info] results written to {args.results}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
