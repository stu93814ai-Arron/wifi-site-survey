"""本機場勘專案。一個專案可含多張平面圖。"""
from __future__ import annotations

import io
import json
import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from survey.paths import data_dir

_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()
_ID = re.compile(r"^[a-f0-9]{32}$")
_DEFAULT_HEAT_RADIUS = 0.13


class StoreError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _lock(pid: str) -> threading.Lock:
    with _GUARD:
        if pid not in _LOCKS:
            _LOCKS[pid] = threading.Lock()
        return _LOCKS[pid]


def _check_id(pid: str) -> None:
    if not _ID.fullmatch(pid or ""):
        raise StoreError("找不到這個專案。")


def _dir(pid: str) -> Path:
    _check_id(pid)
    return data_dir() / pid


def _json_path(pid: str) -> Path:
    return _dir(pid) / "project.json"


def _read(pid: str) -> dict:
    path = _json_path(pid)
    if not path.exists():
        raise StoreError("找不到這個專案。")
    return json.loads(path.read_text(encoding="utf-8"))


def _write(pid: str, doc: dict) -> dict:
    doc["updatedAt"] = _now()
    path = _json_path(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return doc


def _text(value, limit: int = 120) -> str:
    return str(value or "").replace("\x00", "").strip()[:limit]


def _clamp01(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, number))


def _thresholds(raw) -> dict:
    green = -67
    red = -80
    if isinstance(raw, dict):
        try:
            green = int(raw.get("green", green))
            red = int(raw.get("red", red))
        except (TypeError, ValueError):
            green, red = -67, -80
    green = min(-40, max(-85, green))
    red = min(green - 1, max(-95, red))
    return {"green": green, "red": red}


