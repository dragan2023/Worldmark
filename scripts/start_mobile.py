"""Expo Go 一键启动器：自动探测局域网 IP、生成高清白底黑码 PNG 二维码并弹出看图窗口。

解决 Windows 终端字符画二维码因字体行高/DPI/反色变形导致手机 Expo Go 无法扫描的痛点。

用法：
  uv run --with qrcode --with pillow python scripts/start_mobile.py
  uv run --with qrcode --with pillow python scripts/start_mobile.py --qr-only   # 仅生成并弹出二维码图片
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


def detect_lan_ip() -> str:
    """探测本机真实局域网 IPv4（通过 UDP 路由探测，避开 127.x / 虚拟网卡）。"""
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


def generate_qr_png(expo_url: str, output_path: Path) -> Path:
    """生成高对比度白底黑码 PNG（含静区白边，手机屏幕直扫即中）。"""
    try:
        import qrcode
    except ImportError as exc:
        raise RuntimeError(
            "缺少 qrcode 依赖，请使用：uv run --with qrcode --with pillow python scripts/start_mobile.py"
        ) from exc

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=12,
        border=4,
    )
    qr.add_data(expo_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(output_path))
    return output_path


def popup_image(image_path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(image_path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(image_path)])
    else:
        subprocess.Popen(["xdg-open", str(image_path)])


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 Expo Go 并弹出高清 PNG 二维码")
    parser.add_argument("--port", type=int, default=8081, help="Expo Metro 端口（默认 8081）")
    parser.add_argument("--ip", type=str, default="", help="手动指定局域网 IP（留空自动探测）")
    parser.add_argument("--qr-only", action="store_true", help="仅生成 PNG 二维码，不启动 Metro")
    parser.add_argument("--no-popup", action="store_true", help="生成 PNG 但不弹出图片窗口")
    args = parser.parse_args()

    lan_ip = args.ip.strip() or detect_lan_ip()
    expo_url = f"exp://{lan_ip}:{args.port}"
    # 严格落盘纯 ASCII 临时路径，规避 Windows 中文路径与代码页问题
    qr_path = Path(tempfile.gettempdir()) / "worldmark_expo_qr.png"
    generate_qr_png(expo_url, qr_path)

    print(f"[Worldmark Mobile] Expo URL : {expo_url}")
    print(f"[Worldmark Mobile] API Hint : http://{lan_ip}:8000")
    print(f"[Worldmark Mobile] QR PNG   : {qr_path}")

    if not args.no_popup:
        try:
            popup_image(qr_path)
        except Exception as exc:
            print(f"[Worldmark Mobile] 自动弹出图片失败，请手动打开 {qr_path}：{exc}")

    if args.qr_only:
        return

    mobile_dir = Path(__file__).resolve().parents[1] / "mobile"
    env = os.environ.copy()
    env["REACT_NATIVE_PACKAGER_HOSTNAME"] = lan_ip
    cmd = ["npx.cmd" if sys.platform == "win32" else "npx", "expo", "start", "--lan", "--port", str(args.port)]
    subprocess.run(cmd, cwd=str(mobile_dir), env=env, check=False)


if __name__ == "__main__":
    main()
