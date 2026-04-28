"""Windows AI Bridge — single-file FastAPI app.

Mode-aware: `service` (port 8765, headless) or `desktop` (port 8766, full).
Binds 127.0.0.1 only. Auth via Bearer token in `Authorization` header.
"""
from __future__ import annotations

import base64
import hmac
import io
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

VERSION = "0.1.0"

# ---------------------------------------------------------------------------
# Startup config (env)
# ---------------------------------------------------------------------------

TOKEN = os.environ.get("WIN_AGENT_TOKEN", "")
if not TOKEN or len(TOKEN) < 16:
    sys.stderr.write(
        "FATAL: WIN_AGENT_TOKEN must be set and at least 16 chars long.\n"
    )
    sys.exit(2)

MODE = os.environ.get("WIN_AGENT_MODE", "service").lower()
if MODE not in ("service", "desktop"):
    sys.stderr.write(
        f"FATAL: WIN_AGENT_MODE must be 'service' or 'desktop', got {MODE!r}\n"
    )
    sys.exit(2)

DEFAULT_PORT = 8765 if MODE == "service" else 8766
try:
    PORT = int(os.environ.get("WIN_AGENT_PORT", str(DEFAULT_PORT)))
except ValueError:
    sys.stderr.write("FATAL: WIN_AGENT_PORT must be an integer.\n")
    sys.exit(2)

