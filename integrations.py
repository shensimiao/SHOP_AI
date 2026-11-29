# -*- coding: utf-8 -*-
"""把 DSH 里的拼多多 / 微信插件能力桥接给桌面看板。

复用 default-workspace 下 pdd_workbench 的 cookie、微信通道和抓单脚本，
不复制实现；DSH 仍在时与插件共用同一份登录态和数据。
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime

DSH_WS = r"C:\Users\z1137\Documents\deepseek-harness\default-workspace"
PDD_DB = os.path.join(DSH_WS, "pdd_workbench", "data", "workbench.db")
QR_SCRIPT = os.path.join(DSH_WS, "pdd-login-plugin", "qr_login.py")
COOKIE_FILE = os.path.join(DSH_WS, "pdd_workbench", "data", "cookies", "pinduoduo.json")
PYTHON = os.environ.get("SHOPPULSE_PYTHON") or shutil.which("python") or sys.executable
if DSH_WS not in sys.path:
    sys.path.insert(0, DSH_WS)
PRODUCT_LIBRARY = os.path.join(os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__)),
                               "data", "product_library.json")

_jobs = {}
_jobs_lock = threading.Lock()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _job_new(name):
    job_id = uuid.uuid4().hex[:10]
    job = {"id": job_id, "name": name, "status": "running", "started": _now(),
           "finished": "", "output": [], "exit": None}
    with _jobs_lock:
        _jobs[job_id] = job
        # 保留最近 20 个
        for key in list(_jobs)[:-20]:
            _jobs.pop(key, None)
    return job


def _job_append(job, line):
    with _jobs_lock:
        job["output"].append(line.rstrip())
        job["output"] = job["output"][-200:]


def _run_job(name, cmd, cwd=DSH_WS):
    job = _job_new(name)
    env = dict(os.environ)
    env["PYTHONPATH"] = DSH_WS
    env["PYTHONIOENCODING"] = "utf-8"
    env["PDD_LOG_STREAM"] = "stderr"

    def runner():
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", bufsize=1,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in proc.stdout:
                _job_append(job, line)
            code = proc.wait()
            with _jobs_lock:
                job["status"] = "done" if code == 0 else "error"
                job["exit"] = code
                job["finished"] = _now()
        except Exception as e:  # noqa: BLE001
            _job_append(job, "ERROR " + str(e))
            with _jobs_lock:
                job["status"] = "error"
                job["finished"] = _now()
                job["exit"] = -1

    threading.Thread(target=runner, daemon=True).start()
    return job


def job(job_id):
    with _jobs_lock:
        j = _jobs.get(job_id)
        return dict(j) if j else None


def _wechat_status():
    try:
        from pdd_workbench.wechat import monitor
        hwnd = monitor.find_window()
        if not hwnd:
            return {"ok": False, "window": False, "error": "微信窗口没找到"}
        header = monitor.header_name(monitor.grab(hwnd)).replace(" ", "")
        return {"ok": True, "window": True, "contact": header}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "window": False, "error": str(e)[:160]}


def _pdd_login_status():
    try:
        from pdd_workbench.core import cookies
        ok = cookies.has_login("pinduoduo")
    except Exception:
        ok = False
    mtime = ""
    if os.path.exists(COOKIE_FILE):
        mtime = datetime.fromtimestamp(os.path.getmtime(COOKIE_FILE)).strftime("%Y-%m-%d %H:%M")
    return {"ok": bool(ok), "cookie_file": os.path.exists(COOKIE_FILE), "saved_at": mtime}


def _pdd_orders_status():
    if not os.path.exists(PDD_DB):
        return {"count": 0, "last_sync": ""}
    try:
        conn = sqlite3.connect(PDD_DB)
        count = conn.execute("select count(*) from pdd_orders").fetchone()[0]
        last = conn.execute("select max(synced_at) from pdd_orders").fetchone()[0] or 0
        conn.close()
        last_text = datetime.fromtimestamp(float(last)).strftime("%Y-%m-%d %H:%M") if last else ""
        return {"count": count, "last_sync": last_text}
    except Exception as e:  # noqa: BLE001
        return {"count": 0, "last_sync": "", "error": str(e)[:120]}


def _products_count():
    try:
        with open(PRODUCT_LIBRARY, "r", encoding="utf-8") as f:
            data = json.load(f)
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def status():
    with _jobs_lock:
        jobs = [dict(j) for j in _jobs.values()][-8:]
    return {
        "wechat": _wechat_status(),
        "pdd_login": _pdd_login_status(),
        "pdd_orders": _pdd_orders_status(),
        "products": _products_count(),
        "jobs": jobs,
        "dsh_workspace": DSH_WS,
    }


def send_wechat(text):
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "内容不能为空"}
    try:
        from pdd_workbench.wechat.channel import send
        return send(text)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def start_qr_login(timeout=180):
    if not os.path.exists(QR_SCRIPT):
        return {"ok": False, "error": "登录脚本不存在：" + QR_SCRIPT}
    job = _run_job("拼多多扫码登录", [PYTHON, QR_SCRIPT, "--timeout", str(int(timeout))])
    return {"ok": True, "job": job}


def start_order_sync():
    job = _run_job("PDD 订单同步", [PYTHON, "-m", "pdd_workbench.cli", "sync", "pdd-orders"])
    return {"ok": True, "job": job}
