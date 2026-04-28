"""PsExec connector via impacket.

NOTE: This implementation falls back to subprocess shelling out to
``psexec.py`` (the impacket example script) rather than driving the
``impacket.examples.psexec`` Python class directly. Driving the class
in-process requires a non-trivial amount of plumbing (custom RemoteShell,
file transfer, exec wiring) and the example script does that work for us.
The connector still gates availability on the impacket package being
installed, so the dependency is honest.
# TODO: replace subprocess shell-out with direct impacket library use.
"""
from __future__ import annotations

import base64
import importlib.util
import shutil
import subprocess
import time

from .base import Connector, ConnectorResult


class PsExecConnector(Connector):
    name = "psexec"

    def is_available(self) -> bool:
        if not self.open_ports.get(445, False):
            return False
        if importlib.util.find_spec("impacket") is None:
            return False
        # Need psexec.py reachable on PATH for the subprocess fallback.
        if shutil.which("psexec.py") is None:
            return False
        return True

    def run_powershell(self, script: str, timeout: int = 600) -> ConnectorResult:
        start = time.monotonic()
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        target = f"{self.user}:{self.password}@{self.host}"
        # -c uploads the local binary; here we only exec built-in powershell.
        argv = [
            "psexec.py",
            target,
            "-codec", "utf-8",
            "powershell.exe",
            "-NoProfile",
            "-EncodedCommand", encoded,
        ]
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                timeout=timeout,
                text=True,
            )
            return ConnectorResult(
                method=self.name,
                success=True,
                returncode=proc.returncode,
                stdout=proc.stdout or "",
                stderr=proc.stderr or "",
                duration_seconds=time.monotonic() - start,
            )
        except subprocess.TimeoutExpired as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout=(e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")),
                stderr=(e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")),
                duration_seconds=time.monotonic() - start,
                error=f"psexec.py timed out after {timeout}s",
            )
        except FileNotFoundError as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"psexec.py not on PATH: {e}",
            )
        except Exception as e:
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error=f"psexec subprocess error: {e}",
            )
