"""API 配置服务：盘点内置外部服务客户端，支持在本地 .env 中快捷写入密钥。

面向开源自托管场景：

- 快照（只读）：列出每个内置客户端的用途、所需环境变量、配置状态与官方申请入口。
  密钥只做掩码展示，绝不回传完整值。
- 写入：仅允许在本地/开发环境（APP_ENV=production 时由 API 层拒绝）把用户填写的
  密钥更新进项目根目录 .env（保留既有行序与注释），并刷新运行时配置缓存。

设计约束：本模块不持有任何真实密钥副本，掩码与状态判断都以 Settings 的
SecretStr 现场计算；.env 写入是唯一落盘点。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from app.core.config import Settings, get_settings

# .env 不存在时创建用的文件头
_ENV_FILE_HEADER = (
    "# 由 Worldmark API 配置页维护的本地密钥文件。\n"
    "# 请勿把真实密钥提交到仓库；泄露后请到对应平台吊销并重新申请。\n"
)

# 写入值只允许单行普通文本，禁止换行与注释符
_FORBIDDEN_VALUE_PATTERN = re.compile(r"[\r\n#]")


@dataclass(frozen=True)
class ConfigField:
    """API 配置页对外暴露的一个环境变量。"""

    env: str
    label: str
    secret: bool = True
    placeholder: str = ""
    hint: str = ""


@dataclass(frozen=True)
class ApiClientSpec:
    """一个内置外部服务客户端的元数据描述。"""

    id: str
    name: str
    vendor: str
    purpose: str
    features: tuple[str, ...]
    fields: tuple[ConfigField, ...]
    apply_url: str | None = None
    docs_url: str | None = None
    requirement: str = "recommended"  # required | recommended | optional
    note: str | None = None


CLIENT_SPECS: tuple[ApiClientSpec, ...] = (
    ApiClientSpec(
        id="llm",
        name="LLM 大模型客户端",
        vendor="OpenAI 兼容协议（默认 DeepSeek）",
        purpose=(
            "AI 行程生成与「一键入库」地标智能分析（OpenAI 兼容 /chat/completions）；"
            "同一密钥还用于 /v1/tools/search 网页检索与 /v1/tools/fetch 抓取。"
        ),
        features=("AI 行程生成", "一键入库智能分析", "网页检索与抓取"),
        fields=(
            ConfigField(
                env="DEEPSEEK_API_KEY",
                label="LLM API Key",
                secret=True,
                placeholder="sk-...",
                hint="不限于 DeepSeek：任何 OpenAI 兼容服务商的 Key 均可填入此处。",
            ),
            ConfigField(
                env="DEEPSEEK_BASE_URL",
                label="接口地址",
                secret=False,
                placeholder="https://api.deepseek.com",
                hint="更换服务商时同步修改，例如 https://api.siliconflow.cn。",
            ),
            ConfigField(
                env="DEEPSEEK_MODEL",
                label="默认模型名",
                secret=False,
                placeholder="deepseek-flash",
                hint="以服务商文档提供的模型名为准，用于常规解析与轻量抽取。",
            ),
            ConfigField(
                env="DEEPSEEK_PLANNER_MODEL",
                label="行程规划模型（可选）",
                secret=False,
                placeholder="deepseek-v4-pro",
                hint="复杂多日行程规划使用的强推理模型；留空则沿用默认模型名。",
            ),
        ),
        apply_url="https://platform.deepseek.com/api_keys",
        docs_url="https://api-docs.deepseek.com/zh-cn/",
        requirement="recommended",
        note=(
            "未配置时 AI 行程生成回退到本地确定性生成器，「一键入库」不可用。"
            "更换为第三方 OpenAI 兼容服务商时，可在下方「网页检索与抓取」单独填写 DeepSeek Key 保持联网检索可用。"
        ),
    ),
    ApiClientSpec(
        id="deepseek_search",
        name="DeepSeek 网页检索与抓取（可选独立配置）",
        vendor="DeepSeek 官方工具接口",
        purpose="一键入库资料检索、周边景点餐饮防幻觉检索、跨城交通与价格参考（/v1/tools/search、/v1/tools/fetch）。",
        features=("一键入库联网检索", "周边 POI 检索", "跨城交通与价格参考"),
        fields=(
            ConfigField(
                env="DEEPSEEK_SEARCH_API_KEY",
                label="独立检索 API Key",
                secret=True,
                placeholder="sk-...（留空则自动复用上方 LLM API Key）",
                hint="仅在上方 LLM 切换为其他非 DeepSeek 服务商时需要单独填写。",
            ),
            ConfigField(
                env="DEEPSEEK_SEARCH_BASE_URL",
                label="检索接口地址",
                secret=False,
                placeholder="https://api.deepseek.com",
                hint="留空时：若已配独立检索 Key 则默认走官方地址，否则跟随上方 LLM 接口地址。",
            ),
        ),
        apply_url="https://platform.deepseek.com/api_keys",
        docs_url="https://api-docs.deepseek.com/zh-cn/",
        requirement="optional",
        note="默认与上方 DeepSeek LLM 共用同一个密钥；拆开后可实现「第三方模型对话 + DeepSeek 官方联网检索」混搭。",
    ),
    ApiClientSpec(
        id="amap",
        name="高德 Web 服务 Key",
        vendor="高德开放平台",
        purpose="地址地理编码、POI 检索、步行路线规划与酒店坐标补全（境内自动 GCJ-02 转 WGS-84 纠偏）。",
        features=("地标坐标补全", "POI 检索", "步行距离与动线优化"),
        fields=(
            ConfigField(
                env="AMAP_WEB_SERVICE_API_KEY",
                label="Web 服务 Key",
                secret=True,
                placeholder="在高德控制台创建应用后获取",
                hint="需创建「Web 服务」类型 Key，而非 Web 端(JS API) Key。",
            ),
        ),
        apply_url="https://console.amap.com/dev/key/app",
        docs_url="https://lbs.amap.com/api/webservice/create-project-and-key",
        requirement="recommended",
        note="未配置时坐标解析回退 OpenStreetMap Nominatim，境内精度可能下降。",
    ),
    ApiClientSpec(
        id="amap_js",
        name="高德地图 Web 端（JS API）",
        vendor="高德开放平台",
        purpose="前端境内交互式地图渲染、自定义底图样式与服务端安全代理转发（/_AMapService）。",
        features=("境内交互地图", "真实道路折线展示", "安全密钥代理"),
        fields=(
            ConfigField(
                env="AMAP_JS_API_KEY",
                label="Web 端 (JS API) Key",
                secret=True,
                placeholder="在高德控制台申请 Web 端 (JS API) Key",
                hint="用于前端加载高德 JS API 2.0，需与下方安全密钥配套使用。",
            ),
            ConfigField(
                env="AMAP_JS_SECURITY_CODE",
                label="安全密钥 (jscode)",
                secret=True,
                placeholder="高德控制台生成的安全密钥",
                hint="仅保存在服务端并通过 /_AMapService 代理注入，绝不下发到浏览器。",
            ),
            ConfigField(
                env="AMAP_CUSTOM_MAP_STYLE_ID",
                label="自定义样式 ID",
                secret=False,
                placeholder="amap://styles/whitesmoke",
                hint="高德标准或自定义底图样式标识。",
            ),
            ConfigField(
                env="AMAP_ENABLE_OVERSEA",
                label="启用高德海外底图",
                secret=False,
                placeholder="false",
                hint="设为 true/false，控制是否在境外场景启用高德海外底图。",
            ),
        ),
        apply_url="https://console.amap.com/dev/key/app",
        docs_url="https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode",
        requirement="recommended",
        note="推荐与高德 Web 服务 Key 配合使用；安全密钥仅由后端代理注入。",
    ),
    ApiClientSpec(
        id="tianditu",
        name="国家天地图（境外/全球合规底图）",
        vendor="国家地理信息公共服务平台",
        purpose="为境外及全球视角提供合规底图瓦片与地理标注服务。",
        features=("境外合规底图", "全球地标展示"),
        fields=(
            ConfigField(
                env="TIANDITU_TK",
                label="天地图 Token (tk)",
                secret=True,
                placeholder="在天地图控制台申请浏览器端或服务端 tk",
                hint="用于境外地标与全球行程地图的合规底图加载。",
            ),
        ),
        apply_url="https://console.tianditu.gov.cn/api/key",
        docs_url="https://lbs.tianditu.gov.cn/server/MapService.html",
        requirement="optional",
        note="境外行程或全球视图推荐配置，避免使用国界不合规的海外开源瓦片。",
    ),
    ApiClientSpec(
        id="meituan",
        name="美团酒旅官方 Skill",
        vendor="美团开发者中心",
        purpose="生成行程草案并提供住宿 / 交通 / 门票价格参考，通过官方 ht-ai Skill 调用。",
        features=("行程草案", "价格参考补全"),
        fields=(
            ConfigField(
                env="MEITUAN_HT_TOKEN",
                label="Skill Token",
                secret=True,
                placeholder="在美团开发者中心完成实名认证后获取",
                hint="旧别名 MEITUAN_TRAVEL_TOKEN 仍兼容，优先使用 MEITUAN_HT_TOKEN。",
            ),
        ),
        apply_url="https://developer.meituan.com/zh/v2/dev/token",
        requirement="optional",
        note="调用依赖本机 Node.js/npx，使用固定版本 @meituan-travel/ht-ai@0.0.6；未配置时仅跳过价格参考。",
    ),
    ApiClientSpec(
        id="maptile",
        name="地图瓦片服务",
        vendor="OpenStreetMap（默认）/ 高德等合规服务",
        purpose="目录地图与行程地图的瓦片渲染。",
        features=("目录地图", "行程地图"),
        fields=(
            ConfigField(
                env="MAP_TILE_URL",
                label="瓦片地址模板",
                secret=False,
                placeholder="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                hint="必须包含 {z}/{x}/{y} 占位符；生产前请评估所选服务的许可与流量。",
            ),
        ),
        requirement="optional",
        note="未配置时地图页提示「地图瓦片服务未配置」，其余功能不受影响。",
    ),
)

# 允许通过配置页写入的全部环境变量名
WRITABLE_ENV_NAMES: frozenset[str] = frozenset(
    field.env for spec in CLIENT_SPECS for field in spec.fields
)


def mask_secret(value: str | None) -> str:
    """返回可安全展示的掩码，绝不泄露完整密钥。"""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return f"{text[:4]}****{text[-4:]}"


def _raw_value(settings: Settings, env: str) -> str | None:
    raw = getattr(settings, env.lower(), None)
    if raw is None:
        return None
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, str):
        return raw
    return raw.get_secret_value()


def _configured(settings: Settings, env: str) -> bool:
    value = _raw_value(settings, env)
    return bool(value and value.strip())


def field_snapshot(spec: ApiClientSpec, settings: Settings) -> list[dict[str, object]]:
    fields: list[dict[str, object]] = []
    for field in spec.fields:
        configured = _configured(settings, field.env)
        masked = ""
        if configured:
            masked = mask_secret(_raw_value(settings, field.env)) if field.secret else str(_raw_value(settings, field.env))
        fields.append(
            {
                "env": field.env,
                "label": field.label,
                "secret": field.secret,
                "hint": field.hint,
                "placeholder": field.placeholder,
                "configured": configured,
                "masked": masked,
            }
        )
    return fields


def _client_status(spec: ApiClientSpec, settings: Settings) -> str:
    """客户端开关只看主密钥（首个 secret 字段）。"""
    primary = next((field for field in spec.fields if field.secret), None)
    if primary is None:
        return "configured"
    return "configured" if _configured(settings, primary.env) else "missing"


def build_snapshot(settings: Settings) -> dict[str, object]:
    """构建配置页渲染用的只读状态快照。"""
    clients: list[dict[str, object]] = []
    for spec in CLIENT_SPECS:
        clients.append(
            {
                "id": spec.id,
                "name": spec.name,
                "vendor": spec.vendor,
                "purpose": spec.purpose,
                "features": list(spec.features),
                "requirement": spec.requirement,
                "apply_url": spec.apply_url,
                "docs_url": spec.docs_url,
                "note": spec.note,
                "status": _client_status(spec, settings),
                "fields": field_snapshot(spec, settings),
            }
        )
    return {
        "app_env": settings.app_env,
        "can_edit": not settings.is_production,
        "clients": clients,
    }


def update_env_file(values: dict[str, str], env_path: Path | None = None) -> Path:
    """把键值对写入项目 .env，保留既有行序与注释；空值表示清空该变量。

    环境变量名白名单由 API 层与这里共同把关；本函数额外拒绝含换行、
    井号等非法字符的值，防止注入任意 .env 行。
    """
    target = env_path or (Path.cwd() / ".env")
    clean: dict[str, str] = {}
    for env, value in values.items():
        if env not in WRITABLE_ENV_NAMES:
            raise ValueError(f"不支持写入的环境变量：{env}")
        text = value.strip()
        if _FORBIDDEN_VALUE_PATTERN.search(text):
            raise ValueError(f"{env} 的值包含非法字符（换行、井号等）。")
        clean[env] = text

    existing_lines: list[str] = []
    if target.exists():
        existing_lines = target.read_text(encoding="utf-8").splitlines()

    lines = list(existing_lines)
    for env, value in clean.items():
        lines = _upsert_line(lines, env, value)

    content = "\n".join(lines)
    if content and not content.endswith("\n"):
        content += "\n"
    if not existing_lines:
        content = _ENV_FILE_HEADER + content
    target.write_text(content, encoding="utf-8")
    return target


def _upsert_line(lines: list[str], env: str, value: str) -> list[str]:
    """替换既有赋值行（多余重复赋值一并去除），没有则在文件尾追加。"""
    pattern = re.compile(rf"^\s*{re.escape(env)}\s*=")
    output: list[str] = []
    replaced = False
    for line in lines:
        if pattern.match(line):
            if not replaced:
                output.append(f"{env}={value}")
                replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"{env}={value}")
    return output


def refresh_runtime_settings() -> None:
    """清空缓存的 Settings，让后续请求读到新的 .env。"""
    get_settings.cache_clear()


def run_client_probe(client_id: str, settings: Settings) -> tuple[bool, str]:
    """对指定客户端做一次轻量连通性探测，返回 (是否可用, 说明)。

    说明：meituan 只检查本地可用性（Token + npx），不实际调用官方 Skill，
    避免探测动作本身产生外部请求与费用。
    """
    from app.integrations.amap_web_service import (
        AmapConfigurationError,
        AmapServiceError,
        AmapWebService,
    )
    from app.integrations.deepseek_client import (
        DeepSeekClient,
        DeepSeekClientError,
        DeepSeekConfigurationError,
    )
    from app.integrations.meituan_travel_mcp import MeituanTravelMcp

    if client_id == "amap":
        key = settings.amap_web_service_api_key
        if not key or not key.get_secret_value().strip():
            return False, "未配置 AMAP_WEB_SERVICE_API_KEY。"
        try:
            location = AmapWebService(key.get_secret_value().strip()).geocode("北京市东城区")
        except AmapConfigurationError as exc:
            return False, str(exc)
        except AmapServiceError as exc:
            return False, f"高德拒绝了请求：{exc}"
        if location:
            return True, f"地理编码正常，示例地址返回坐标 {location}。"
        return False, "高德服务可达，但示例地址未解析出坐标，请确认 Key 类型为「Web 服务」且已开通所需服务。"

    if client_id == "amap_js":
        js_key = settings.amap_js_api_key
        sec_code = settings.amap_js_security_code
        has_key = bool(js_key and js_key.get_secret_value().strip())
        has_sec = bool(sec_code and sec_code.get_secret_value().strip())
        if not has_key and not has_sec:
            return False, "未配置 AMAP_JS_API_KEY 与 AMAP_JS_SECURITY_CODE。"
        if not has_key:
            return False, "已配置安全密钥，但缺少 AMAP_JS_API_KEY。"
        if not has_sec:
            return False, "已配置 AMAP_JS_API_KEY，但缺少 AMAP_JS_SECURITY_CODE（代理转发需要）。"
        return True, "高德地图 Web 端 (JS API) Key 与安全密钥均已配置。"

    if client_id == "tianditu":
        tk = settings.tianditu_tk
        if not tk or not tk.get_secret_value().strip():
            return False, "未配置 TIANDITU_TK。"
        return True, "国家天地图 Token (TIANDITU_TK) 已配置。"

    if client_id == "llm":
        key = settings.deepseek_api_key
        if not key or not key.get_secret_value().strip():
            return False, "未配置 DEEPSEEK_API_KEY。"
        client = DeepSeekClient(
            key.get_secret_value().strip(),
            base_url=settings.deepseek_base_url,
            model=settings.deepseek_model,
            thinking=settings.deepseek_thinking,
            trust_env=settings.http_trust_env,
        )
        try:
            reply = client.chat([{"role": "user", "content": "连接测试，请只回复：正常"}])
        except DeepSeekConfigurationError as exc:
            return False, str(exc)
        except DeepSeekClientError as exc:
            return False, f"LLM 请求失败：{exc}"
        return True, f"模型 {settings.deepseek_model} 响应正常：{reply[:40]}"

    if client_id == "deepseek_search":
        from app.integrations.search.base import SearchConfigurationError, SearchProviderError
        from app.integrations.search.deepseek_web_search import DeepSeekWebSearchProvider

        key = settings.effective_search_api_key
        if not key or not key.get_secret_value().strip():
            return False, "未配置 DEEPSEEK_SEARCH_API_KEY（且未配置可回落的 DEEPSEEK_API_KEY）。"
        provider = DeepSeekWebSearchProvider(
            key.get_secret_value().strip(),
            base_url=settings.effective_search_base_url,
            trust_env=settings.http_trust_env,
        )
        try:
            result = provider.search("故宫博物院 开放时间", count=1)
        except (SearchConfigurationError, SearchProviderError) as exc:
            return False, f"网页检索请求失败：{exc}"
        return True, f"网页检索接口正常，返回 {len(result.references)} 条参考。"

    if client_id == "meituan":
        token = settings.effective_meituan_travel_token
        if not token or not token.get_secret_value().strip():
            return False, "未配置 MEITUAN_HT_TOKEN。"
        skill = MeituanTravelMcp(token.get_secret_value().strip())
        if not skill.is_available():
            return False, "Token 已配置，但本机未检测到 npx（请安装 Node.js）。"
        return True, "Token 与 npx 均就绪（未实际调用官方 Skill，避免产生外部请求）。"

    if client_id == "maptile":
        url = (settings.map_tile_url or "").strip()
        if not url:
            return False, "未配置 MAP_TILE_URL。"
        if "{z}" not in url or "{x}" not in url or "{y}" not in url:
            return False, "瓦片地址缺少 {z}/{x}/{y} 占位符。"
        return True, f"瓦片地址已配置：{url}"

    raise ValueError(f"未知的客户端：{client_id}")
