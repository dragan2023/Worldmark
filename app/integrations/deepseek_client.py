"""Minimal DeepSeek chat-completions client (OpenAI-compatible endpoint).

Deliberately keeps the same shape as the other integration clients in this
package: a thin ``httpx`` wrapper with an injectable transport so tests never
make a real network call.
"""

import json
from collections.abc import Iterator, Mapping
from typing import Any

import httpx


class DeepSeekConfigurationError(RuntimeError):
    """Raised before a request when required local configuration is absent."""


class DeepSeekClientError(RuntimeError):
    """Raised when DeepSeek rejects, fails, or returns an unusable payload.

    ``retryable`` 区分「可重试」（限速/5xx/网络抖动）与「重试无意义」
    （Key 无效、余额不足、参数错误），避免对鉴权失败做三次无效重试。
    """

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


_NON_RETRYABLE_STATUS = {400, 401, 402, 403, 404, 422}


# 常见错误码 → 可读提示：避免把「请求失败」四个字直接甩给用户。
_STATUS_MESSAGES = {
    400: "DeepSeek 请求参数不合法，请检查输入内容。",
    401: "DeepSeek API Key 无效或未授权，请到「个人密钥」页检查。",
    402: "DeepSeek 账户余额不足，无法继续生成。",
    429: "DeepSeek 请求过于频繁（限速），请稍后重试。",
    500: "DeepSeek 服务内部错误，请稍后重试。",
    503: "DeepSeek 服务暂时不可用，请稍后重试。",
    504: "DeepSeek 响应超时，请稍后重试。",
}


def _status_message(status_code: int) -> str:
    return _STATUS_MESSAGES.get(status_code, f"DeepSeek 请求失败（HTTP {status_code}）。")


def repair_truncated_json(raw: str) -> str:
    """Best-effort repair of a truncated or sloppy JSON object string.

    Handles markdown code fences, surrounding prose, trailing commas, and
    unclosed brackets/arrays so a partially-complete model response can still
    be parsed. Raises ``ValueError`` when the content is truncated inside a
    string value and cannot be salvaged (the caller should then retry).
    """
    text = raw.strip()
    if text.startswith("```"):
        text = text.lstrip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.rstrip("`").strip()
    start = text.find("{")
    if start == -1:
        raise ValueError("no JSON object found")
    text = text[start:]

    cleaned: list[str] = []
    stack: list[str] = []
    in_string = False
    escaped = False
    length = len(text)
    for index, char in enumerate(text):
        if in_string:
            cleaned.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            cleaned.append(char)
        elif char == "{":
            stack.append("}")
            cleaned.append(char)
        elif char == "[":
            stack.append("]")
            cleaned.append(char)
        elif char == "}":
            if stack and stack[-1] == "}":
                stack.pop()
                cleaned.append(char)
            else:
                break
        elif char == "]":
            if stack and stack[-1] == "]":
                stack.pop()
                cleaned.append(char)
            else:
                break
        elif char == ",":
            lookahead = index + 1
            while lookahead < length and text[lookahead] in " \t\r\n":
                lookahead += 1
            if lookahead < length and text[lookahead] in "}]":
                continue
            cleaned.append(char)
        else:
            cleaned.append(char)

    if in_string:
        raise ValueError("truncated inside a string value")

    result = "".join(cleaned).rstrip()
    return result + "".join(reversed(stack))


