"""GUID 必須在介面清單被覆蓋後仍然保持原值。不開啟網卡，也不讀寫場勘專案。"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from survey.store import MAX_SPOTS_PER_FLOOR, _spots
from survey.wifi_win import (
    WLAN_INTERFACE_INFO,
    copy_interface_guid,
    snapshot_interface,
    _interface_at,
)


CONNECTED = 0xA1B2C3D4
CONNECTED_DATA4 = bytes(range(0x10, 0x18))
IDLE = 0x01020304
IDLE_DATA4 = bytes(range(0x80, 0x88))


def _fill(buf, index: int, data1: int, data4: bytes, name: str, state: int) -> None:
    item = _interface_at(ctypes.addressof(buf), index)
    item.InterfaceGuid.Data1 = data1
    item.InterfaceGuid.Data2 = 0x5566
    item.InterfaceGuid.Data3 = 0x7788
    for offset, value in enumerate(data4):
        item.InterfaceGuid.Data4[offset] = value
    item.strInterfaceDescription = name
    item.isState = state


def _list_buffer() -> ctypes.Array:
    size = 8 + 2 * ctypes.sizeof(WLAN_INTERFACE_INFO)
    buf = ctypes.create_string_buffer(size)
    header = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint))
    header[0] = 2
    header[1] = 0
    _fill(buf, 0, IDLE, IDLE_DATA4, "Idle Adapter", 4)
    _fill(buf, 1, CONNECTED, CONNECTED_DATA4, "Survey Adapter", 1)
    return buf


def _guid_bytes(guid) -> tuple[int, int, int, bytes]:
    return int(guid.Data1), int(guid.Data2), int(guid.Data3), bytes(guid.Data4)


def _read_then_overwrite(buf):
    """與 WifiScanner._read_interface 相同：先抄出，finally 再覆蓋緩衝區。"""
    try:
        return snapshot_interface(ctypes.addressof(buf))
    finally:
        ctypes.memset(buf, 0xA5, ctypes.sizeof(buf))


def check_guid() -> None:
    buf = _list_buffer()
    alias = _interface_at(ctypes.addressof(buf), 1).InterfaceGuid
    alias_before = _guid_bytes(alias)
    ctypes.memset(buf, 0xFF, ctypes.sizeof(buf))
    alias_after = _guid_bytes(alias)
    if alias_before == alias_after:
        raise SystemExit("GUID_TEST FAIL: aliased GUID did not change when the list buffer was overwritten")

    buf = _list_buffer()
    stored, name, state = _read_then_overwrite(buf)
    got = _guid_bytes(stored)
    expected = (CONNECTED, 0x5566, 0x7788, CONNECTED_DATA4)
    inside = ctypes.addressof(buf) <= ctypes.addressof(stored) < ctypes.addressof(buf) + ctypes.sizeof(buf)
    print(
        "alias_mutated",
        f"Data1 {alias_before[0]:#x} -> {alias_after[0]:#x}",
        "stored",
        f"Data1 {got[0]:#x}",
        "Data4",
        got[3].hex(),
        "name",
        name,
        "state",
        state,
        "aliases_buffer",
        inside,
    )
    if got != expected or name != "Survey Adapter" or state != "已連線" or inside:
        raise SystemExit(f"GUID_TEST FAIL: stored={got} name={name!r} state={state!r} aliases={inside}")
    print("GUID_TEST PASS")


def check_copy_helper() -> None:
    raw = ctypes.create_string_buffer(ctypes.sizeof(WLAN_INTERFACE_INFO))
    view = ctypes.cast(raw, ctypes.POINTER(WLAN_INTERFACE_INFO)).contents.InterfaceGuid
    view.Data1 = 0x11223344
    view.Data2 = 0xABCD
    view.Data3 = 0x9876
    for index, value in enumerate(b"\x01\x23\x45\x67\x89\xAB\xCD\xEF"):
        view.Data4[index] = value
    owned = copy_interface_guid(view)
    ctypes.memset(raw, 0x5A, ctypes.sizeof(raw))
    if _guid_bytes(owned) != (0x11223344, 0xABCD, 0x9876, b"\x01\x23\x45\x67\x89\xAB\xCD\xEF"):
        raise SystemExit(f"GUID_TEST FAIL: copy_interface_guid changed after overwrite: {_guid_bytes(owned)}")
    if ctypes.addressof(owned) == ctypes.addressof(view):
        raise SystemExit("GUID_TEST FAIL: copy_interface_guid returned the original object")


def check_spots() -> None:
    if MAX_SPOTS_PER_FLOOR < 2000:
        raise SystemExit(f"SPOT_CAP FAIL: {MAX_SPOTS_PER_FLOOR}")
    made = [
        {"id": f"s{index}", "name": f"定點 {index}", "x": 0.25, "y": 0.75, "reading": None}
        for index in range(2500)
    ]
    kept = _spots(made)
    capped = _spots(made * 3)
    print("SPOT_CAP", MAX_SPOTS_PER_FLOOR, "kept", len(kept), "capped", len(capped))
    if len(kept) != 2500 or len(capped) != MAX_SPOTS_PER_FLOOR:
        raise SystemExit("SPOT_CAP FAIL")


if __name__ == "__main__":
    check_copy_helper()
    check_guid()
    check_spots()
