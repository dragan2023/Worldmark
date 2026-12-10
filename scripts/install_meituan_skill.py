"""把美团酒旅 Skill 安装到项目内的 .vendor 目录（不依赖全局 npm 缓存）。

为什么需要它：npx 每次都要校验安装，一旦全局 npm 缓存不可写（EPERM）或访问不了
npm 源，整条外部增强就失败。这里用**项目内独立缓存**装一份，之后应用会优先用
`.vendor/node_modules/@meituan-travel/ht-ai` 直接运行，完全不碰 npm。

用法：
    .venv\\Scripts\\python.exe scripts\\install_meituan_skill.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.integrations.meituan_travel_mcp import (  # noqa: E402
    PINNED_PACKAGE,
    VENDOR_DIR,
    find_cached_entrypoint,
    _pinned_version,
)


def main() -> int:
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        print("[失败] 找不到 npm。请先安装 Node.js（https://nodejs.org/），确认 `npm -v` 可用后重试。")
        print("       也可以把已有的 Skill 目录用环境变量 MEITUAN_SKILL_DIR 指给应用。")
        return 1

    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    isolated_cache = VENDOR_DIR / ".npm-cache"
    environment = os.environ.copy()
    environment["npm_config_cache"] = str(isolated_cache)

    command = [
        npm,
        "install",
        "--no-save",
        "--no-audit",
        "--no-fund",
        "--prefix",
        str(VENDOR_DIR),
        "--cache",
        str(isolated_cache),
        PINNED_PACKAGE,
    ]
    print("[1/2] 安装", PINNED_PACKAGE, "→", VENDOR_DIR)
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
        env=environment,
    )
    if completed.returncode != 0:
        print("[失败] npm 安装没有成功，原始输出如下：")
        print((completed.stderr or completed.stdout or "")[-2000:])
        return completed.returncode

    entry = find_cached_entrypoint(_pinned_version(PINNED_PACKAGE))
    print("[2/2] 校验安装结果")
    if entry is None:
        print("[失败] 安装命令返回成功，但没找到可运行的 dist/index.js；请检查", VENDOR_DIR)
        return 1
    print("[成功] Skill 入口：", entry)
    print("       之后应用会优先运行这个副本，不再依赖 npx / 全局 npm 缓存。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