class DeepSeekClient:
    """Client for DeepSeek's OpenAI-compatible chat completions API."""

    name = "deepseek"

    def __init__(
        self,
        api_key: str | None,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash",
        thinking: bool = False,
        transport: httpx.BaseTransport | None = None,
        trust_env: bool = False,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._thinking = thinking
        self._transport = transport
        self._trust_env = trust_env

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
    ) -> str:
        """Return the assistant text for a chat conversation."""
        payload = self._build_payload(messages, temperature=temperature)
        body = self._post(payload)
        return self._extract_content(body)

    def chat_stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
    ) -> Iterator[str]:
        """Stream assistant text chunks via OpenAI-compatible SSE (stream=True)."""
        if not self._api_key:
            raise DeepSeekConfigurationError("DEEPSEEK_API_KEY is not configured.")
        payload = self._build_payload(messages, temperature=temperature, stream=True)
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=60.0, transport=self._transport, trust_env=self._trust_env) as client:
                with client.stream(
                    "POST",
                    f"{self._base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    for raw_line in response.iter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get("choices") or []
                        if not isinstance(choices, list) or not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            yield piece
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            raise DeepSeekClientError(
                _status_message(status_code),
                retryable=status_code not in _NON_RETRYABLE_STATUS,
            ) from exc
        except httpx.HTTPError as exc:
            raise DeepSeekClientError("无法连接 DeepSeek 模型服务，请检查网络或代理设置。") from exc

    def generate_json(
        self,
        messages: list[dict[str, str]],
        *,
        retries: int = 2,
    ) -> dict[str, Any]:
        """Request a JSON object response, parse it, and recover from bad output.

        Retries on empty content and unparseable/truncated JSON, repairing
        structural truncation locally before giving up. The request does not
        impose an output-length parameter, so the model can emit a complete document.
        """
        payload = self._build_payload(messages)
        payload["response_format"] = {"type": "json_object"}
        last_error: Exception | None = None
        for _ in range(retries + 1):
            try:
                body = self._post(payload)
            except DeepSeekConfigurationError:
                raise
            except DeepSeekClientError as exc:
                last_error = exc
                if not exc.retryable:
                    raise
                continue

            content = self._extract_content(body)
            if not content:
                last_error = DeepSeekClientError("DeepSeek returned empty content.")
                continue

            parsed = self._parse_content(content)
            if parsed is not None:
                return parsed
            last_error = DeepSeekClientError("DeepSeek returned unparseable JSON content.")
        raise last_error or DeepSeekClientError("DeepSeek failed to generate JSON.")

    @staticmethod
    def _parse_content(content: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(repair_truncated_json(content))
            except (ValueError, json.JSONDecodeError):
                return None
        return parsed if isinstance(parsed, dict) else None

    def _supports_thinking_param(self) -> bool:
        """仅 DeepSeek 官方接口或 deepseek-* 模型支持 thinking 开关，避免第三方兼容服务商报 400。"""
        base = self._base_url.lower()
        model = self._model.lower()
        return "api.deepseek.com" in base or model.startswith("deepseek-")

    def _build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self._model, "messages": messages, "stream": stream}
        # DeepSeek V4 enables thinking mode by default; we opt out unless requested,
        # while omitting the DeepSeek-specific field for third-party OpenAI-compatible vendors.
        if self._thinking:
            payload["thinking"] = {"type": "enabled"}
        elif self._supports_thinking_param():
            payload["thinking"] = {"type": "disabled"}
        if temperature is not None:
            payload["temperature"] = temperature
        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._api_key:
            raise DeepSeekConfigurationError("DEEPSEEK_API_KEY is not configured.")
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=60.0, transport=self._transport, trust_env=self._trust_env) as client:
                response = client.post(f"{self._base_url}/chat/completions", headers=headers, json=payload)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            raise DeepSeekClientError(
                _status_message(status_code),
                retryable=status_code not in _NON_RETRYABLE_STATUS,
            ) from exc
        except httpx.HTTPError as exc:
            raise DeepSeekClientError("无法连接 DeepSeek 模型服务，请检查网络或代理设置。") from exc
        try:
            body = response.json()
        except json.JSONDecodeError as exc:
            raise DeepSeekClientError("DeepSeek returned a non-JSON response.") from exc
        if not isinstance(body, dict):
            raise DeepSeekClientError("DeepSeek returned an unexpected response shape.")
        return body

    @staticmethod
    def _extract_content(body: Mapping[str, Any]) -> str:
        choices = body.get("choices") or []
        if not isinstance(choices, list) or not choices:
            raise DeepSeekClientError("DeepSeek response contains no choices.")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            raise DeepSeekClientError("DeepSeek response contains no message content.")
        return content.strip()
