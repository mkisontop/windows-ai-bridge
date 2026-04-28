"""Connector registry. Order = preference (cleaner protocols first)."""
from .winrm_conn import WinRMConnector
from .ssh_conn import SSHConnector
from .psexec_conn import PsExecConnector
from .rdp_conn import RDPConnector

# Priority order: prefer cleaner protocols
CONNECTORS = [WinRMConnector, SSHConnector, PsExecConnector, RDPConnector]

__all__ = [
    "CONNECTORS",
    "WinRMConnector",
    "SSHConnector",
    "PsExecConnector",
    "RDPConnector",
]
