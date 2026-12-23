import os, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
import updater

sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # 與 server.py、import_taiwan.py 啟動時相同


def finish(u):
    for _ in range(100):
        if u.state != "running":
            return u.status()
        time.sleep(.05)
    raise AssertionError("沒有結束")


class Update(unittest.TestCase):
    def setUp(self):
        self.u = updater.Updater(Path("/nonexistent/db"))

    def go(self, script):
        with mock.patch.object(self.u, "prepare", lambda: self.u.run(sys.executable, "-c", script)):
            real = self.u.run
            with mock.patch.object(self.u, "run", lambda *c: real(*c) if c[0] == sys.executable else None):
                self.u.start()
                yield
                self.result = finish(self.u)

    def test_failure_reports_reason(self):
        for _ in self.go("import sys; sys.exit('MD5 不符')"): pass
        self.assertEqual((self.result["state"], self.result["error"]), ("failed", "MD5 不符"))

    def test_progress_then_cancel(self):
        for _ in self.go("""import time; print('@{"step": "下載地圖資料", "percent": 35}', flush=True); time.sleep(30)"""):
            for _ in range(100):
                if self.u.status()["percent"] == 35:
                    break
                time.sleep(.05)
            self.assertEqual(self.u.status()["number"], 2)
            self.u.cancel()
        self.assertEqual(self.result["state"], "cancelled")

    def test_version_changes_with_new_database(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "taiwan.sqlite"
            u = updater.Updater(db)
            self.assertIsNone(u.status()["version"])
            for n in range(2):
                new = Path(folder) / "new.sqlite"
                with sqlite3.connect(new) as c:
                    c.execute("CREATE TABLE meta (key, value)")
                    c.execute("INSERT INTO meta VALUES ('timestamp', '2026-12-21T00:00:00Z')")
                c.close()
                before = u.status()["version"]
                os.utime(new, ns=(n, n * 10**9))
                os.replace(new, db)       # 和匯入程式一樣，整個檔案換新
                self.assertNotEqual(u.status()["version"], before)
                self.assertEqual(u.status()["date"], "2026-12-21")

    def test_success(self):
        for _ in self.go("print('ok')"): pass
        self.assertEqual(self.result["state"], "done")

    def test_cancel_stops_real_venv_process(self):
        """Windows 虛擬環境的 python.exe 會再開子程式，取消後子程式也必須停止。"""
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", folder], check=True)
            python = Path(folder) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            beat = Path(folder) / "beat"
            script = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x'); time.sleep(.05)"
            with mock.patch.object(self.u, "prepare", lambda: self.u.run(python, "-c", script)):
                self.u.start()
                for _ in range(200):
                    if beat.exists():
                        break
                    time.sleep(.05)
                self.assertTrue(beat.exists())
                self.u.cancel()
                self.assertEqual(finish(self.u)["state"], "cancelled")
            time.sleep(.3)
            size = beat.stat().st_size
            time.sleep(.5)
            self.assertEqual(beat.stat().st_size, size)
