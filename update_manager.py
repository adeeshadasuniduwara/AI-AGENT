"""Lightweight GitHub updater for the desktop application."""
from __future__ import annotations
import json, os, subprocess, sys, urllib.error, urllib.request
from pathlib import Path
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QToolBar

REPOSITORY = "adeeshadasuniduwara/AI-AGENT"
BRANCH = "main"
CHECK_INTERVAL_MS = 15 * 60 * 1000
APP_ROOT = Path(__file__).resolve().parent
STATE_DIR = Path.home() / ".ai-agent"
STATE_FILE = STATE_DIR / "update_state.json"

class _Signals(QObject):
    finished = pyqtSignal(object)

class _InstallWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _Signals()
    def run(self):
        try:
            install_update()
            self.signals.finished.emit({'ok': True})
        except Exception as exc:
            self.signals.finished.emit({'error': str(exc)})

class _CheckWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _Signals()
    def run(self):
        try: self.signals.finished.emit(check_for_update())
        except Exception as exc: self.signals.finished.emit({"error": str(exc)})

def _read_state():
    try:
        value = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError): return {}

def _write_state(value):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        temp = STATE_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps(value), encoding="utf-8")
        os.replace(temp, STATE_FILE)
    except OSError: pass

def _local_commit():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=APP_ROOT,
            capture_output=True, text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError): return None

def check_for_update():
    state = _read_state()
    headers = {"User-Agent": "AI-Agent-Updater/1.0", "Accept": "application/vnd.github+json"}
    if state.get("etag"): headers["If-None-Match"] = state["etag"]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPOSITORY}/commits/{BRANCH}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            payload = json.loads(response.read(256_000).decode("utf-8"))
            latest = payload["sha"]
            state.update(etag=response.headers.get("ETag", ""), latest_sha=latest)
            _write_state(state)
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and state.get("latest_sha"): latest = state["latest_sha"]
        else: raise RuntimeError(f"GitHub returned HTTP {exc.code}") from exc
    local = _local_commit()
    if not local:
        return {"available": False, "latest": latest, "local": None,
                "error": "This installation is not a Git checkout; safe in-place update is unavailable."}
    return {"available": local != latest, "latest": latest, "local": local}

def install_update():
    if not (APP_ROOT / ".git").exists(): raise RuntimeError("This installation is not a Git checkout.")
    status = subprocess.run(["git", "status", "--porcelain"], cwd=APP_ROOT,
        capture_output=True, text=True, timeout=8, check=True).stdout
    if status.strip(): raise RuntimeError("Local files have changes. Commit or back them up before updating.")
    remote = subprocess.run(["git", "remote", "get-url", "origin"], cwd=APP_ROOT,
        capture_output=True, text=True, timeout=8, check=True).stdout.strip().lower()
    if "adeeshadasuniduwara/ai-agent" not in remote:
        raise RuntimeError("The origin remote is not this AI-AGENT repository; refusing to update the wrong project.")
    subprocess.run(["git", "fetch", "--quiet", "origin", BRANCH], cwd=APP_ROOT, timeout=60, check=True)
    subprocess.run(["git", "merge", "--ff-only", f"origin/{BRANCH}"], cwd=APP_ROOT, timeout=60, check=True)

class UpdateManager(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window, self.pool, self._worker = window, QThreadPool.globalInstance(), None
        self._install_worker = None
        toolbar = QToolBar("Application")
        toolbar.setObjectName("applicationUpdateToolbar")
        toolbar.setMovable(False)
        toolbar.addAction("Check for Updates", self.check_now)
        window.addToolBar(toolbar)
        self.timer = QTimer(window)
        self.timer.setInterval(CHECK_INTERVAL_MS)
        self.timer.timeout.connect(self._check)
        self.timer.start()
        QTimer.singleShot(8_000, self._check)
    def check_now(self): self._check(manual=True)
    def _check(self, manual=False):
        if self._worker is not None:
            if manual: QMessageBox.information(self.window, "Updates", "An update check is already running.")
            return
        worker = _CheckWorker()
        self._worker = worker
        self._last_manual = manual
        worker.signals.finished.connect(self._complete)
        self.pool.start(worker)
    def _complete(self, result):
        self._worker = None
        manual = getattr(self, '_last_manual', False)
        if result.get("error"):
            if manual: QMessageBox.warning(self.window, "Update check failed", result["error"])
            return
        if result.get("available"):
            answer = QMessageBox.question(self.window, "Update available",
                "A new version is available. Install it now?\n\n"
                f"Current: {str(result.get('local'))[:12]}\nLatest: {str(result.get('latest'))[:12]}\n\n"
                "Local changes are checked before installation.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes: self._install()
        elif manual: QMessageBox.information(self.window, "Updates", "You're up to date.")
    def _install(self):
        if self._install_worker is not None:
            return
        worker = _InstallWorker()
        self._install_worker = worker
        worker.signals.finished.connect(self._install_complete)
        self.pool.start(worker)

    def _install_complete(self, result):
        self._install_worker = None
        if result.get('error'):
            QMessageBox.critical(self.window, 'Update failed', result['error'])
            return
        QMessageBox.information(self.window, 'Update installed', 'Update installed. The application will restart.')
        subprocess.Popen([sys.executable, *sys.argv], cwd=APP_ROOT)
        self.window.close()
