"""WinRM connector. Tries HTTPS NTLM, then HTTP NTLM, then HTTP basic."""
from __future__ import annotations

import time

from .base import Connector, ConnectorResult


class WinRMConnector(Connector):
    name = "winrm"

    def is_available(self) -> bool:
        return self.open_ports.get(5985, False) or self.open_ports.get(5986, False)

    def _build_attempts(self) -> list[tuple[str, str]]:
        """Return list of (endpoint, transport) to try in order."""
        attempts: list[tuple[str, str]] = []
        if self.open_ports.get(5986, False):
            attempts.append((f"https://{self.host}:5986/wsman", "ntlm"))
        if self.open_ports.get(5985, False):
            attempts.append((f"http://{self.host}:5985/wsman", "ntlm"))
            attempts.append((f"http://{self.host}:5985/wsman", "basic"))
        return attempts

    def run_powershell(self, script: str, timeout: int = 600) -> ConnectorResult:
        start = time.monotonic()
        try:
            import winrm  # type: ignore
        except ImportError as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"pywinrm not installed: {e}",
            )

        last_err: str | None = None
        for endpoint, transport in self._build_attempts():
            try:
                session = winrm.Session(
                    endpoint,
                    auth=(self.user, self.password),
                    transport=transport,
                    server_cert_validation="ignore",
                    read_timeout_sec=timeout + 10,
                    operation_timeout_sec=timeout,
                )
                r = session.run_ps(script)
                return ConnectorResult(
                    method=self.name,
                    success=True,
                    returncode=r.status_code,
                    stdout=r.std_out.decode("utf-8", errors="replace") if isinstance(r.std_out, bytes) else str(r.std_out),
                    stderr=r.std_err.decode("utf-8", errors="replace") if isinstance(r.std_err, bytes) else str(r.std_err),
                    duration_seconds=time.monotonic() - start,
                )
            except Exception as e:
                last_err = f"{endpoint} ({transport}): {e}"
                continue

        return ConnectorResult(
            method=self.name,
            success=False,
            returncode=None,
            stdout="",
            stderr="",
            duration_seconds=time.monotonic() - start,
            error=last_err or "no winrm endpoint available",
        )
