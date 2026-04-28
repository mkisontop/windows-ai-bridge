"""RDP automation connector — fire-and-forget desktop dispatch.

This is the slowest, most fragile fallback. It drives FreeRDP inside an
Xvfb virtual display and uses xdotool to type a PowerShell command into
the Run dialog. There is **no clean way to capture stdout** from a command
dispatched via the Win+R Run dialog, so this connector reports
``returncode=None`` and ``stdout=""`` even on success.

Bootstrap is expected to phone home its own results when this connector
is used. ``success=True`` here only means "we appeared to dispatch the
command without a transport error".

Requirements (Linux only):
    - xfreerdp on PATH
    - xdotool on PATH
    - Xvfb on PATH
"""
from __future__ import annotations

import base64
import os
import platform
import random
import shutil
import signal
import subprocess
import time

from .base import Connector, ConnectorResult


def _free_display() -> int:
    # Pick a random high display number to avoid colliding with a real X server.
    return random.randint(90, 199)


class RDPConnector(Connector):
    name = "rdp"

    def is_available(self) -> bool:
        if not self.open_ports.get(3389, False):
            return False
        if platform.system() != "Linux":
            return False
        for tool in ("xfreerdp", "xdotool", "Xvfb"):
            if shutil.which(tool) is None:
                return False
        return True

    def run_powershell(self, script: str, timeout: int = 600) -> ConnectorResult:
        start = time.monotonic()
        if not self.is_available():
            return ConnectorResult(
                method=self.name,
                success=False,
                returncode=None,
                stdout="",
                stderr="",
                duration_seconds=time.monotonic() - start,
                error="rdp prerequisites not satisfied",
            )

        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        run_cmd = f"powershell -NoProfile -EncodedCommand {encoded}"

        display = f":{_free_display()}"
        env = {**os.environ, "DISPLAY": display}

        xvfb: subprocess.Popen | None = None
        rdp: subprocess.Popen | None = None
        try:
            xvfb = subprocess.Popen(
                ["Xvfb", display, "-screen", "0", "1280x800x24"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Give Xvfb a moment to come up.
            time.sleep(1.0)

            rdp = subprocess.Popen(
                [
                    "xfreerdp",
                    f"/v:{self.host}",
                    f"/u:{self.user}",
                    f"/p:{self.password}",
                    "+clipboard",
                    "/cert:ignore",
                    "/size:1280x800",
                    "/log-level:WARN",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            # Poll for the desktop window. xfreerdp sets a window with the host name
            # in its title once the session is up. Bound the wait by ``timeout``.
            deadline = time.monotonic() + min(timeout, 90)
            ready = False
            while time.monotonic() < deadline:
                if rdp.poll() is not None:
                    return ConnectorResult(
                        method=self.name,
                        success=False,
                        returncode=None,
                        stdout="",
                        stderr="",
                        duration_seconds=time.monotonic() - start,
                        error=f"xfreerdp exited early ({rdp.returncode})",
                    )
                find = subprocess.run(
                    ["xdotool", "search", "--name", "FreeRDP"],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                if find.returncode == 0 and find.stdout.strip():
                    ready = True
                    break
                time.sleep(1.5)

            if not ready:
                return ConnectorResult(
                    method=self.name,
                    success=False,
                    returncode=None,
                    stdout="",
                    stderr="",
                    duration_seconds=time.monotonic() - start,
                    error="rdp session never became ready",
                )

            # Open Run dialog and type our command.
            subprocess.run(["xdotool", "key", "super+r"], env=env, check=False)
            time.sleep(1.0)
            subprocess.run(["xdotool", "type", "--delay", "20", run_cmd], env=env, check=False)
            time.sleep(0.3)
            subprocess.run(["xdotool", "key", "Return"], env=env, check=False)
            # Give Windows a beat to dispatch the command before we tear down.
            time.sleep(3.0)

            return ConnectorResult(
                method=self.name,
                success=True,
                returncode=None,
                stdout="",
                stderr="",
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
                error=f"rdp transport error: {e}",
            )
        finally:
            for proc in (rdp, xvfb):
                if proc is None:
                    continue
                try:
                    proc.send_signal(signal.SIGTERM)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                except Exception:
                    pass
