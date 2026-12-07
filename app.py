"""無線場勘：本機網站，只聽 127.0.0.1。"""
from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from survey.paths import app_dir, data_dir, web_dir
from survey.report_pdf import ReportError, build_pdf, decode_image
from survey.store import (
    StoreError,
    add_floors,
    create_project,
    delete_floor,
    delete_project,
    floor_file,
    get_project,
    list_projects,
    update_project,
)
from survey.wifi_win import WifiError, get_scanner, scanner_status

WEB = web_dir()
app = FastAPI(title="無線場勘")
_WEBVIEW2_MISSING = "這台 Windows 缺少內建的 WebView2 元件，無法開啟場勘視窗。"


def _fail(exc: Exception, status: int) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=status)


@app.exception_handler(StoreError)
async def on_store(_request, exc: StoreError):
    status = 404 if "找不到" in str(exc) else 400
    return _fail(exc, status)


@app.exception_handler(WifiError)
async def on_wifi(_request, exc: WifiError):
    return _fail(exc, 400)


@app.exception_handler(ReportError)
async def on_report(_request, exc: ReportError):
    return _fail(exc, 400)


@app.get("/")
def home():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/app.css")
def css():
    return FileResponse(WEB / "app.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/app.js")
def javascript():
    return FileResponse(
        WEB / "app.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/wifi/status")
def wifi_status():
    return scanner_status()


@app.post("/api/wifi/networks")
def wifi_networks():
    return get_scanner().networks()


@app.post("/api/wifi/measure")
def wifi_measure(body: dict):
    return get_scanner().measure(
        str((body or {}).get("ssid") or ""),
        quick=bool((body or {}).get("quick")),
    )


@app.post("/api/wifi/ping")
def wifi_ping():
    scanner = get_scanner()
    connection = scanner.current_connection()
    result = scanner.ping_gateway()
    result["connectedSsid"] = (connection or {}).get("ssid") or ""
    return result


@app.get("/api/projects")
def projects():
    return list_projects()


@app.post("/api/projects")
def project_create(body: dict):
    return create_project(body or {})


@app.get("/api/projects/{pid}")
def project_get(pid: str):
    return get_project(pid)


@app.put("/api/projects/{pid}")
def project_put(pid: str, body: dict):
    return update_project(pid, body or {})


@app.delete("/api/projects/{pid}")
def project_delete(pid: str):
    delete_project(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/floors")
async def project_floors(pid: str, files: list[UploadFile] = File(...)):
    payload = []
    for item in files:
        payload.append((item.filename or "floor.png", await item.read()))
    return add_floors(pid, payload)


@app.delete("/api/projects/{pid}/floors/{floor_id}")
def project_floor_delete(pid: str, floor_id: str):
    return delete_floor(pid, floor_id)


@app.get("/api/projects/{pid}/floors/{floor_id}/image")
def project_floor_image(pid: str, floor_id: str):
    path = floor_file(pid, floor_id)
    media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "no-cache"})


@app.post("/api/projects/{pid}/report")
def project_report(pid: str, body: dict):
    project = get_project(pid)
    images = {}
    for item in (body or {}).get("floors") or []:
        if not isinstance(item, dict):
            continue
        floor_id = str(item.get("floorId") or "")
        if not floor_id:
            continue
        if item.get("image"):
            images[floor_id] = decode_image(str(item.get("image") or ""))
        for band, picture in (item.get("images") or {}).items():
            if band in ("2.4", "5", "best") and picture:
                images[f"{floor_id}::{band}"] = decode_image(str(picture))
        for route in item.get("routes") or []:
            if not isinstance(route, dict):
                continue
            route_id = str(route.get("routeId") or "")
            if not route_id:
                continue
            if route.get("image"):
                images[f"{floor_id}::{route_id}"] = decode_image(str(route.get("image") or ""))
            for band, picture in (route.get("images") or {}).items():
                if band in ("2.4", "5", "best") and picture:
                    images[f"{floor_id}::{route_id}::{band}"] = decode_image(str(picture))
    data, filename = build_pdf(project, images)
    payload = body or {}
    save_path = payload.get("savePath")
    if not save_path:
        safe = safe_pdf_filename(filename)
        return Response(
            content=data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=\"survey.pdf\"; filename*=UTF-8''{quote(safe)}",
                "Cache-Control": "no-store",
            },
        )
    if not isinstance(save_path, str):
        raise ReportError("儲存位置不正確。")
    written = save_pdf_bytes(save_path, data)
    return {"ok": True, "filename": filename, "path": written}


_INVALID_FILENAME = '<>:"/\\|?*'
_DOWNLOADS_GUID = "{374DE290-123F-4565-9164-39C4925E467B}"


def safe_pdf_filename(name: str) -> str:
    cleaned = "".join(
        "_" if char in _INVALID_FILENAME or ord(char) < 32 else char
        for char in str(name or "").strip()
    ).strip(" .")
    if not cleaned:
        cleaned = "無線場勘"
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned


def default_save_folder() -> str:
    """A folder the user can actually see. Downloads first, then Documents."""
    for candidate in (_shell_folder(_DOWNLOADS_GUID), _shell_folder("Personal")):
        if candidate and Path(candidate).is_dir():
            return candidate
    home = Path.home()
    for name in ("Downloads", "Documents"):
        folder = home / name
        if folder.is_dir():
            return str(folder)
    return str(home)


def _shell_folder(name: str) -> str:
    if os.name != "nt" or not name:
        return ""
    keys = (
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
    )
    for key_path in keys:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        text = os.path.expandvars(str(value)).strip()
        if text:
            return text
    return ""


