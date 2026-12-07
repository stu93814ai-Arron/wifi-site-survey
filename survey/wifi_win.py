"""Windows 內建網卡掃描。一次掃描同時取得 2.4G、5G（以及看得到的 6G）。"""
from __future__ import annotations

import ctypes
import socket
import subprocess
import threading
import time
from ctypes import wintypes as w
from datetime import datetime

wlan = ctypes.WinDLL("wlanapi")
iphlpapi = ctypes.WinDLL("iphlpapi")
ws2 = ctypes.WinDLL("ws2_32")


class WifiError(RuntimeError):
    def __init__(self, message: str, winerror: int | None = None) -> None:
        super().__init__(message)
        self.winerror = winerror


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", GUID),
        ("strInterfaceDescription", ctypes.c_wchar * 256),
        ("isState", ctypes.c_uint),
    ]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", w.DWORD),
        ("dwIndex", w.DWORD),
        ("InterfaceInfo", WLAN_INTERFACE_INFO * 1),
    ]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [
        ("uSSIDLength", ctypes.c_ulong),
        ("ucSSID", ctypes.c_char * 32),
    ]


class WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [
        ("uRateSetLength", ctypes.c_ulong),
        ("usRateSet", ctypes.c_ushort * 126),
    ]


class WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", DOT11_SSID),
        ("uPhyId", ctypes.c_ulong),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11BssType", ctypes.c_uint),
        ("dot11BssPhyType", ctypes.c_uint),
        ("lRssi", ctypes.c_long),
        ("uLinkQuality", ctypes.c_ulong),
        ("bInRegDomain", ctypes.c_ubyte),
        ("usBeaconPeriod", ctypes.c_ushort),
        ("ullTimestamp", ctypes.c_ulonglong),
        ("ullHostTimestamp", ctypes.c_ulonglong),
        ("usCapabilityInformation", ctypes.c_ushort),
        ("ulChCenterFrequency", ctypes.c_ulong),
        ("wlanRateSet", WLAN_RATE_SET),
        ("ulIeOffset", ctypes.c_ulong),
        ("ulIeSize", ctypes.c_ulong),
    ]


class WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [
        ("dwTotalSize", w.DWORD),
        ("dwNumberOfItems", w.DWORD),
        ("wlanBssEntries", WLAN_BSS_ENTRY * 1),
    ]


class WLAN_NOTIFICATION_DATA(ctypes.Structure):
    _fields_ = [
        ("NotificationSource", w.DWORD),
        ("NotificationCode", w.DWORD),
        ("InterfaceGuid", GUID),
        ("dwDataSize", w.DWORD),
        ("pData", ctypes.c_void_p),
    ]


class ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [
        ("Address", w.DWORD),
        ("Status", w.DWORD),
        ("RoundTripTime", w.DWORD),
        ("DataSize", w.WORD),
        ("Reserved", w.WORD),
        ("Data", ctypes.c_void_p),
        ("OptionsTtl", ctypes.c_ubyte),
        ("OptionsTos", ctypes.c_ubyte),
        ("OptionsFlags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


WLAN_NOTIFICATION_CALLBACK = ctypes.WINFUNCTYPE(
    None, ctypes.POINTER(WLAN_NOTIFICATION_DATA), ctypes.c_void_p
)

DOT11_BSS_TYPE_ANY = 3
WLAN_NOTIFICATION_SOURCE_ACM = 0x00000008
WLAN_NOTIFICATION_ACM_SCAN_COMPLETE = 7
WLAN_NOTIFICATION_ACM_SCAN_FAIL = 8
WLAN_INTF_OPCODE_CURRENT_CONNECTION = 7
ERROR_SUCCESS = 0
ERROR_NOT_FOUND = 1168

STATE_LABEL = {
    0: "尚未就緒",
    1: "已連線",
    2: "點對點",
    3: "正在中斷",
    4: "未連線",
    5: "正在連線",
    6: "搜尋中",
    7: "驗證中",
}

PHY_LABEL = {
    0: "未知",
    1: "802.11",
    2: "802.11",
    3: "802.11",
    4: "802.11a",
    5: "802.11b",
    6: "802.11g",
    7: "802.11n",
    8: "802.11ac",
    9: "802.11ad",
    10: "802.11ax",
    11: "802.11be",
}

# 這台 Windows 11 的 WLAN_BSS_ENTRY 固定為 360 bytes，IE 另外放在陣列後面。
_BSS_STRIDE = ctypes.sizeof(WLAN_BSS_ENTRY)

wlan.WlanOpenHandle.argtypes = [
    w.DWORD,
    ctypes.c_void_p,
    ctypes.POINTER(w.DWORD),
    ctypes.POINTER(ctypes.c_void_p),
]
wlan.WlanOpenHandle.restype = w.DWORD
wlan.WlanCloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
wlan.WlanCloseHandle.restype = w.DWORD
wlan.WlanFreeMemory.argtypes = [ctypes.c_void_p]
wlan.WlanEnumInterfaces.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]
wlan.WlanEnumInterfaces.restype = w.DWORD
wlan.WlanScan.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
wlan.WlanScan.restype = w.DWORD
wlan.WlanGetNetworkBssList.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    w.DWORD,
    w.BOOL,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]
