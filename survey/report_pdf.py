"""把場勘做成給客戶看的橫式 PDF。"""
from __future__ import annotations

import base64
import html
import shutil
import subprocess
import tempfile
from pathlib import Path


class ReportError(RuntimeError):
    pass


def _edge() -> Path:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    found = shutil.which("msedge")
    if found:
        return Path(found)
    raise ReportError("這台電腦沒有 Microsoft Edge，無法匯出 PDF。")


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _dbm(item) -> str:
    if not item or item.get("rssi") is None:
        return "—"
    return str(int(item["rssi"]))


def _best(reading: dict | None) -> tuple[int | None, str]:
    if not reading or not reading.get("seen") or not reading.get("best"):
        return None, ""
    best = reading["best"]
    try:
        return int(best["rssi"]), str(best.get("band") or "")
    except (TypeError, ValueError):
        return None, ""


def classify(reading: dict | None, green: int, red: int) -> tuple[str, str]:
    rssi, _band = _best(reading)
    if rssi is None:
        return "down", "斷線"
    if rssi >= green:
        return "good", "優良"
    if rssi >= red:
        return "mid", "勉強"
    return "poor", "不足"


def _clock(value: str) -> str:
    if not value:
        return "—"
    text = value.replace("T", " ")
    for mark in ("+", "Z"):
        if mark in text[10:]:
            text = text.split(mark)[0]
    return text[:19]


def _band_item(reading: dict | None, band: str) -> dict | None:
    if not reading:
        return None
    bands = reading.get("bands") if isinstance(reading.get("bands"), dict) else {}
    item = bands.get(band)
    if not isinstance(item, dict) or item.get("rssi") is None:
        return None
    return item


def _band_text(reading: dict | None, band: str) -> str:
    item = _band_item(reading, band)
    if not item:
        return "—"
    try:
        rssi = int(item["rssi"])
    except (TypeError, ValueError):
        return "—"
    channel = item.get("channel") or "—"
    phy = str(item.get("phy") or "").strip()
    extra = " · ".join(part for part in (f"CH {channel}", phy) if part)
    signal = f"{rssi} dBm"
    if extra:
        return f"{signal}<br><span class='detail'>{_esc(extra)}</span>"
    return signal


def _mac_cell(value) -> str:
    text = str(value or "").strip()
    if not text:
        return "—"
    return f"<span class='addr'>{_esc(text)}</span>"


def _bssid_cell(reading: dict | None, band: str) -> str:
    item = _band_item(reading, band)
    if not item:
        return "—"
    return _mac_cell(item.get("bssid"))


def _best_bssid_cell(reading: dict | None) -> str:
    if not reading or not reading.get("seen"):
        return "—"
    best = reading.get("best") if isinstance(reading.get("best"), dict) else None
    if not best:
        return "—"
    bssid = str(best.get("bssid") or "").strip()
    if not bssid:
        item = _band_item(reading, str(best.get("band") or ""))
        if item:
            bssid = str(item.get("bssid") or "").strip()
    return _mac_cell(bssid)


def _latency(reading: dict | None) -> str:
    latency = (reading or {}).get("latency") if reading else None
    if not latency or latency.get("avgMs") is None:
        return "—"
    loss = latency.get("lossPct")
    loss_text = f"，遺失 {int(loss)}%" if loss else ""
    return f"{int(latency['avgMs'])} ms{loss_text}"


def _rows_for_floor(floor: dict, green: int, red: int) -> list[dict]:
    rows = []
    for spot in floor.get("spots") or []:
        key, label = classify(spot.get("reading"), green, red)
        rssi, band = _best(spot.get("reading"))
        rows.append(
            {
                "kind": "定點",
                "name": spot.get("name") or "定點",
                "reading": spot.get("reading"),
                "key": key,
                "label": label,
                "rssi": rssi,
                "band": band,
            }
        )
    for route in floor.get("routes") or []:
        samples = [sample for sample in route.get("samples") or [] if sample.get("reading")]
        for index, sample in enumerate(samples, start=1):
            key, label = classify(sample.get("reading"), green, red)
            rssi, band = _best(sample.get("reading"))
            rows.append(
                {
                    "kind": route.get("name") or "路線",
                    "routeId": route.get("id") or "",
                    "name": f"{index}",
                    "reading": sample.get("reading"),
                    "key": key,
                    "label": label,
                    "rssi": rssi,
                    "band": band,
                    "pending": route.get("status") != "ready",
                }
            )
    return rows