def _reading(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    bands = raw.get("bands") if isinstance(raw.get("bands"), dict) else {}
    clean_bands = {}
    for key in ("2.4", "5", "6"):
        item = bands.get(key)
        if not isinstance(item, dict):
            clean_bands[key] = None
            continue
        try:
            rssi = int(item.get("rssi"))
        except (TypeError, ValueError):
            clean_bands[key] = None
            continue
        clean_bands[key] = {
            "rssi": rssi,
            "channel": int(item.get("channel") or 0),
            "bssid": _text(item.get("bssid"), 32),
            "phy": _text(item.get("phy"), 24),
            "frequencyMhz": int(item.get("frequencyMhz") or 0),
        }
    best = raw.get("best") if isinstance(raw.get("best"), dict) else None
    clean_best = None
    if best and best.get("band") in ("2.4", "5", "6"):
        try:
            clean_best = {
                "band": best["band"],
                "rssi": int(best.get("rssi")),
                "channel": int(best.get("channel") or 0),
                "bssid": _text(best.get("bssid"), 32),
                "phy": _text(best.get("phy"), 24),
            }
        except (TypeError, ValueError):
            clean_best = None
    latency = raw.get("latency") if isinstance(raw.get("latency"), dict) else None
    clean_latency = None
    if latency:
        clean_latency = {
            "host": _text(latency.get("host"), 64),
            "sent": int(latency.get("sent") or 0),
            "received": int(latency.get("received") or 0),
            "avgMs": latency.get("avgMs"),
            "lossPct": latency.get("lossPct"),
        }
    return {
        "time": _text(raw.get("time"), 40),
        "ssid": _text(raw.get("ssid"), 64),
        "seen": bool(raw.get("seen")),
        "bands": clean_bands,
        "best": clean_best,
        "apCount": raw.get("apCount") if isinstance(raw.get("apCount"), dict) else {},
        "sameChannelOthers": raw.get("sameChannelOthers") if isinstance(raw.get("sameChannelOthers"), dict) else {},
        "interface": _text(raw.get("interface"), 160),
        "associated": bool(raw.get("associated")),
        "connectedSsid": _text(raw.get("connectedSsid"), 64),
        "roam": "connected" if raw.get("roam") == "connected" else "strongest",
        "latency": clean_latency,
    }


MAX_SPOTS_PER_FLOOR = 5000


def _spots(raw) -> list:
    spots = []
    if not isinstance(raw, list):
        return spots
    for item in raw[:MAX_SPOTS_PER_FLOOR]:
        if not isinstance(item, dict):
            continue
        spots.append(
            {
                "id": _text(item.get("id"), 40) or uuid.uuid4().hex,
                "name": _text(item.get("name"), 40) or "定點",
                "x": _clamp01(item.get("x")),
                "y": _clamp01(item.get("y")),
                "reading": _reading(item.get("reading")),
            }
        )
    return spots


def _routes(raw) -> list:
    routes = []
    if not isinstance(raw, list):
        return routes
    for item in raw[:80]:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status not in ("recording", "needs_path", "ready"):
            status = "needs_path"
        points = []
        for point in (item.get("points") or [])[:500]:
            if isinstance(point, dict):
                points.append({"x": _clamp01(point.get("x")), "y": _clamp01(point.get("y"))})
        samples = []
        for sample in (item.get("samples") or [])[:2000]:
            if not isinstance(sample, dict):
                continue
            try:
                stamp = float(sample.get("t"))
            except (TypeError, ValueError):
                stamp = 0.0
            samples.append({"t": stamp, "reading": _reading(sample.get("reading"))})
        routes.append(
            {
                "id": _text(item.get("id"), 40) or uuid.uuid4().hex,
                "name": _text(item.get("name"), 40) or "路線",
                "status": status,
                "points": points,
                "samples": samples,
            }
        )
    return routes


def list_projects() -> list[dict]:
    data_dir().mkdir(parents=True, exist_ok=True)
    found = []
    for path in data_dir().glob("*/project.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        found.append(
            {
                "id": doc.get("id"),
                "siteName": doc.get("siteName") or "未命名場所",
                "address": doc.get("address") or "",
                "date": doc.get("date") or "",
                "updatedAt": doc.get("updatedAt") or "",
                "floors": len(doc.get("floors") or []),
            }
        )
    found.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
    return found


def create_project(payload: dict) -> dict:
    site = _text(payload.get("siteName"), 80)
    if not site:
        raise StoreError("請填寫場所名稱。")
    pid = uuid.uuid4().hex
    today = datetime.now().strftime("%Y-%m-%d")
    doc = {
        "id": pid,
        "version": 1,
        "siteName": site,
        "address": _text(payload.get("address"), 160),
        "surveyor": _text(payload.get("surveyor"), 40),
        "date": _text(payload.get("date"), 20) or today,
        "targetSsid": "",
        "thresholds": {"green": -67, "red": -80},
        "sampleIntervalMs": 3000,
        "heatRadius": _DEFAULT_HEAT_RADIUS,
        "floors": [],
        "createdAt": _now(),
        "updatedAt": _now(),
    }
    folder = _dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "floors").mkdir(exist_ok=True)
    return _write(pid, doc)


def get_project(pid: str) -> dict:
    _check_id(pid)
    with _lock(pid):
        return _read(pid)