wlan.WlanGetNetworkBssList.restype = w.DWORD
wlan.WlanRegisterNotification.argtypes = [
    ctypes.c_void_p,
    w.DWORD,
    w.BOOL,
    WLAN_NOTIFICATION_CALLBACK,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
wlan.WlanRegisterNotification.restype = w.DWORD
wlan.WlanQueryInterface.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(GUID),
    w.DWORD,
    ctypes.c_void_p,
    ctypes.POINTER(w.DWORD),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(w.DWORD),
]
wlan.WlanQueryInterface.restype = w.DWORD

iphlpapi.IcmpCreateFile.argtypes = []
iphlpapi.IcmpCreateFile.restype = ctypes.c_void_p
iphlpapi.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
iphlpapi.IcmpSendEcho.argtypes = [
    ctypes.c_void_p,
    w.DWORD,
    ctypes.c_void_p,
    w.WORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    w.DWORD,
    w.DWORD,
]
iphlpapi.IcmpSendEcho.restype = w.DWORD
ws2.inet_addr.argtypes = [ctypes.c_char_p]
ws2.inet_addr.restype = w.DWORD


def _check(rc: int, action: str) -> None:
    if rc != ERROR_SUCCESS:
        message = ctypes.FormatError(rc).strip() or f"錯誤碼 {rc}"
        raise WifiError(f"{action}失敗：{message}", winerror=int(rc))


def copy_interface_guid(source: GUID) -> GUID:
    """把 GUID 的每個欄位抄進新物件。不可沿用指向 WlanEnumInterfaces 緩衝區的結構。"""
    owned = GUID()
    owned.Data1 = int(source.Data1)
    owned.Data2 = int(source.Data2)
    owned.Data3 = int(source.Data3)
    for index in range(8):
        owned.Data4[index] = int(source.Data4[index])
    return owned


def _interface_at(base: int, index: int) -> WLAN_INTERFACE_INFO:
    stride = ctypes.sizeof(WLAN_INTERFACE_INFO)
    start = base + 8 + index * stride
    return ctypes.cast(start, ctypes.POINTER(WLAN_INTERFACE_INFO)).contents


def connected_to_target(associated: dict | None, target: str) -> bool:
    if not associated:
        return False
    return str(associated.get("ssid") or "") == target


