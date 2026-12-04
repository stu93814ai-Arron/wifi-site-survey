"""Rebuild the copy-and-run Windows folder. Uses this PC's .venv; the output does not."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "無線場勘"
ZIP_PATH = ROOT / "dist" / "無線場勘.zip"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

GUIDE = """無線場勘（可攜版）

把整個「無線場勘」資料夾複製到其他 Windows 10 或 Windows 11 電腦（要連同 _internal 資料夾）。不要只複製 exe，也不必安裝 Python。

在那台電腦連按兩下「無線場勘.exe」。會開啟場勘視窗，不會打開瀏覽器。關閉視窗即結束；旁邊的命令列視窗是執行狀態，使用中請不要先關掉。

場勘專案存在這個資料夾裡的 data\\projects。換電腦時請整份資料夾一起複製，資料才會跟著走。

這支程式使用該電腦自己的無線網卡，不會綁定某一台電腦。
視窗需要 Windows 內建的 WebView2（Windows 11，以及有 Microsoft Edge 的 Windows 10，通常已經有）。若缺少，程式會顯示錯誤，不會改開瀏覽器。
匯出 PDF 時會先出現「另存新檔」，由你選擇資料夾與檔名。預設開啟「下載」資料夾。製作 PDF 會在背景使用系統內建的 Microsoft Edge，不會另外打開瀏覽器，也不會離開場勘畫面。若沒有 Edge，匯出時會顯示中文錯誤。

若 Windows 提示不明發行者，請選「仍要執行」。
"""


def _python() -> Path:
    if PY.is_file():
        return PY
    return Path(sys.executable)


def _under_dist(path: Path) -> None:
    dist_root = (ROOT / "dist").resolve()
    resolved = path.resolve()
    if resolved != dist_root and dist_root not in resolved.parents:
        raise SystemExit(f"拒絕動到專案資料：{resolved}")


def main() -> int:
    python = _python()
    subprocess.check_call(
        [str(python), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt"), "pyinstaller"],
        cwd=ROOT,
    )
    subprocess.check_call(
        [str(python), "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "無線場勘.spec")],
        cwd=ROOT,
    )
    exe = DIST / "無線場勘.exe"
    if not exe.is_file():
        raise SystemExit(f"沒有產生 {exe}")
    index = DIST / "_internal" / "web" / "index.html"
    if not index.is_file():
        raise SystemExit(f"介面檔沒有打進套件：{index}")
    leaked = list(DIST.rglob("project.json"))
    if leaked:
        raise SystemExit("套件含有場勘專案，已中止：" + ", ".join(str(path) for path in leaked))
    guide = DIST / "使用說明.txt"
    _under_dist(guide)
    guide.write_text(GUIDE, encoding="utf-8-sig")
    _under_dist(ZIP_PATH)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    shutil.make_archive(str(ZIP_PATH.with_suffix("")), "zip", root_dir=ROOT / "dist", base_dir="無線場勘")
    print(f"OUTPUT {DIST}")
    print(f"ZIP {ZIP_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