def update_project(pid: str, incoming: dict) -> dict:
    _check_id(pid)
    with _lock(pid):
        doc = _read(pid)
        doc["siteName"] = _text(incoming.get("siteName"), 80) or doc["siteName"]
        doc["address"] = _text(incoming.get("address"), 160)
        doc["surveyor"] = _text(incoming.get("surveyor"), 40)
        doc["date"] = _text(incoming.get("date"), 20) or doc.get("date") or ""
        doc["targetSsid"] = _text(incoming.get("targetSsid"), 64)
        doc["thresholds"] = _thresholds(incoming.get("thresholds"))
        try:
            interval = int(incoming.get("sampleIntervalMs") or 3000)
        except (TypeError, ValueError):
            interval = 3000
        doc["sampleIntervalMs"] = 2000 if interval <= 2000 else 5000 if interval >= 5000 else 3000
        try:
            radius = float(incoming.get("heatRadius", _DEFAULT_HEAT_RADIUS))
        except (TypeError, ValueError):
            radius = _DEFAULT_HEAT_RADIUS
        doc["heatRadius"] = min(0.45, max(0.06, radius))
        stored = {floor["id"]: floor for floor in doc.get("floors") or []}
        ordered = []
        seen = set()
        for item in incoming.get("floors") or []:
            if not isinstance(item, dict):
                continue
            fid = _text(item.get("id"), 40)
            if fid not in stored or fid in seen:
                continue
            floor = stored[fid]
            floor["name"] = _text(item.get("name"), 40) or floor["name"]
            floor["spots"] = _spots(item.get("spots"))
            floor["routes"] = _routes(item.get("routes"))
            ordered.append(floor)
            seen.add(fid)
        for fid, floor in stored.items():
            if fid not in seen:
                ordered.append(floor)
        doc["floors"] = ordered
        return _write(pid, doc)


def add_floors(pid: str, files: list[tuple[str, bytes]]) -> dict:
    _check_id(pid)
    if not files:
        raise StoreError("請選擇平面圖。")
    with _lock(pid):
        doc = _read(pid)
        folder = _dir(pid) / "floors"
        folder.mkdir(parents=True, exist_ok=True)
        added = 0
        for name, data in files[:30]:
            if len(data) > 25 * 1024 * 1024:
                raise StoreError(f"{name} 超過 25MB。")
            try:
                image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
                image.load()
            except (UnidentifiedImageError, OSError) as exc:
                raise StoreError(f"{name} 不是可用的圖片。請使用 PNG 或 JPG。") from exc
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGB")
            width, height = image.size
            long_side = max(width, height)
            if long_side > 4500:
                scale = 4500 / long_side
                image = image.resize(
                    (max(1, round(width * scale)), max(1, round(height * scale))),
                    Image.Resampling.LANCZOS,
                )
                width, height = image.size
            fid = uuid.uuid4().hex
            if image.mode == "RGBA":
                filename = f"{fid}.png"
                image.save(folder / filename, "PNG", optimize=True)
            else:
                filename = f"{fid}.jpg"
                image.convert("RGB").save(folder / filename, "JPEG", quality=90, optimize=True)
            stem = Path(name).stem
            doc["floors"].append(
                {
                    "id": fid,
                    "name": _text(stem, 40) or f"樓層 {len(doc['floors']) + 1}",
                    "file": filename,
                    "width": width,
                    "height": height,
                    "spots": [],
                    "routes": [],
                }
            )
            added += 1
        if added == 0:
            raise StoreError("沒有匯入任何平面圖。")
        return _write(pid, doc)


def delete_floor(pid: str, floor_id: str) -> dict:
    _check_id(pid)
    with _lock(pid):
        doc = _read(pid)
        kept = []
        removed = None
        for floor in doc["floors"]:
            if floor["id"] == floor_id:
                removed = floor
            else:
                kept.append(floor)
        if removed is None:
            raise StoreError("找不到這張平面圖。")
        file_path = _dir(pid) / "floors" / removed["file"]
        if file_path.exists():
            file_path.unlink()
        doc["floors"] = kept
        return _write(pid, doc)


def floor_file(pid: str, floor_id: str) -> Path:
    doc = get_project(pid)
    for floor in doc["floors"]:
        if floor["id"] == floor_id:
            path = (_dir(pid) / "floors" / floor["file"]).resolve()
            root = (_dir(pid) / "floors").resolve()
            if root not in path.parents:
                raise StoreError("找不到平面圖檔案。")
            if not path.exists():
                raise StoreError("找不到平面圖檔案。")
            return path
    raise StoreError("找不到這張平面圖。")


def delete_project(pid: str) -> None:
    _check_id(pid)
    with _lock(pid):
        folder = _dir(pid)
        if not folder.exists():
            raise StoreError("找不到這個專案。")
        shutil.rmtree(folder)
