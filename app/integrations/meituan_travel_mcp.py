"""Official Meituan Travel Skill CLI adapter.

The vendor Skill specifies ``@meituan-travel/ht-ai`` and its ``ht-ai query``
contract.  This module intentionally owns no unofficial HTTP protocol and does
not persist credentials in a CLI configuration file.

版本策略：包版本**固定**（不使用 ``@latest``），避免同一份代码在不同时间跑到
不同实现；升级需人工验证后改这里的常量或部署时用 ``MEITUAN_SKILL_PACKAGE``
指定一个带明确版本号的包名。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import shutil
from functools import lru_cache
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger("app.integrations.meituan")

# 经验证后手动升级；不要改成 @latest。
PINNED_PACKAGE = "@meituan-travel/ht-ai@0.0.6"

# 官方 Skill 的接口域名（README 声明）：请求必须直连该域名。
# 本机 HTTP(S)_PROXY 常常对这条链路回 400/407（实测：走代理必 400 Bad Request，
# 直连正常），而 npm 拉包仍需要代理，因此只把该域名加入 NO_PROXY，不整体清空代理。
MEITUAN_API_HOST = "mcp-open-cater.meituan.com"


def _subprocess_environment(token: str) -> dict[str, str]:
    """构造 CLI 子进程环境：注入 Token、剔除旧变量、让接口域名绕过代理。"""
    environment = os.environ.copy()
    environment["MEITUAN_HT_TOKEN"] = token
    environment["MEITUAN_RAW_JSON"] = "1"
    # The former adapter used a different vendor CLI and config-file token.
    # Do not let an inherited legacy variable affect the official runtime.
    environment.pop("MEITUAN_TRAVEL_TOKEN", None)
    for name in ("NO_PROXY", "no_proxy"):
        entries = [item.strip() for item in (environment.get(name) or "").split(",") if item.strip()]
        if MEITUAN_API_HOST not in entries:
            entries.append(MEITUAN_API_HOST)
        environment[name] = ",".join(entries)
    return environment


class MeituanMcpUnavailable(RuntimeError):
    """Raised when the official Skill runtime or credentials are unavailable."""


class MeituanMcpError(RuntimeError):
    """Raised when an official Skill query cannot be completed."""


# npm/npx 环境类失败的标志：这类错误意味着 Skill 运行时根本起不来，
# 属于「服务不可用」而非「查询内容有问题」，且原始输出长达数十行、对用户无意义。
_RUNTIME_FAILURE_MARKERS = (
    "npm error", "npm err", "npm warn", "eperm", "eacces", "enotfound",
    "econnrefused", "etimedout", "eai_again", "fetcherror", "registry.npmjs",
    "operation not permitted", "permission denied",
)
RUNTIME_UNAVAILABLE_MESSAGE = (
    "外部行程增强服务当前不可用：本机无法启动官方美团酒旅 Skill"
    "（npm 安装或缓存目录不可写，或无法访问 npm 源）。"
    "可运行 scripts/install_meituan_skill.py 把 Skill 装到项目内（不再依赖 npm 缓存）；"
    "本次也可直接取消「外部行程增强」改用基础规划生成行程。"
)

_JSON_DECODER = json.JSONDecoder()


def _vendor_error_message(detail: str) -> str | None:
    """从 CLI 输出里拆出厂商错误 JSON，只保留 code 与 message。

    Skill 失败时会先打印「🔍 查询中: …」进度行，再输出
    ``{"status": "error", "error": {"code": "...", "message": "..."}}``；
    整段回显会把用户查询词和内部结构一起暴露出来。
    """
    start = detail.find("{")
    while start != -1:
        try:
            payload, _ = _JSON_DECODER.raw_decode(detail[start:])
        except ValueError:
            start = detail.find("{", start + 1)
            continue
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            code = str(error.get("code") or "").strip()
            message = str(error.get("message") or "").strip()
            if code or message:
                label = "：".join(part for part in (code, message[:160]) if part)
                return f"美团酒旅接口返回错误（{label}）。"
        return None
    return None


def summarize_failure(detail: str) -> tuple[str, bool]:
    """把 CLI 原始输出压成一句人话：返回 (提示文本, 是否环境不可用)。

    第三方 CLI 失败时会打印几十行 npm 日志或厂商 JSON，直接回显给用户既不可读
    也泄露本机路径与查询词。这里统一归类，原始内容只写服务端日志。
    """
    raw = detail or ""
    normalized = " ".join(raw.split())
    if any(marker in normalized.lower() for marker in _RUNTIME_FAILURE_MARKERS):
        return RUNTIME_UNAVAILABLE_MESSAGE, True

    vendor = _vendor_error_message(raw)
    if vendor:
        return vendor, False

    # 去掉 CLI 的进度行（🔍 查询中: …）后只保留真正的错误描述
    lines = [
        line.strip() for line in raw.splitlines()
        if line.strip() and not line.lstrip().startswith("🔍") and "查询中:" not in line
    ]
    text = " ".join(" ".join(lines).split())
    if not text:
        return "官方美团酒旅 Skill 请求失败，请稍后重试。", False
    return text[:200], False


def _elapsed_ms(started: datetime) -> int:
    return int((datetime.now(UTC) - started).total_seconds() * 1000)


def resolve_package() -> str:
    """返回要运行的包名；必须是带明确版本号的固定版本。"""
    candidate = (os.environ.get("MEITUAN_SKILL_PACKAGE") or PINNED_PACKAGE).strip()
    if candidate.endswith("@latest") or "@" not in candidate.split("/")[-1]:
        raise MeituanMcpUnavailable(
            "美团酒旅 Skill 必须固定版本（例如 @meituan-travel/ht-ai@0.0.6），"
            "不接受 @latest 或未指定版本。"
        )
    return candidate


def _pinned_version(package: str) -> str:
    return package.rsplit("@", 1)[-1].strip()


PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENDOR_DIR = PROJECT_ROOT / ".vendor"
_VENDOR_PACKAGE = "node_modules/@meituan-travel/ht-ai"


@lru_cache(maxsize=1)
def _npm_cache_dir() -> Path | None:
    """问 npm 自己的缓存目录（用户可能改过 cache 路径），失败就返回 None。"""
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        return None
    try:
        completed = subprocess.run(
            [npm, "config", "get", "cache"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = (completed.stdout or "").strip()
    return Path(value) if completed.returncode == 0 and value else None


def skill_roots() -> list[Path]:
    """按优先级列出可能装有 Skill 的目录；项目内 .vendor 排第一。"""
    roots: list[Path] = []
    override = (os.environ.get("MEITUAN_SKILL_DIR") or "").strip()
    if override:
        roots.append(Path(override))
    roots.append(VENDOR_DIR)
    cache = os.environ.get("npm_config_cache") or ""
    if cache:
        roots.append(Path(cache) / "_npx")
    npm_cache = _npm_cache_dir()
    if npm_cache:
        roots.append(npm_cache / "_npx")
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        roots.append(Path(local_appdata) / "npm-cache" / "_npx")
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "npm" / "node_modules")
    roots.append(Path("C:/Program Files/nodejs/node_modules"))
    roots.append(Path.cwd() / "node_modules")
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def find_cached_entrypoint(version: str) -> Path | None:
    """找**同版本**的已安装 Skill 入口（项目 .vendor 优先，其次 npm 缓存与全局安装）。

    ``npx`` 每次都要核验安装，npm 缓存不可写或访问不了 npm 源时会直接失败；
    只要包装过，这里就能绕开 npm，直接用 node 运行 dist/index.js。
    """
    patterns = (
        f"*/{_VENDOR_PACKAGE}/package.json",
        f"{_VENDOR_PACKAGE}/package.json",
    )
    for root in skill_roots():
        if not root.is_dir():
            continue
        for pattern in patterns:
            for manifest_path in root.glob(pattern):
                entry = _valid_entrypoint(manifest_path, version)
                if entry is not None:
                    return entry
    return None


def _valid_entrypoint(manifest_path: Path, version: str) -> Path | None:
    """校验 package.json 版本与 bin 入口；版本不符一律不用，避免悄悄换实现。"""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if str(manifest.get("version") or "") != version:
        return None
    entry = manifest_path.parent / "dist" / "index.js"
    return entry if entry.is_file() else None


@dataclass(frozen=True)
class MeituanTravelResult:
    """A raw official response plus safe metadata for downstream normalization."""

    content: str
    raw_json: dict[str, Any] | list[Any] | None
    queried_at: datetime
    source: str = "美团酒旅官方 Skill"
    provider_version: str = PINNED_PACKAGE


class MeituanTravelMcp:
    """Invoke the official ``ht-ai query`` Skill in a short-lived process."""

    channel = "meituan-developer"

    def __init__(
        self,
        token: str | None,
        executable: str | None = None,
        *,
        timeout_seconds: int = 120,
        prefer_local: bool = True,
    ) -> None:
        self._token = token
        self._executable = executable or shutil.which("npx.cmd") or shutil.which("npx")
        self._timeout_seconds = timeout_seconds
        # 本机已安装同版本 Skill 时直接 node 跑：不碰 npm，快且不受 npm 缓存/网络影响
        self._prefer_local = prefer_local

    @property
    def package(self) -> str:
        return resolve_package()

    def is_available(self) -> bool:
        if not self._token:
            return False
        if self._executable:
            return True
        try:
            return find_cached_entrypoint(_pinned_version(self.package)) is not None
        except MeituanMcpUnavailable:
            return False

    def query(
        self,
        city: str,
        query: str,
        *,
        origin_query: str | None = None,
        timeout_seconds: int | None = None,
    ) -> MeituanTravelResult:
        if not self._token:
            raise MeituanMcpUnavailable("MEITUAN_HT_TOKEN is not configured.")
        city, query = city.strip(), query.strip()
        if not city:
            raise ValueError("city is required for a Meituan Travel Skill query.")
        if not query:
            raise ValueError("query is required for a Meituan Travel Skill query.")

        environment = _subprocess_environment(self._token)
        package = self.package
        arguments = [
            "query",
            "--query",
            query,
            "--origin-query",
            (origin_query or query).strip() or query,
            "--channel",
            self.channel,
            "--city",
            city,
            "-o",
            "json",
        ]
        started = datetime.now(UTC)
        timeout = timeout_seconds or self._timeout_seconds
        completed = None
        if self._prefer_local:
            completed = self._run_cached(arguments, environment, started, timeout=timeout)
        if completed is None or completed.returncode != 0:
            # 本地没有可用 Skill 或执行失败，再交给 npx（可能触发安装）
            if self._executable:
                npx_result = self._run(
                    [self._executable, "--yes", package, *arguments], environment, started, timeout=timeout
                )
                if npx_result.returncode == 0 or completed is None:
                    completed = npx_result
            elif completed is None:
                raise MeituanMcpUnavailable(
                    "本机没有可用的 Node.js / npx，也没有已安装的美团酒旅 Skill；"
                    "请安装 Node.js 后重试，或先运行 scripts/meituan_doctor.py 自检。"
                )

        if completed.returncode == 3:
            logger.warning("provider=meituan outcome=unavailable reason=token_rejected")
            raise MeituanMcpUnavailable("美团酒旅 Token 无效或未配置。")
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "官方美团酒旅 Skill 请求失败。").strip()
            message, unavailable = summarize_failure(detail)
            logger.warning(
                "provider=meituan outcome=%s exit_code=%s duration_ms=%d detail=%s",
                "unavailable" if unavailable else "failed",
                completed.returncode, _elapsed_ms(started), " ".join(detail.split())[:2000],
            )
            if unavailable:
                raise MeituanMcpUnavailable(message)
            raise MeituanMcpError(message)

        raw_output = (completed.stdout or "").strip()
        try:
            raw_json = json.loads(raw_output)
        except json.JSONDecodeError as exc:
            logger.warning("provider=meituan outcome=invalid_json duration_ms=%d", _elapsed_ms(started))
            raise MeituanMcpError("官方美团酒旅 Skill 未返回有效 JSON。") from exc
        if not isinstance(raw_json, (dict, list)):
            raise MeituanMcpError("官方美团酒旅 Skill 返回的 JSON 结构无效。")
        if isinstance(raw_json, dict) and raw_json.get("status") == "error":
            # 退出码为 0 但业务状态为 error：厂商以 JSON 返回失败，不能当成行程内容
            error = raw_json.get("error") if isinstance(raw_json.get("error"), dict) else {}
            code = str(error.get("code") or "").strip()
            message = str(error.get("message") or "").strip()[:160]
            label = "：".join(part for part in (code, message) if part)
            logger.warning("provider=meituan outcome=failed reason=vendor_error code=%s", code or "-")
            raise MeituanMcpError(f"美团酒旅接口返回错误（{label or '未知错误'}）。")
        logger.info(
            "provider=meituan outcome=ok version=%s duration_ms=%d payload_chars=%d",
            self.package, _elapsed_ms(started), len(raw_output),
        )
        return MeituanTravelResult(
            content=self._display_text(raw_json),
            raw_json=raw_json,
            queried_at=datetime.now(UTC),
        )

    def _run(
        self,
        command: list[str],
        environment: dict[str, str],
        started: datetime,
        *,
        timeout: int | None = None,
    ):
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self._timeout_seconds,
                check=False,
                env=environment,
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning("provider=meituan outcome=timeout duration_ms=%d", _elapsed_ms(started))
            raise MeituanMcpError("美团酒旅规划请求超时，请稍后重试。") from exc
        except OSError as exc:
            logger.warning("provider=meituan outcome=unavailable reason=spawn_failed")
            raise MeituanMcpUnavailable("The official Meituan Travel Skill runtime could not be started.") from exc

    def _run_cached(
        self,
        arguments: list[str],
        environment: dict[str, str],
        started: datetime,
        *,
        timeout: int | None = None,
    ):
        """绕过 npx，直接用 node 运行本机已安装的同版本 Skill；找不到则返回 None。"""
        node = shutil.which("node")
        if not node and self._executable:
            sibling = Path(self._executable).with_name("node.exe")
            node = str(sibling) if sibling.is_file() else None
        if not node:
            return None
        try:
            entry = find_cached_entrypoint(_pinned_version(self.package))
        except MeituanMcpUnavailable:
            return None
        if entry is None:
            return None
        logger.info("provider=meituan fallback=cached-skill entry=%s", entry)
        try:
            return subprocess.run(
                [node, str(entry), *arguments],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self._timeout_seconds,
                check=False,
                env=environment,
            )
        except subprocess.TimeoutExpired as exc:
            # 超时说明上游慢，不是 npm 坏了；此时再跑一遍 npx 只会把等待翻倍
            logger.warning("provider=meituan outcome=timeout reason=local_skill_timeout")
            raise MeituanMcpError("美团酒旅规划请求超时，请稍后重试。") from exc
        except OSError as exc:
            logger.warning("provider=meituan outcome=unavailable reason=cached_fallback_failed detail=%s", exc)
            return None

    @staticmethod
    def _display_text(raw_json: dict[str, Any] | list[Any]) -> str:
        """Preserve an official text field when present without guessing a schema."""
        if isinstance(raw_json, dict):
            for key in ("data", "content", "answer", "message", "markdown", "text", "result"):
                value = raw_json.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return json.dumps(raw_json, ensure_ascii=False, indent=2)