def _summary(project: dict) -> dict:
    green = int(project["thresholds"]["green"])
    red = int(project["thresholds"]["red"])
    counts = {"good": 0, "mid": 0, "poor": 0, "down": 0}
    worst = None
    total = 0
    for floor in project.get("floors") or []:
        for row in _rows_for_floor(floor, green, red):
            total += 1
            counts[row["key"]] += 1
            if row["rssi"] is None:
                continue
            if worst is None or row["rssi"] < worst["rssi"]:
                worst = {
                    "rssi": row["rssi"],
                    "floor": floor.get("name") or "",
                    "where": f"{row['kind']} {row['name']}",
                    "label": row["label"],
                }
    return {"total": total, "counts": counts, "worst": worst, "green": green, "red": red}


def _route_stats(route: dict, green: int, red: int) -> str:
    values = []
    down = 0
    for sample in route.get("samples") or []:
        rssi, _band = _best(sample.get("reading"))
        if rssi is None:
            down += 1
        else:
            values.append(rssi)
    if not values and down == 0:
        return "沒有樣本"
    parts = []
    if values:
        parts.append(f"最弱 {min(values)} dBm")
        parts.append(f"平均 {round(sum(values) / len(values))} dBm")
        parts.append(f"最強 {max(values)} dBm")
    if down:
        parts.append(f"斷線 {down} 次")
    if route.get("status") != "ready":
        parts.append("尚未畫到平面圖上")
    return "，".join(parts)


def _sheet_columns(show_6: bool) -> list[tuple[str, str, str]]:
    """(css class, header, width). Widths sum to 100% and include a column only when it has data."""
    if show_6:
        return [
            ("kind", "類型", "3.5%"),
            ("name", "點位", "4.8%"),
            ("sig", "2.4G", "8%"),
            ("mac", "2.4G BSSID", "10.5%"),
            ("sig", "5G", "8%"),
            ("mac", "5G BSSID", "10.5%"),
            ("sig", "6G", "8%"),
            ("mac", "6G BSSID", "10.5%"),
            ("sig", "採用", "6%"),
            ("mac", "採用 BSSID", "10.5%"),
            ("band", "頻段", "3.6%"),
            ("status", "狀態", "3.6%"),
            ("late", "延遲", "5.5%"),
            ("when", "時間", "7%"),
        ]
    return [
        ("kind", "類型", "4%"),
        ("name", "點位", "5.5%"),
        ("sig", "2.4G", "11%"),
        ("mac", "2.4G BSSID", "12%"),
        ("sig", "5G", "11%"),
        ("mac", "5G BSSID", "12%"),
        ("sig", "採用", "7%"),
        ("mac", "採用 BSSID", "12%"),
        ("band", "頻段", "4.5%"),
        ("status", "狀態", "4.5%"),
        ("late", "延遲", "6.5%"),
        ("when", "時間", "10%"),
    ]


def _row_html(row: dict, show_6: bool) -> str:
    reading = row.get("reading") or {}
    cells = [
        _td("kind", _esc(row.get("kind"))),
        _td("name", _esc(row.get("name"))),
        _td("sig", _band_text(reading, "2.4")),
        _td("mac", _bssid_cell(reading, "2.4")),
        _td("sig", _band_text(reading, "5")),
        _td("mac", _bssid_cell(reading, "5")),
    ]
    if show_6:
        cells.extend(
            [
                _td("sig", _band_text(reading, "6")),
                _td("mac", _bssid_cell(reading, "6")),
            ]
        )
    cells.extend(
        [
            _td("sig", "—" if row.get("rssi") is None else f"{row['rssi']} dBm"),
            _td("mac", _best_bssid_cell(reading)),
            _td("band", _esc({"2.4": "2.4G", "5": "5G", "6": "6G"}.get(row.get("band"), "—"))),
            _td("status", _esc(row.get("label"))),
            _td("late", _esc(_latency(reading))),
            _td("when", _esc(_clock(reading.get("time") or ""))),
        ]
    )
    return f"<tr class=\"{_esc(row.get('key'))}\">" + "".join(cells) + "</tr>"