LOG_DIR = Path(r"C:\ai-agent\logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)
REQUEST_LOG = LOG_DIR / f"{MODE}.log"
AUDIT_LOG = LOG_DIR / "audit.log"

START_TIME = time.time()

# ---------------------------------------------------------------------------
# Logging helpers
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("windows_bridge")


def _append_jsonl(path: Path, payload: dict) -> None:
    try:
        line = json.dumps(payload, default=str, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # pragma: no cover — logging must never break the request
        logger.exception("failed to append log line")


# ---------------------------------------------------------------------------
# FastAPI app + auth
# ---------------------------------------------------------------------------

app = FastAPI(title="windows-ai-bridge", version=VERSION)


def require_token(authorization: Optional[str] = Header(default=None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    presented = authorization[len("Bearer "):]
    if not hmac.compare_digest(presented.encode("utf-8"), TOKEN.encode("utf-8")):
        raise HTTPException(status_code=401, detail="invalid token")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = None
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    except Exception:
        logger.exception("unhandled exception in middleware")
        raise
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        _append_jsonl(
            REQUEST_LOG,
            {
                "timestamp_iso": datetime.now(timezone.utc).isoformat(),
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "duration_ms": duration_ms,
                "client": request.client.host if request.client else None,
            },
        )


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "internal error"})


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class ShellRequest(BaseModel):
    command: str
    timeout: int = Field(default=30, ge=1, le=300)
    cwd: Optional[str] = None


class FsReadRequest(BaseModel):
    path: str
    max_bytes: int = Field(default=1_048_576, ge=1, le=64 * 1_048_576)
    encoding: str = "utf-8"


class FsWriteRequest(BaseModel):
    path: str
    content: str
    encoding: str = "utf-8"
    create_dirs: bool = False


class WindowControlsRequest(BaseModel):
    title_re: str = ".*"
    limit: int = Field(default=200, ge=1, le=2000)


class ClickRequest(BaseModel):
    x: int
    y: int
    button: str = "left"


class TypeRequest(BaseModel):
    text: str
    interval: float = Field(default=0.0, ge=0.0, le=5.0)


class HotkeyRequest(BaseModel):
    keys: List[str] = Field(min_length=1, max_length=8)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_desktop() -> None:
    if MODE != "desktop":
        raise HTTPException(
            status_code=503, detail="screenshot requires desktop mode"
        )


def _require_desktop_generic(name: str) -> None:
    if MODE != "desktop":
        raise HTTPException(
            status_code=503, detail=f"{name} requires desktop mode"
        )


def _check_path_safety(path: str) -> None:
    if ".." in Path(path).as_posix().split("/"):
        raise HTTPException(status_code=400, detail="path traversal not allowed")


def _run_powershell(command: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Endpoints — both modes
# ---------------------------------------------------------------------------


@app.get("/")
def root() -> dict:
    return {"service": "windows-ai-bridge"}


@app.get("/health", dependencies=[Depends(require_token)])
def health() -> dict:
    return {
        "ok": True,
        "mode": MODE,
        "version": VERSION,
        "port": PORT,
        "hostname": socket.gethostname(),
        "uptime_seconds": round(time.time() - START_TIME, 2),
    }


@app.post("/shell", dependencies=[Depends(require_token)])
def shell(req: ShellRequest, request: Request) -> dict:
    _append_jsonl(
        AUDIT_LOG,
        {
            "timestamp_iso": datetime.now(timezone.utc).isoformat(),
            "client": request.client.host if request.client else None,
            "command": req.command,
            "cwd": req.cwd,
            "timeout": req.timeout,
        },
    )
    args = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        req.command,
    ]
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=req.timeout,
            cwd=req.cwd,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout if isinstance(exc.stdout, str) else (
            exc.stdout.decode("utf-8", errors="replace") if exc.stdout else ""
        )
        return {
            "returncode": None,
            "stdout": partial,
            "stderr": f"timeout after {req.timeout}s",
            "duration_seconds": float(req.timeout),
        }


@app.get("/observe/processes", dependencies=[Depends(require_token)])
def observe_processes() -> List[dict]:
    import psutil

    out: List[dict] = []
    for p in psutil.process_iter(
        ["pid", "name", "username", "status", "cpu_percent", "memory_info"]
    ):
        try:
            info = p.info
            mem = info.get("memory_info")
            mem_mb = round(mem.rss / (1024 * 1024), 2) if mem else None
            out.append(
                {
                    "pid": info.get("pid"),
                    "name": info.get("name"),
                    "username": info.get("username"),
                    "status": info.get("status"),
                    "cpu_percent": info.get("cpu_percent"),
                    "memory_mb": mem_mb,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


@app.get("/observe/services", dependencies=[Depends(require_token)])
def observe_services() -> List[dict]:
    ps = (
        "Get-Service | Select-Object Name,DisplayName,Status,StartType "
        "| ConvertTo-Json -Compress -Depth 2"
    )
    proc = _run_powershell(ps, timeout=30)
    if proc.returncode != 0:
        raise HTTPException(
            status_code=500, detail=f"Get-Service failed: {proc.stderr.strip()}"
        )
    raw = proc.stdout.strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    out: List[dict] = []
    for row in data:
        out.append(
            {
                "name": row.get("Name"),
                "displayName": row.get("DisplayName"),
                "status": str(row.get("Status")),
                "startType": str(row.get("StartType")),
            }
        )
    return out


@app.get("/observe/event_logs", dependencies=[Depends(require_token)])
def observe_event_logs(
    log: str = "System",
    limit: int = 50,
    level: Optional[str] = None,
) -> List[dict]:
    if log not in ("System", "Application", "Security"):
        raise HTTPException(status_code=400, detail="log must be System|Application|Security")
    if not (1 <= limit <= 500):
        raise HTTPException(status_code=400, detail="limit must be 1..500")
    level_map = {
        "Critical": 1,
        "Error": 2,
        "Warning": 3,
        "Information": 4,
    }
    if level is not None and level not in level_map:
        raise HTTPException(
            status_code=400,
            detail="level must be Critical|Error|Warning|Information",
        )
    filt_parts = [f"LogName='{log}'"]
    if level is not None:
        filt_parts.append(f"Level={level_map[level]}")
    filt = ";".join(filt_parts)
    ps = (
        f"Get-WinEvent -FilterHashtable @{{{filt}}} -MaxEvents {int(limit)} "
        "-ErrorAction SilentlyContinue | "
        "Select-Object @{N='timeRecorded';E={$_.TimeCreated.ToString('o')}},"
        "@{N='level';E={$_.LevelDisplayName}},"
        "@{N='providerName';E={$_.ProviderName}},"
        "@{N='id';E={$_.Id}},"
        "@{N='message';E={$_.Message}} "
        "| ConvertTo-Json -Compress -Depth 2"
    )
    proc = _run_powershell(ps, timeout=60)
    if proc.returncode != 0:
        raise HTTPException(
            status_code=500, detail=f"Get-WinEvent failed: {proc.stderr.strip()}"
        )
    raw = proc.stdout.strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    return data


@app.post("/fs/read", dependencies=[Depends(require_token)])
def fs_read(req: FsReadRequest) -> dict:
    _check_path_safety(req.path)
    p = Path(req.path)
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    raw = p.read_bytes()
    truncated = False
    if len(raw) > req.max_bytes:
        raw = raw[: req.max_bytes]
        truncated = True
    try:
        content = raw.decode(req.encoding)
    except UnicodeDecodeError:
        content = raw.decode(req.encoding, errors="replace")
    return {
        "path": str(p),
        "bytes_read": len(raw),
        "content": content,
        "truncated": truncated,
    }


@app.post("/fs/write", dependencies=[Depends(require_token)])
def fs_write(req: FsWriteRequest) -> dict:
    _check_path_safety(req.path)
    p = Path(req.path)
    if req.create_dirs:
        p.parent.mkdir(parents=True, exist_ok=True)
    data = req.content.encode(req.encoding)
    p.write_bytes(data)
    return {"path": str(p), "bytes_written": len(data)}


# ---------------------------------------------------------------------------
# Endpoints — desktop only
# ---------------------------------------------------------------------------


@app.get("/observe/screenshot", dependencies=[Depends(require_token)])
def observe_screenshot() -> dict:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="screenshot requires desktop mode")
    import mss
    from PIL import Image

    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()
    return {
        "width": img.width,
        "height": img.height,
        "png_base64": base64.b64encode(png).decode("ascii"),
    }


@app.get("/observe/windows", dependencies=[Depends(require_token)])
def observe_windows() -> List[dict]:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="windows listing requires desktop mode")
    from pywinauto import Desktop

    out: List[dict] = []
    desktop = Desktop(backend="uia")
    for w in desktop.windows():
        try:
            rect = w.rectangle()
            out.append(
                {
                    "title": w.window_text(),
                    "handle": int(w.handle) if w.handle else None,
                    "class_name": w.class_name(),
                    "control_type": w.element_info.control_type,
                    "rect": [rect.left, rect.top, rect.right, rect.bottom],
                }
            )
        except Exception:
            continue
    return out


@app.post("/observe/window_controls", dependencies=[Depends(require_token)])
def observe_window_controls(req: WindowControlsRequest) -> List[dict]:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="window_controls requires desktop mode")
    from pywinauto import Desktop

    pattern = re.compile(req.title_re)
    desktop = Desktop(backend="uia")
    target = None
    for w in desktop.windows():
        try:
            if pattern.search(w.window_text() or ""):
                target = w
                break
        except Exception:
            continue
    if target is None:
        raise HTTPException(status_code=404, detail="no window matched")
    out: List[dict] = []
    try:
        descendants = target.descendants()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"descendants failed: {exc}")
    for d in descendants[: req.limit]:
        try:
            rect = d.rectangle()
            out.append(
                {
                    "name": d.window_text(),
                    "control_type": d.element_info.control_type,
                    "class_name": d.class_name(),
                    "automation_id": getattr(d.element_info, "automation_id", None),
                    "rect": [rect.left, rect.top, rect.right, rect.bottom],
                }
            )
        except Exception:
            continue
    return out


@app.post("/act/click", dependencies=[Depends(require_token)])
def act_click(req: ClickRequest) -> dict:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="click requires desktop mode")
    if req.button not in ("left", "right", "middle"):
        raise HTTPException(status_code=400, detail="button must be left|right|middle")
    import pyautogui

    pyautogui.click(x=req.x, y=req.y, button=req.button)
    return {"ok": True, "x": req.x, "y": req.y, "button": req.button}


@app.post("/act/type", dependencies=[Depends(require_token)])
def act_type(req: TypeRequest) -> dict:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="type requires desktop mode")
    import pyautogui

    pyautogui.write(req.text, interval=req.interval)
    return {"ok": True, "chars": len(req.text)}


@app.post("/act/hotkey", dependencies=[Depends(require_token)])
def act_hotkey(req: HotkeyRequest) -> dict:
    if MODE != "desktop":
        raise HTTPException(status_code=503, detail="hotkey requires desktop mode")
    import pyautogui

    pyautogui.hotkey(*req.keys)
    return {"ok": True, "keys": req.keys}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import uvicorn

    logger.info("starting windows-ai-bridge mode=%s port=%d", MODE, PORT)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="info")