def save_pdf_bytes(raw_path: str, data: bytes) -> str:
    """Write PDF bytes to the path chosen in the save dialog."""
    text = str(raw_path or "").strip().strip('"')
    if not text or "\x00" in text:
        raise ReportError("沒有選擇儲存位置。")
    path = Path(text)
    if not path.is_absolute():
        raise ReportError("儲存位置不正確。")
    if path.exists() and path.is_dir():
        raise ReportError("請選擇檔案名稱，不要只選資料夾。")
    if not path.suffix:
        path = path.with_suffix(".pdf")
    parent = path.parent
    if not parent.is_dir():
        raise ReportError("找不到你選的資料夾。")
    try:
        path.write_bytes(data)
    except OSError as exc:
        raise ReportError("無法把 PDF 存到你選的位置。") from exc
    return str(path)


class DesktopApi:
    """Exposed to the page as window.pywebview.api."""

    def __init__(self) -> None:
        self._window = None

    def choose_pdf_path(self, filename: str = "") -> str:
        window = self._window
        if window is None:
            import webview

            window = webview.windows[0] if webview.windows else None
        if window is None:
            raise RuntimeError("無法開啟儲存對話框。")
        import webview

        try:
            chosen = window.create_file_dialog(
                webview.FileDialog.SAVE,
                directory=default_save_folder(),
                save_filename=safe_pdf_filename(filename),
                file_types=("PDF (*.pdf)",),
            )
        except Exception as exc:
            text = str(exc).strip()
            if text:
                raise RuntimeError(f"無法開啟儲存對話框：{text}") from exc
            raise RuntimeError("無法開啟儲存對話框。") from exc
        if not chosen:
            return ""
        picked = chosen if isinstance(chosen, str) else chosen[0]
        text = str(picked or "").strip()
        if not text:
            return ""
        path = Path(text)
        if not path.suffix:
            path = path.with_suffix(".pdf")
        return str(path)


desktop = DesktopApi()


def _free_port(start: int = 8765, end: int = 8775) -> int:
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("8765 到 8774 連接埠都在使用中。")


def _console_title() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.kernel32.SetConsoleTitleW("無線場勘")
    except Exception:
        pass


def _tell(message: str) -> None:
    print(message, flush=True)
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "無線場勘", 0x00000010)
    except Exception:
        pass


def _version_at_least(current: str, minimum: str) -> bool:
    def parts(text: str) -> tuple[int, ...]:
        numbers = []
        for piece in str(text).split("."):
            digits = ""
            for char in piece:
                if char.isdigit():
                    digits += char
                else:
                    break
            numbers.append(int(digits or "0"))
        return tuple(numbers)

    current_parts = parts(current)
    minimum_parts = parts(minimum)
    width = max(len(current_parts), len(minimum_parts))
    current_parts += (0,) * (width - len(current_parts))
    minimum_parts += (0,) * (width - len(minimum_parts))
    return current_parts >= minimum_parts


def _webview2_ready() -> bool:
    """True only when Windows can host the page in WebView2, not in a browser."""
    if os.name != "nt":
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
        ) as key:
            release, _type = winreg.QueryValueEx(key, "Release")
        if int(release) < 394802:
            return False
    except (OSError, ValueError, TypeError):
        return False

    clients = (
        "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",
        "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",
        "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",
    )
    hives = (
        winreg.HKEY_CURRENT_USER,
        winreg.HKEY_LOCAL_MACHINE,
    )
    suffixes = (
        r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}",
        r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}",
    )
    for guid in clients:
        for hive in hives:
            for suffix in suffixes:
                try:
                    with winreg.OpenKey(hive, suffix.format(guid=guid)) as key:
                        build, _type = winreg.QueryValueEx(key, "pv")
                except OSError:
                    continue
                if _version_at_least(str(build), "86.0.622.0") and str(build) not in {"0", "0.0.0.0"}:
                    return True
    return False


def _wait_http(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    last = "沒有回應"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = str(exc)
            time.sleep(0.1)
    raise RuntimeError(last)


def _stop_server(server, thread: threading.Thread | None) -> None:
    if server is not None:
        server.should_exit = True
        server.force_exit = True
    if thread is not None:
        thread.join(timeout=5)


def main() -> None:
    import uvicorn

    class _SurveyServer(uvicorn.Server):
        def install_signal_handlers(self) -> None:
            return

    _console_title()
    if not (web_dir() / "index.html").is_file():
        _tell("找不到場勘介面檔案。請整份資料夾一起複製，不要只複製 exe。")
        return
    if not _webview2_ready():
        _tell(_WEBVIEW2_MISSING)
        return

    server = None
    thread = None
    try:
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="info",
            access_log=False,
            reload=False,
        )
        server = _SurveyServer(config)
        thread = threading.Thread(target=server.run, name="survey-http", daemon=True)
        thread.start()
        _wait_http(url)
        print(f"READY {url}", flush=True)
        print(f"場勘資料：{data_dir()}", flush=True)
        print("場勘視窗已開啟。關閉視窗即結束程式。", flush=True)

        import webview

        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(
            "無線場勘",
            url,
            width=1360,
            height=860,
            min_size=(1024, 680),
            background_color="#10151c",
            text_select=True,
            js_api=desktop,
        )
        desktop._window = window
        storage = app_dir() / "data" / "webview2"
        webview.start(
            gui="edgechromium",
            debug=False,
            http_server=False,
            private_mode=True,
            storage_path=str(storage),
        )
    except Exception as exc:
        text = str(exc)
        lowered = text.lower()
        if "webview2" in lowered or "edge chromium" in lowered:
            _tell(_WEBVIEW2_MISSING)
        else:
            _tell(f"無法開啟場勘視窗：{text}")
    finally:
        _stop_server(server, thread)


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
