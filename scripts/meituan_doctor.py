"""美团酒旅 Skill 自检：逐层定位「外部行程增强不可用」的真实原因。

按顺序检查：Node/npx → npm 缓存可写性 → 已安装 Skill → Token → 代理设置 →
上游接口 → CLI 实跑。每一步都给出结论，便于一眼看出卡在哪。

用法：
    .venv\\Scripts\\python.exe scripts\\meituan_doctor.py [--skip-cli]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import httpx  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.integrations.meituan_travel_mcp import (  # noqa: E402
    MEITUAN_API_HOST,
    PINNED_PACKAGE,
    MeituanMcpError,
    MeituanMcpUnavailable,
    MeituanTravelMcp,
    _pinned_version,
    _subprocess_environment,
    find_cached_entrypoint,
    resolve_package,
    skill_roots,
)

OK = "[正常]"
WARN = "[注意]"
BAD = "[异常]"


def _line(flag: str, title: str, detail: str = "") -> None:
    print(f"{flag} {title}" + (f"：{detail}" if detail else ""))


def check_node() -> bool:
    node = shutil.which("node")
    npx = shutil.which("npx.cmd") or shutil.which("npx")
    _line(OK if node else BAD, "Node.js", node or "未找到，请安装 Node.js 并确认 node -v 可用")
    _line(OK if npx else WARN, "npx", npx or "未找到（有本地 Skill 时不需要）")
    for name, path in (("node", node), ("npx", npx)):
        if not path:
            continue
        try:
            version = subprocess.run(
                [path, "-v"], capture_output=True, text=True, timeout=10, check=False
            ).stdout.strip()
            print(f"        {name} 版本：{version}")
        except (OSError, subprocess.TimeoutExpired):
            print(f"        {name} 版本：读取失败")
    return bool(node or npx)


def check_npm_cache() -> None:
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        _line(WARN, "npm", "未找到（不影响本地 Skill 运行）")
        return
    try:
        cache = subprocess.run(
            [npm, "config", "get", "cache"], capture_output=True, text=True, timeout=10, check=False
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        _line(WARN, "npm 缓存目录", "读取失败")
        return
    if not cache:
        _line(WARN, "npm 缓存目录", "未配置")
        return
    target = Path(cache)
    probe = target / f"doctor-probe-{os.getpid()}.tmp"
    try:
        target.mkdir(parents=True, exist_ok=True)
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        probe.unlink(missing_ok=True)
        _line(OK, "npm 缓存可写", cache)
    except OSError as exc:
        _line(BAD, "npm 缓存不可写", f"{cache}（{exc.__class__.__name__}：{exc}）")
        print("        这就是 npx 安装失败（EPERM）的典型原因；")
        print("        请运行 scripts/install_meituan_skill.py 用项目内缓存安装。")


def check_installed_skill() -> bool:
    version = _pinned_version(resolve_package())
    print("       查找目录：")
    for root in skill_roots():
        print("         -", root)
    entry = find_cached_entrypoint(version)
    if entry:
        _line(OK, f"已安装 Skill（{version}）", str(entry))
        return True
    _line(WARN, f"未找到已安装的 Skill（{version}）", "将退回 npx 现场安装")
    print("        可运行 scripts/install_meituan_skill.py 安装到项目 .vendor 目录。")
    return False


def check_token():
    settings = get_settings()
    token = settings.meituan_ht_token or settings.meituan_travel_token
    if not token:
        _line(BAD, "MEITUAN_HT_TOKEN", "未配置（在 .env 里填写）")
        return None
    raw = token.get_secret_value()
    masked = f"{raw[:4]}…{raw[-4:]}（长度 {len(raw)}）" if len(raw) > 8 else "已配置"
    _line(OK, "MEITUAN_HT_TOKEN", masked)
    return raw


def check_proxy() -> None:
    env = _subprocess_environment("probe")
    proxies = {key: env.get(key) for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy") if env.get(key)}
    _line(OK if not proxies else WARN, "系统代理", "；".join(f"{k}={v}" for k, v in proxies.items()) or "未设置")
    no_proxy = env.get("NO_PROXY", "")
    _line(OK if MEITUAN_API_HOST in no_proxy else BAD, "NO_PROXY 已包含接口域名", no_proxy)
    print("        说明：走代理时该接口会返回 400 Bad Request，应用已自动把接口域名排除在代理之外。")


def check_api(token: str | None) -> None:
    if not token:
        _line(BAD, "上游接口", "缺少 Token，跳过")
        return
    url = f"https://{MEITUAN_API_HOST}/v1/api/voyage/openapi/query"
    payload = {"city": "北京", "query": "北京 酒店推荐", "originQuery": "北京 酒店推荐", "channel": "meituan-developer"}
    try:
        with httpx.Client(timeout=20.0, trust_env=False) as client:
            response = client.post(url, headers={"Authorization": token, "Content-Type": "application/json"}, json=payload)
    except httpx.HTTPError as exc:
        _line(BAD, "上游接口", f"网络不可达：{exc.__class__.__name__}")
        return
    if response.status_code == 200:
        _line(OK, "上游接口", f"HTTP 200，返回 {len(response.text)} 字符")
        return
    _line(BAD, "上游接口", f"HTTP {response.status_code}：{response.text[:160]}")


def check_cli(token: str | None, skip: bool) -> None:
    if skip:
        _line(WARN, "CLI 实跑", "已按参数跳过")
        return
    if not token:
        _line(BAD, "CLI 实跑", "缺少 Token，跳过")
        return
    adapter = MeituanTravelMcp(token)
    print("        正在通过 Skill 实跑一次查询（最长 120 秒）…")
    try:
        result = adapter.query("北京", "北京 酒店推荐")
    except MeituanMcpUnavailable as exc:
        _line(BAD, "CLI 实跑", f"不可用：{exc}")
        return
    except MeituanMcpError as exc:
        _line(BAD, "CLI 实跑", f"失败：{exc}")
        return
    _line(OK, "CLI 实跑", f"成功，返回 {len(result.content)} 字符")
    print("        预览：", " ".join(result.content.split())[:100])


def main() -> int:
    parser = argparse.ArgumentParser(description="美团酒旅 Skill 自检")
    parser.add_argument("--skip-cli", action="store_true", help="只做静态检查，不实际调用接口")
    args = parser.parse_args()

    print("美团酒旅 Skill 自检\n" + "=" * 46)
    print(f"固定包版本：{PINNED_PACKAGE}")
    check_node()
    check_npm_cache()
    check_installed_skill()
    token = check_token()
    check_proxy()
    check_api(token)
    check_cli(token, args.skip_cli)
    print("=" * 46)
    print("常见处置：")
    print("  1. npm 缓存不可写 / 无网络 → 运行 scripts/install_meituan_skill.py（装到项目 .vendor）")
    print("  2. 上游 400 但代理存在 → 已自动 NO_PROXY；若仍失败，检查是否有安全软件劫持本地端口")
    print("  3. 上游 401/402 → 去 developer.meituan.com 更新 Token 或充值")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
