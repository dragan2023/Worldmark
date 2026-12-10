"""Web 端（前后端一体 FastAPI + SSR）一键启动器。

功能：
1. 自动执行 alembic upgrade head，确保本地数据库结构最新；
2. 监听 0.0.0.0:8000（本机浏览器与局域网移动端均可访问）；
3. 后台轮询 /health/live 确认服务真正就绪后，自动打开系统默认浏览器。
"""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser


def detect_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("223.5.5.5", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith(("127.", "169.254.")):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return "127.0.0.1"


def open_browser_when_ready(port: int, timeout_seconds: float = 30.0) -> None:
    health_url = f"http://127.0.0.1:{port}/health/live"
    open_url = f"http://127.0.0.1:{port}/"
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    webbrowser.open(open_url)
                    return
        except Exception:
            time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Worldmark Web & API server and open browser")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    print("[1/2] Applying database migrations (alembic upgrade head)...")
    mig = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=False)
    if mig.returncode != 0:
        print(f"[ERROR] Database migration failed with code {mig.returncode}.")
        sys.exit(mig.returncode)

    lan_ip = detect_lan_ip()
    print("[2/2] Starting Worldmark Web & API server...")
    print(f"      Local Web URL : http://127.0.0.1:{args.port}/")
    print(f"      LAN API URL   : http://{lan_ip}:{args.port}  (for mobile Expo Go)")
    print("      Press Ctrl+C to stop.")

    if args.check_only:
        return

    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(args.port,), daemon=True).start()

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(args.port),
        "--reload",
    ]
    proc = subprocess.run(cmd, check=False)
    sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