def association_reading(entries: list[dict], associated: dict) -> dict | None:
    """筆電已連上目標 Wi-Fi 時，採用實際連著的基地台，而不是聽得最大聲的那台。"""
    mac = str(associated.get("bssid") or "").upper()
    if not mac or mac == "00:00:00:00:00:00":
        return None
    match = next((entry for entry in entries if str(entry.get("bssid") or "").upper() == mac), None)
    if match is not None:
        return {
            "band": match["band"],
            "rssi": match["rssi"],
            "channel": match["channel"],
            "bssid": match["bssid"],
            "phy": match["phy"],
            "frequencyMhz": match["frequencyMhz"],
        }
    quality = associated.get("signalQuality")
    if not isinstance(quality, int):
        return {"band": "?", "rssi": -100, "channel": 0, "bssid": mac, "phy": associated.get("phy") or "", "frequencyMhz": 0}
    return {
        "band": "?",
        "rssi": int(round(quality / 2 - 100)),
        "channel": 0,
        "bssid": mac,
        "phy": associated.get("phy") or "",
        "frequencyMhz": 0,
    }


def snapshot_interface(listed_address: int) -> tuple[GUID, str, str]:
    """從列舉緩衝區抄出網卡。呼叫端可以接著釋放或覆蓋那塊緩衝區。"""
    info = ctypes.cast(listed_address, ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)).contents
    count = int(info.dwNumberOfItems)
    if count < 1:
        raise WifiError("這台電腦沒有可用的無線網卡。")
    chosen_index = 0
    for index in range(count):
        item = _interface_at(listed_address, index)
        if int(item.isState) == 1:
            chosen_index = index
            break
    chosen = _interface_at(listed_address, chosen_index)
    guid = copy_interface_guid(chosen.InterfaceGuid)
    name = str(chosen.strInterfaceDescription).rstrip("\x00")
    state = STATE_LABEL.get(int(chosen.isState), "未知")
    return guid, name, state


