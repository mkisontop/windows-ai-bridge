"""SSH connector. Runs PowerShell via base64-encoded UTF-16-LE script."""
from __future__ import annotations

import base64
import time

from .base import Connector, ConnectorResult


class SSHConnector(Connector):
    name = "ssh"

    def is_available(self) -> bool:
        return self.open_ports.get(22, False)

    def run_powershell(self, script: str, timeout: int = 600) -> ConnectorResult:
        start = time.monotonic()
        try:
            import paramiko  # type: ignore
        except ImportError as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"paramiko not installed: {e}",
            )

        # Windows convention: PowerShell -EncodedCommand expects UTF-16-LE base64.
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        cmd = f"powershell -NoProfile -EncodedCommand {encoded}"

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host,
                username=self.user,
                password=self.password,
                timeout=30,
                allow_agent=False,
                look_for_keys=False,
            )
        except Exception as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"ssh connect failed: {e}",
            )

        try:
            stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
            stdin.close()
            chan = stdout.channel
            chan.settimeout(timeout)
            try:
                rc = chan.recv_exit_status()
            except Exception as e:
                return ConnectorResult(
                    method=self.name,
                    success=False,
                    returncode=None,
                    stdout="",
                    stderr="",
                    duration_seconds=time.monotonic() - start,
                    error=f"exec timeout/error: {e}",
                )
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
            return ConnectorResult(
                method=self.name,
                success=True,
                returncode=rc,
                stdout=out,
                stderr=err,
                duration_seconds=time.monotonic() - start,
            )
        except Exception as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"ssh exec error: {e}",
            )
        finally:
            try:
                client.close()
            except Exception:
                pass