def _sheet_table(show_6: bool, body_rows: list[str]) -> str:
    columns = _sheet_columns(show_6)
    colgroup = "".join(f'<col style="width:{width}">' for _css, _label, width in columns)
    head = "".join(f'<th class="{css}">{_esc(label)}</th>' for css, label, _width in columns)
    if body_rows:
        body = "".join(body_rows)
    else:
        body = f'<tr><td class="empty" colspan="{len(columns)}">這一層還沒有檢測。</td></tr>'
    dense = " dense" if show_6 else ""
    return (
        f'<table class="sheet{dense}"><colgroup>{colgroup}</colgroup>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    )


def _td(css: str, inner: str) -> str:
    return f'<td class="{css}">{inner}</td>'


def _band_figures(image_uris: dict[str, str], base: str, title: str) -> str:
    titled = []
    for key, label in (("2.4", "2.4G"), ("5", "5G")):
        uri = image_uris.get(f"{base}::{key}")
        if uri:
            titled.append((label, uri))
    if len(titled) >= 2:
        return "".join(
            f"<h3>{_esc(title)} · {_esc(label)}</h3><div class='figure'><img src='{_esc(uri)}' alt='{_esc(title)} {_esc(label)}'></div>"
            for label, uri in titled
        )
    single = image_uris.get(base) or (titled[0][1] if titled else "")
    if not single:
        return "<p class='missing'>這張平面圖沒有可輸出的畫面。</p>"
    return f"<h3>{_esc(title)}</h3><div class='figure'><img src='{_esc(single)}' alt='{_esc(title)}'></div>"


def render_html(project: dict, image_uris: dict[str, str]) -> str:
    summary = _summary(project)
    green = summary["green"]
    red = summary["red"]
    counts = summary["counts"]
    worst = summary["worst"]
    if summary["total"] == 0:
        conclusion = "這份專案還沒有檢測資料。"
    elif counts["down"]:
        conclusion = f"共 {summary['total']} 個實測點，其中 {counts['down']} 個掃不到指定的 Wi-Fi。"
    elif counts["poor"]:
        conclusion = f"共 {summary['total']} 個實測點，有 {counts['poor']} 個低於不足門檻。"
    else:
        conclusion = f"共 {summary['total']} 個實測點，沒有低於不足門檻的位置。"
    if worst:
        conclusion += f" 仍看得到訊號的最弱位置是{_esc(worst['floor'])}的{_esc(worst['where'])}，{worst['rssi']} dBm（{worst['label']}）。"
    ssid = project.get("targetSsid") or "尚未指定"
    interface = ""
    for floor in project.get("floors") or []:
        for spot in floor.get("spots") or []:
            interface = (spot.get("reading") or {}).get("interface") or interface
        if interface:
            break
    meta_rows = [
        ("場所", project.get("siteName") or ""),
        ("地址", project.get("address") or ""),
        ("調查日期", project.get("date") or ""),
        ("調查人", project.get("surveyor") or ""),
        ("目標 Wi-Fi", ssid),
        ("檢測網卡", interface),
    ]
    meta_html = "".join(
        f"<div><span>{_esc(label)}</span><strong>{_esc(value) if value else '—'}</strong></div>"
        for label, value in meta_rows
    )
    floors_html = []
    for floor in project.get("floors") or []:
        figure = _band_figures(image_uris, floor["id"], "定點")
        floor_rows = _rows_for_floor(floor, green, red)
        spot_rows = [row for row in floor_rows if row.get("kind") == "定點"]
        spot_section = ""
        if spot_rows:
            show_spot_6 = any(_band_item(row.get("reading"), "6") for row in spot_rows)
            spot_section = _sheet_table(show_spot_6, [_row_html(row, show_spot_6) for row in spot_rows])
        route_blocks = []
        for route in floor.get("routes") or []:
            route_rows = [row for row in floor_rows if row.get("routeId") == route.get("id")]
            route_figure = _band_figures(image_uris, f"{floor['id']}::{route.get('id')}", route.get("name") or "路線")
            show_route_6 = any(_band_item(row.get("reading"), "6") for row in route_rows)
            route_blocks.append(
                f"""
                <section class="route-block">
                  <p class="route-note">{_esc(_route_stats(route, green, red))}。圖上的編號與下表編號相同。筆電有連上這個 Wi-Fi 時，採用 BSSID 是當時實際連上的基地台；沒連上時，則是聽得較強的那一台。</p>
                  {route_figure}
                  {_sheet_table(show_route_6, [_row_html(row, show_route_6) for row in route_rows])}
                </section>
                """
            )
        floors_html.append(
            f"""
            <section class="floor">
              <h2>{_esc(floor.get("name") or "樓層")}</h2>
              {figure}
              <p class="note">定點與每一條路線分開畫。2.4G 與 5G 都量到時，各出一張圖；只有一個頻段時維持一張。畫面上方的「只看 2.4G／只看 5G」與這裡同一套。</p>
              {spot_section}
              {''.join(route_blocks)}
            </section>
            """
        )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<title>無線場勘報告</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm 13mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    color: #1c2430;
    font-family: "Microsoft JhengHei UI", "Microsoft JhengHei", "Segoe UI", sans-serif;
    font-size: 12px;
    line-height: 1.45;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  h1 {{ margin: 0; font-size: 28px; letter-spacing: 0.04em; }}
  h2 {{ margin: 0 0 8px; font-size: 20px; }}
  h3 {{ margin: 14px 0 6px; font-size: 16px; }}
  .route-block {{ break-before: page; }}
  .cover-bar {{
    background: #143528;
    color: white;
    padding: 22px 24px;
    border-radius: 12px;
  }}
  .cover-bar p {{ margin: 6px 0 0; color: #d5efe3; }}
  .meta {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px 18px;
    margin: 16px 0;
    color: #3e4e62;
    font-size: 11px;
  }}
  .meta div {{ border-bottom: 1px solid #e1e7ef; padding-bottom: 6px; }}
  .meta span {{ display: block; color: #66758a; font-size: 11px; }}
  .meta strong {{ font-size: 14px; }}
  .legend {{ display: flex; gap: 16px; margin: 8px 0 14px; }}
  .swatch {{ display: flex; align-items: center; gap: 6px; }}
  .swatch i {{ width: 14px; height: 14px; border-radius: 3px; display: block; }}
  .cards {{ display: flex; gap: 10px; margin: 8px 0 12px; }}
  .card {{
    flex: 1;
    background: #f4f7f5;
    border-radius: 10px;
    padding: 10px 12px;
  }}
  .card b {{ display: block; font-size: 22px; }}
  .card span {{ color: #5d6b7c; }}
  .floor {{ break-before: page; }}
  .figure img {{ width: 100%; border-radius: 8px; border: 1px solid #d5dde6; }}
  .note, .route-note {{ color: #526173; margin: 8px 0; }}
  table.sheet {{
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
    margin-top: 6px;
    font-size: 11px;
  }}
  table.sheet th {{
    background: #143528;
    color: white;
    text-align: left;
    padding: 4px 3px;
    font-weight: 600;
    font-size: 10px;
    line-height: 1.2;
    white-space: nowrap;
    word-break: keep-all;
    overflow-wrap: normal;
  }}
  table.sheet td {{
    border-bottom: 1px solid #e4ebf2;
    padding: 4px 3px;
    vertical-align: top;
    font-size: 11px;
    line-height: 1.35;
    white-space: normal;
    word-break: break-word;
    overflow-wrap: anywhere;
  }}
  table.sheet tr {{ break-inside: avoid; page-break-inside: avoid; }}
  table.sheet td.mac,
  table.sheet td.band,
  table.sheet td.status,
  table.sheet .addr {{
    white-space: nowrap;
    word-break: normal;
    overflow-wrap: normal;
  }}
  table.sheet .detail {{
    display: block;
    margin-top: 1px;
    color: #3e4e62;
    font-size: 10px;
    line-height: 1.3;
    white-space: nowrap;
  }}
  table.sheet .addr {{
    font-family: Consolas, "Cascadia Mono", "Courier New", monospace;
    font-size: 10px;
    letter-spacing: 0;
  }}
  table.sheet.dense th,
  table.sheet.dense .addr,
  table.sheet.dense .detail {{
    font-size: 9px;
  }}
  tr.mid td {{ background: #fff8e8; }}
  tr.poor td {{ background: #fdeceb; }}
  tr.down td {{ background: #eceff3; }}
  .missing {{ padding: 24px; background: #f4f6f8; border-radius: 8px; }}
</style>
</head>
<body>
  <section class="cover">
    <div class="cover-bar">
      <h1>無線訊號場勘報告</h1>
      <p>同一次掃描記錄 2.4G 與 5G。圖上顏色採用較強的頻段，用來表示該位置較可能得到的連線品質。</p>
    </div>
    <div class="meta">{meta_html}</div>
    <div class="legend">
      <div class="swatch"><i style="background:#1f9d55"></i>優良　≥ {green} dBm</div>
      <div class="swatch"><i style="background:#e2b340"></i>勉強　{red} ～ {green - 1} dBm</div>
      <div class="swatch"><i style="background:#d84c3c"></i>不足　低於 {red} dBm</div>
      <div class="swatch"><i style="background:#1a1d21"></i>斷線　掃不到指定 Wi-Fi</div>
    </div>
    <div class="cards">
      <div class="card"><b>{summary["total"]}</b><span>實測點</span></div>
      <div class="card"><b>{counts["good"]}</b><span>優良</span></div>
      <div class="card"><b>{counts["mid"]}</b><span>勉強</span></div>
      <div class="card"><b>{counts["poor"] + counts["down"]}</b><span>不足或斷線</span></div>
    </div>
    <p>{conclusion}</p>
  </section>
  {''.join(floors_html)}
</body>
</html>
"""


def build_pdf(project: dict, images: dict[str, bytes]) -> tuple[bytes, str]:
    edge = _edge()
    with tempfile.TemporaryDirectory(prefix="survey-pdf-") as temp_name:
        folder = Path(temp_name)
        image_uris: dict[str, str] = {}
        for key, blob in images.items():
            if not blob:
                continue
            mime = "image/png" if blob.startswith(b"\x89PNG") else "image/jpeg"
            encoded = base64.b64encode(blob).decode("ascii")
            image_uris[str(key)] = f"data:{mime};base64,{encoded}"
        html_path = folder / "report.html"
        html_path.write_text(render_html(project, image_uris), encoding="utf-8")
        pdf_path = folder / "report.pdf"
        profile = folder / "profile"
        command = [
            str(edge),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--disable-extensions",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile}",
            f"--print-to-pdf={pdf_path}",
            html_path.resolve().as_uri(),
        ]
        completed = subprocess.run(command, capture_output=True, timeout=90, check=False)
        if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
            detail = (completed.stderr or b"").decode("utf-8", "replace")[-500:]
            raise ReportError(f"PDF 沒有產生。{detail}".strip())
        site = project.get("siteName") or "場勘"
        date = project.get("date") or "報告"
        filename = f"無線場勘-{site}-{date}.pdf"
        return pdf_path.read_bytes(), filename


def decode_image(value: str) -> bytes:
    if not value or "," not in value:
        raise ReportError("平面圖畫面不完整，請先打開該樓層再匯出。")
    try:
        return base64.b64decode(value.split(",", 1)[1], validate=False)
    except (ValueError, TypeError) as exc:
        raise ReportError("平面圖畫面無法讀取。") from exc
