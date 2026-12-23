"""由網頁按鈕啟動 import_taiwan.py，並追蹤進度。"""
import json, os, shutil, sqlite3, subprocess, sys, threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
WINDOWS = os.name == "nt"
PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
OSMIUM = "osmium==4.4.0"
STEPS = ["準備工具", "下載地圖資料", "下載政府名錄", "擷取設施", "以門牌定位政府名錄", "計算涵蓋範圍"]


class Updater:
    def __init__(self, db):
        self.db, self.lock = db, threading.Lock()
        self.process = None
        self.state, self.step, self.percent, self.error, self.cancelled = "idle", None, None, None, False

    def status(self):
        date = version = None
        if self.db.exists():
            version = str(self.db.stat().st_mtime_ns)      # 每次匯入都會換成新檔，網頁用它判斷要不要重算
            db = sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)
            try:
                date = db.execute("SELECT value FROM meta WHERE key='timestamp'").fetchone()[0][:10]
            finally:
                db.close()
        return {"state": self.state, "step": self.step, "percent": self.percent, "error": self.error, "date": date, "version": version,
                "number": STEPS.index(self.step) + 1 if self.step in STEPS else None, "steps": len(STEPS)}

    def start(self):
        with self.lock:
            if self.state == "running":
                return
            self.state, self.step, self.percent, self.error, self.cancelled = "running", STEPS[0], None, None, False
        threading.Thread(target=self.work, daemon=True).start()

    def cancel(self):
        with self.lock:
            if self.state == "running":
                self.cancelled = True
                if self.process:
                    self.stop(self.process)

    @staticmethod
    def stop(process):
        if WINDOWS:      # 虛擬環境的 python.exe 會再開一個子程式，要整組結束
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            process.terminate()

    def run(self, *command):
        """執行一個指令，讀取進度；失敗時丟出最後一行輸出。"""
        with self.lock:
            if self.cancelled:
                raise RuntimeError("已取消")
            self.process = subprocess.Popen([str(c) for c in command], cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding="utf-8", errors="replace", env={**os.environ, "LIVABILITY_PROGRESS": "1", "PYTHONUTF8": "1"})
        last = ""
        for line in self.process.stdout:
            if line.startswith("@"):
                p = json.loads(line[1:])
                self.step, self.percent = p["step"], p["percent"]
            elif line.strip():
                last = line.strip()
                print("[更新]", last, flush=True)
        self.process.stdout.close()
        if self.process.wait():
            raise RuntimeError(last or "匯入程式異常結束")

    def prepare(self):
        """第一次使用時建立虛擬環境並安裝 osmium。"""
        if PYTHON.exists() and subprocess.run([PYTHON, "-I", "-c", "import osmium"], capture_output=True).returncode == 0:
            return
        uv = shutil.which("uv")
        if uv:
            self.run(uv, "venv", "--allow-existing", "--python", sys.executable, VENV)
            self.run(uv, "pip", "install", "--python", PYTHON, OSMIUM)
        else:
            self.run(sys.executable, "-m", "venv", VENV)
            self.run(PYTHON, "-m", "pip", "install", OSMIUM)

    def work(self):
        try:
            self.prepare()
            self.run(PYTHON, "-I", "-u", "-X", "utf8", HERE / "import_taiwan.py")
            state, error = "done", None
        except Exception as e:      # 任何失敗都要讓畫面知道，不能停在「進行中」
            state, error = ("cancelled", None) if self.cancelled else ("failed", str(e)[:300])
        with self.lock:
            self.process = None
            self.state, self.step, self.percent, self.error = state, None, None, error
