"""Base classes shared by all connectors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class ConnectorResult:
    method: str            # "winrm" | "ssh" | "psexec" | "rdp"
    success: bool          # the run completed without transport error
    returncode: int | None
    stdout: str
    stderr: str
    duration_seconds: float
    error: str | None = None  # human-readable transport error


class Connector(ABC):
    name: str  # class-level, e.g. "winrm"

    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        open_ports: dict[int, bool],
    ):
        self.host = host
        self.user = user
        self.password = password
        self.open_ports = open_ports

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def run_powershell(self, script: str, timeout: int = 600) -> ConnectorResult: ...
