"""阶段4：调用兼容 Chat Completions / tool_calls 协议的远端模型。

仅供学习。真实部署还需要提供方兼容性验证、限流、数据脱敏和成本管理。
"""

import os
from time import perf_counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import HTTPException
from app.observability import observe

ROOT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    model: str


def get_llm_settings() -> LLMSettings:
    """优先读取系统环境变量，其次读取项目根目录的 .env。"""
    load_dotenv(ROOT_DIR / ".env", override=False)
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key or api_key == "replace-with-your-key":
        raise HTTPException(status_code=503, detail="尚未配置 LLM_API_KEY，请检查项目根目录 .env")
    base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.getenv("LLM_MODEL", "deepseek-flash").strip()
    if not base_url.startswith("https://") and not base_url.startswith("http://127.0.0.1"):
        raise HTTPException(status_code=503, detail="LLM_BASE_URL 必须是 HTTPS 地址或本机地址")
    if not model:
        raise HTTPException(status_code=503, detail="LLM_MODEL 不能为空")
    return LLMSettings(api_key=api_key, base_url=base_url, model=model)


def call_chat_completion(
    settings: LLMSettings,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """通过HTTP请求模型，不在异常中泄露密钥或完整响应。"""
    payload = {
        "model": settings.model,
        "messages": messages,
        "stream": False,
    }
    # 普通知识问答不需要工具；部分兼容API不接受 tools=[] 与 tool_choice=auto 的组合。
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    url = f"{settings.base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {settings.api_key}"}

    started = perf_counter()
    error_code = "none"
    try:
        if client is None:
            with httpx.Client(timeout=httpx.Timeout(30, connect=10)) as http:
                response = http.post(url, json=payload, headers=headers)
        else:
            response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
        message = data["choices"][0]["message"]
        if not isinstance(message, dict):
            raise TypeError("invalid provider message")
        return message
    except httpx.TimeoutException:
        error_code = "provider_timeout"
        raise HTTPException(status_code=504, detail="模型服务请求超时，请稍后重试") from None
    except httpx.HTTPStatusError as exc:
        error_code = "provider_rate_limit" if exc.response.status_code == 429 else "provider_http_error"
        if exc.response.status_code == 429:
            raise HTTPException(status_code=503, detail="模型服务繁忙，请稍后重试") from None
        raise HTTPException(status_code=502, detail="模型接口请求失败，请检查服务和配置") from None
    except (httpx.RequestError, ValueError):
        error_code = "provider_network_error"
        raise HTTPException(status_code=502, detail="模型接口请求失败，请检查网络、API Key与模型配置") from None
    except (KeyError, IndexError, TypeError):
        error_code = "provider_invalid_response"
        raise HTTPException(status_code=502, detail="模型返回了无法解析的数据结构") from None
    finally:
        observe(
            "llm_call", outcome="ok" if error_code == "none" else "error",
            error_code=error_code, duration_ms=(perf_counter() - started) * 1000,
        )