def decode_ssid(raw: bytes) -> str:
    if not raw:
        return ""
    for enc in ("utf-8", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def band_channel(freq_khz: int) -> tuple[str, int]:
    mhz = freq_khz / 1000.0
    if 2400 <= mhz <= 2500:
        return "2.4", int(round((mhz - 2407) / 5))
    if 4900 <= mhz < 5925:
        return "5", int(round((mhz - 5000) / 5))
    if 5925 <= mhz <= 7125:
        return "6", int(round((mhz - 5950) / 5))
    return "?", 0


def _mac(raw: bytes) -> str:
    return ":".join(f"{b:02X}" for b in raw)


class WifiScanner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scan_event = threading.Event()
        self._scan_done_at = 0.0
        self._scan_pending = False
        self._scan_mark = 0.0
        self._scan_seen_complete = False
        negotiated = w.DWORD()
        self._handle = ctypes.c_void_p()
        _check(
            wlan.WlanOpenHandle(2, None, ctypes.byref(negotiated), ctypes.byref(self._handle)),
            "開啟無線介面",
        )
        self._callback = WLAN_NOTIFICATION_CALLBACK(self._on_notification)
        _check(
            wlan.WlanRegisterNotification(
                self._handle,
                WLAN_NOTIFICATION_SOURCE_ACM,
                True,
                self._callback,
                None,
                None,
                None,
            ),
            "註冊掃描通知",
        )
        self._guid, self.interface_name, self.interface_state = self._read_interface()

    def _on_notification(self, data, _context) -> None:
        if not data:
            return
        src = int(data.contents.NotificationSource)
        code = int(data.contents.NotificationCode)
        if src == WLAN_NOTIFICATION_SOURCE_ACM and code in (
            WLAN_NOTIFICATION_ACM_SCAN_COMPLETE,
            WLAN_NOTIFICATION_ACM_SCAN_FAIL,
        ):
            self._scan_done_at = time.time()
            self._scan_event.set()

    def _read_interface(self) -> tuple[GUID, str, str]:
        listed = ctypes.c_void_p()
        _check(wlan.WlanEnumInterfaces(self._handle, None, ctypes.byref(listed)), "讀取網卡")
        try:
            if not listed.value:
                raise WifiError("讀取網卡失敗：沒有介面清單。")
            return snapshot_interface(int(listed.value))
        finally:
            if listed.value:
                wlan.WlanFreeMemory(listed)

    def status(self) -> dict:
        with self._lock:
            try:
                self._guid, self.interface_name, self.interface_state = self._read_interface()
            except WifiError:
                pass
            return {
                "ok": True,
                "interface": self.interface_name,
                "state": self.interface_state,
            }

    def scan_entries(self, timeout: float = 5.0, quick: bool = False) -> list[dict]:
        with self._lock:
            if quick:
                return self._quick_entries()
            self._await_scan(timeout)
            try:
                return self._read_bss()
            except WifiError as exc:
                if exc.winerror != ERROR_NOT_FOUND:
                    raise
            # GUID 若已失效，重抓介面後只重試一次。成功就不要把 1168 傳給使用者。
            self._guid, self.interface_name, self.interface_state = self._read_interface()
            self._await_scan(timeout)
            return self._read_bss()

    def _quick_entries(self) -> list[dict]:
        """路線錄製用。讀目前清單，不把每一筆都卡在完整掃描上。"""
        self._request_scan_if_due()
        try:
            entries = self._read_bss()
        except WifiError as exc:
            if exc.winerror != ERROR_NOT_FOUND:
                raise
            self._guid, self.interface_name, self.interface_state = self._read_interface()
            entries = self._read_bss()
        if entries or self._scan_seen_complete:
            return entries
        self._await_scan(4.0)
        return self._read_bss()

    def _request_scan_if_due(self) -> None:
        now = time.time()
        if now - self._scan_mark < 3.5:
            return
        self._scan_event.clear()
        rc = int(wlan.WlanScan(self._handle, ctypes.byref(self._guid), None, None, None))
        if rc == ERROR_SUCCESS:
            self._scan_pending = True
            self._scan_mark = now

    def _await_scan(self, timeout: float) -> None:
        started = time.time()
        already = self._scan_event.is_set()
        already_at = self._scan_done_at
        self._scan_event.clear()
        rc = int(wlan.WlanScan(self._handle, ctypes.byref(self._guid), None, None, None))
        if rc == ERROR_SUCCESS:
            self._scan_pending = True
            self._scan_mark = started
            mark = started
        elif self._scan_pending:
            # 新掃描沒接上，但上一筆還沒回報完成。先等它，不要立刻讀空清單。
            mark = self._scan_mark
            if already and already_at >= mark - 0.05:
                self._scan_pending = False
                self._scan_seen_complete = True
                return
        elif self._scan_seen_complete:
            # 沒有進行中的掃描（例如間隔太短被拒）時，讀上一筆結果。
            return
        else:
            # WlanScan 沒有回報完成，而且還沒有掃完過。先等，不要立刻讀空清單。
            mark = started
        deadline = started + timeout
        while time.time() < deadline:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            if not self._scan_event.wait(min(0.2, remaining)):
                continue
            if self._scan_done_at >= mark - 0.05:
                self._scan_pending = False
                self._scan_seen_complete = True
                return
            self._scan_event.clear()

    def _read_bss(self) -> list[dict]:
        listed = ctypes.c_void_p()
        rc = int(
            wlan.WlanGetNetworkBssList(
                self._handle,
                ctypes.byref(self._guid),
                None,
                DOT11_BSS_TYPE_ANY,
                False,
                None,
                ctypes.byref(listed),
            )
        )
        if rc != ERROR_SUCCESS:
            if listed.value:
                wlan.WlanFreeMemory(listed)
            _check(rc, "讀取基地台")
        try:
            header = ctypes.cast(listed, ctypes.POINTER(WLAN_BSS_LIST)).contents
            count = int(header.dwNumberOfItems)
            total = int(header.dwTotalSize)
            ptr = listed.value + 8
            end = listed.value + total
            found: list[dict] = []
            for _ in range(count):
                if ptr + _BSS_STRIDE > end:
                    break
                entry = ctypes.cast(ptr, ctypes.POINTER(WLAN_BSS_ENTRY)).contents
                length = int(entry.dot11Ssid.uSSIDLength)
                rssi = int(entry.lRssi)
                freq = int(entry.ulChCenterFrequency)
                if not (0 <= length <= 32 and -120 <= rssi <= -5 and 2000_000 <= freq <= 8000_000):
                    ptr += _BSS_STRIDE
                    continue
                band, channel = band_channel(freq)
                raw = bytes(entry.dot11Ssid.ucSSID[:length])
                found.append(
                    {
                        "ssid": decode_ssid(raw),
                        "bssid": _mac(bytes(entry.dot11Bssid)),
                        "rssi": rssi,
                        "quality": int(entry.uLinkQuality),
                        "band": band,
                        "channel": channel,
                        "frequencyMhz": round(freq / 1000),
                        "phy": PHY_LABEL.get(int(entry.dot11BssPhyType), "802.11"),
                    }
                )
                ptr += _BSS_STRIDE
            return found
        finally:
            wlan.WlanFreeMemory(listed)

    def networks(self) -> dict:
        entries = self.scan_entries()
        grouped: dict[str, dict] = {}
        for entry in entries:
            ssid = entry["ssid"]
            if not ssid:
                continue
            row = grouped.setdefault(
                ssid, {"ssid": ssid, "bands": {}, "apCount": 0}
            )
            row["apCount"] += 1
            band = entry["band"]
            previous = row["bands"].get(band)
            if previous is None or entry["rssi"] > previous["rssi"]:
                row["bands"][band] = {
                    "rssi": entry["rssi"],
                    "channel": entry["channel"],
                }
        rows = list(grouped.values())
        rows.sort(
            key=lambda row: max((item["rssi"] for item in row["bands"].values()), default=-999),
            reverse=True,
        )
        return {
            "interface": self.interface_name,
            "state": self.interface_state,
            "networks": rows,
            "apCount": len(entries),
        }

    def measure(self, ssid: str, quick: bool = False) -> dict:
        target = (ssid or "").strip()
        if not target:
            raise WifiError("請先選擇要檢測的 Wi-Fi。")
        entries = self.scan_entries(quick=quick)
        matched = [entry for entry in entries if entry["ssid"] == target]
        bands: dict[str, dict] = {}
        ap_count = {"2.4": 0, "5": 0, "6": 0}
        for entry in matched:
            ap_count[entry["band"]] = ap_count.get(entry["band"], 0) + 1
            current = bands.get(entry["band"])
            if current is None or entry["rssi"] > current["rssi"]:
                bands[entry["band"]] = {
                    "rssi": entry["rssi"],
                    "channel": entry["channel"],
                    "bssid": entry["bssid"],
                    "phy": entry["phy"],
                    "frequencyMhz": entry["frequencyMhz"],
                }
        best = None
        for band, item in bands.items():
            if best is None or item["rssi"] > best["rssi"]:
                best = {"band": band, **item}
        associated = self.current_connection()
        roam = "strongest"
        if connected_to_target(associated, target):
            linked = association_reading(entries, associated)
            if linked is not None:
                best = linked
                roam = "connected"
        others = {"2.4": 0, "5": 0, "6": 0}
        for entry in entries:
            chosen = bands.get(entry["band"])
            if chosen and entry["channel"] == chosen["channel"] and entry["bssid"] != chosen["bssid"]:
                others[entry["band"]] = others.get(entry["band"], 0) + 1
        return {
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "ssid": target,
            "seen": best is not None,
            "bands": {
                "2.4": bands.get("2.4"),
                "5": bands.get("5"),
                "6": bands.get("6"),
            },
            "best": best,
            "apCount": ap_count,
            "sameChannelOthers": others,
            "interface": self.interface_name,
            "associated": bool(connected_to_target(associated, target)),
            "connectedSsid": associated.get("ssid") if associated else "",
            "roam": roam,
        }

    def current_connection(self) -> dict | None:
        with self._lock:
            return self._current_connection()

    def _current_connection(self) -> dict | None:
        size = w.DWORD()
        data = ctypes.c_void_p()
        kind = w.DWORD()
        rc = wlan.WlanQueryInterface(
            self._handle,
            ctypes.byref(self._guid),
            WLAN_INTF_OPCODE_CURRENT_CONNECTION,
            None,
            ctypes.byref(size),
            ctypes.byref(data),
            ctypes.byref(kind),
        )
        if rc != ERROR_SUCCESS or not data.value or size.value < 560:
            return None
        try:
            raw = ctypes.string_at(data.value, int(size.value))
        finally:
            wlan.WlanFreeMemory(data)
        # isState(4) + mode(4) + profile WCHAR[256] = 520，其後是 DOT11_SSID。
        if len(raw) < 520 + 36:
            return None
        ssid_len = int.from_bytes(raw[520:524], "little")
        if not 0 <= ssid_len <= 32:
            return None
        ssid = decode_ssid(raw[524:524 + ssid_len]) if ssid_len else ""
        mac_at = 520 + 36 + 4
        bssid = _mac(raw[mac_at:mac_at + 6]) if len(raw) >= mac_at + 6 else ""
        phy = ""
        quality = None
        if len(raw) >= 580:
            phy = PHY_LABEL.get(int.from_bytes(raw[568:572], "little"), "")
            level = int.from_bytes(raw[576:580], "little")
            if 0 <= level <= 100:
                quality = level
        return {"ssid": ssid, "bssid": bssid, "phy": phy, "signalQuality": quality}

    def ping_gateway(self, count: int = 4) -> dict:
        gateway = default_gateway()
        if not gateway:
            raise WifiError("找不到預設閘道。請先連上 Wi-Fi，再測試延遲。")
        return ping_host(gateway, count=count)


def default_gateway() -> str:
    script = (
        "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' "
        "| Sort-Object RouteMetric | Select-Object -First 1).NextHop"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WifiError("無法查詢預設閘道。") from exc
    hop = (completed.stdout or "").strip().splitlines()
    hop = hop[-1].strip() if hop else ""
    if not hop or hop.lower() == "0.0.0.0":
        return ""
    try:
        socket.inet_aton(hop)
    except OSError:
        return ""
    return hop


def ping_host(host: str, count: int = 4, timeout_ms: int = 1000) -> dict:
    ip = ws2.inet_addr(host.encode("ascii"))
    if int(ip) == 0xFFFFFFFF:
        raise WifiError("閘道位址無法使用。")
    handle = iphlpapi.IcmpCreateFile()
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise WifiError("無法發送延遲測試。")
    payload = b"survey-ping"
    reply_size = ctypes.sizeof(ICMP_ECHO_REPLY) + len(payload) + 16
    times: list[int] = []
    try:
        for _ in range(count):
            reply = ctypes.create_string_buffer(reply_size)
            sent = iphlpapi.IcmpSendEcho(
                handle,
                ip,
                payload,
                len(payload),
                None,
                reply,
                reply_size,
                timeout_ms,
            )
            if sent:
                parsed = ctypes.cast(reply, ctypes.POINTER(ICMP_ECHO_REPLY)).contents
                if int(parsed.Status) == 0:
                    times.append(int(parsed.RoundTripTime))
    finally:
        iphlpapi.IcmpCloseHandle(handle)
    received = len(times)
    return {
        "host": host,
        "sent": count,
        "received": received,
        "avgMs": round(sum(times) / received) if received else None,
        "lossPct": round((count - received) * 100 / count),
    }


_scanner: WifiScanner | None = None
_scanner_error: str | None = None
_scanner_lock = threading.Lock()


def get_scanner() -> WifiScanner:
    global _scanner, _scanner_error
    with _scanner_lock:
        if _scanner is not None:
            return _scanner
        if _scanner_error:
            raise WifiError(_scanner_error)
        try:
            _scanner = WifiScanner()
        except WifiError as exc:
            _scanner_error = str(exc)
            raise
        except OSError as exc:
            _scanner_error = f"無法使用無線網卡：{exc}"
            raise WifiError(_scanner_error) from exc
        return _scanner


def scanner_status() -> dict:
    try:
        return get_scanner().status()
    except WifiError as exc:
        return {"ok": False, "interface": "", "state": "", "error": str(exc)}
