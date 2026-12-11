"""高德地图 JS API 安全密钥服务端代理。

按高德官方文档要求，前端配置 `serviceHost: '/_AMapService'` 后，
所有地图样式、矢量瓦片及 REST 服务请求先经过本代理，由服务端自动注入
`jscode=<AMAP_JS_SECURITY_CODE>` 并转发至高德白名单主机，防止安全密钥泄露。
"""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import httpx

from app.core.config import Settings, get_settings

router = APIRouter(prefix="/_AMapService", tags=["amap-proxy"], include_in_schema=False)

_ALLOWED_HOSTS = frozenset({"webapi.amap.com", "fmap01.amap.com", "restapi.amap.com"})
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-encoding",
        "content-length",
    }
)


def _security_code(settings: Settings) -> str:
    secret = settings.amap_js_security_code
    value = secret.get_secret_value().strip() if secret else ""
    if not value:
        raise HTTPException(status_code=503, detail="AMAP_JS_SECURITY_CODE is not configured.")
    return value


def _build_target_url(path: str) -> str:
    cleaned = path.lstrip("/")
    if not cleaned or ".." in cleaned or "\\" in cleaned or "@" in cleaned or "://" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid proxy path.")
    if cleaned == "v4/map/styles":
        target = "https://webapi.amap.com/v4/map/styles"
    elif cleaned == "v3/vectormap":
        target = "https://fmap01.amap.com/v3/vectormap"
    else:
        target = f"https://restapi.amap.com/{cleaned}"

    parsed = urlparse(target)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
        raise HTTPException(status_code=400, detail="Target host is not allowed.")
    return target


async def _forward_request(request: Request, target_url: str, jscode: str) -> Response:
    params = list(request.query_params.multi_items())
    filtered_params = [(k, v) for k, v in params if k != "jscode"]
    filtered_params.append(("jscode", jscode))

    forward_headers: dict[str, str] = {}
    content_type = request.headers.get("content-type")
    if content_type:
        forward_headers["content-type"] = content_type
    accept = request.headers.get("accept")
    if accept:
        forward_headers["accept"] = accept

    body = await request.body() if request.method == "POST" else None

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            upstream = await client.request(
                method=request.method,
                url=target_url,
                params=filtered_params,
                headers=forward_headers,
                content=body,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Amap upstream service unavailable.") from exc

    response_headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )


@router.api_route("/v4/map/styles", methods=["GET", "POST"])
async def proxy_map_styles(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    jscode = _security_code(settings)
    return await _forward_request(request, "https://webapi.amap.com/v4/map/styles", jscode)


@router.api_route("/v3/vectormap", methods=["GET", "POST"])
async def proxy_vectormap(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    jscode = _security_code(settings)
    return await _forward_request(request, "https://fmap01.amap.com/v3/vectormap", jscode)


@router.api_route("/{path:path}", methods=["GET", "POST"])
async def proxy_restapi(path: str, request: Request, settings: Settings = Depends(get_settings)) -> Response:
    jscode = _security_code(settings)
    target_url = _build_target_url(path)
    return await _forward_request(request, target_url, jscode)
