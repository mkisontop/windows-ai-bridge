"""TCP-connect port probing for autopilot."""
from __future__ import annotations

import socket
from concurrent.futures import ThreadPoolExecutor


def _check_port(host: str, port: int, timeout: float) -> tuple[int, bool]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return port, True
    except (OSError, socket.timeout):
        return port, False


def probe(
    host: str,
    ports: list[int] = [22, 445, 3389, 5985, 5986],
    timeout: float = 3.0,
) -> dict[int, bool]:
    """TCP-connect probe. Returns {port: is_open} for each port."""
    results: dict[int, bool] = {}
    with ThreadPoolExecutor(max_workers=len(ports)) as ex:
        futures = [ex.submit(_check_port, host, p, timeout) for p in ports]
        for f in futures:
            port, is_open = f.result()
            results[port] = is_open
    return results
