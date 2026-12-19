"""Provider profiles for OpenAI-compatible chat completions."""
from __future__ import annotations

import asyncio
import os
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values


class WorkspaceError(Exception):
    """An actionable error that can be shown in the interface."""


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    model: str


PROVIDERS = {
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "gpt-5.4-mini"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com", "deepseek-flash"),
    "dashscope": Provider("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    "anthropic": Provider("Claude", "https://api.anthropic.com/v1", "claude-sonnet-4-6"),
    "gemini": Provider("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-4-hydrogen"),
    "ollama": Provider("Ollama", "http://127.0.0.1:11434/v1", "qwen3:8b"),
    "custom": Provider("自定义", "", ""),
}


@dataclass(frozen=True)
class AppConfig:
    api_key: str = field(repr=False, default="")
    model: str = PROVIDERS["openai"].model
    provider: str = "openai"
    base_url: str = ""
    streaming: bool = True

    @property
    def url(self):
        return (self.base_url or PROVIDERS[self.provider].url).rstrip("/")

    @property
    def name(self):
        return PROVIDERS[self.provider].name

    @property
    def label(self):
        return f"{self.name} · {self.model}"

    @classmethod
    def load(cls, provider=None):
        values = dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
        provider = provider or os.getenv("TRACERAG_PROVIDER", values.get("TRACERAG_PROVIDER") or "openai").strip().lower()
        if provider not in PROVIDERS:
            provider = "openai"
        preset = PROVIDERS[provider]

        # Keep the project key and its regional endpoint together.
        project_dashscope = provider == "dashscope" and (values.get("DASHSCOPE_API_KEY") or "").strip()

        def read(suffix, fallback=""):
            key = f"{provider.upper()}_{suffix}"
            if project_dashscope:
                return (values.get(key) or "").strip() or fallback
            return os.getenv(key, values.get(key) or "").strip() or fallback

        return cls(read("API_KEY"), read("MODEL", preset.model), provider, read("BASE_URL", preset.url))

    def validate(self):
        try:
            parsed = urlsplit(self.url)
            local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            valid = (parsed.hostname and parsed.port != 0 and not parsed.username and not parsed.password
                     and not parsed.query and not parsed.fragment and not self.url.endswith("/chat/completions")
                     and not any(ch.isspace() or ch in "{}\\@" for ch in self.url))
        except ValueError:
            valid = False
        if not valid:
            raise WorkspaceError("请填写完整的接口根地址，替换工作空间 ID，省略 /chat/completions。")
        if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
            raise WorkspaceError("远程接口请使用 HTTPS。仅本机允许使用 HTTP。")
        if not self.model.strip():
            raise WorkspaceError("请填写模型 ID。")
        if not self.api_key and not (local and self.provider in {"ollama", "custom"}):
            raise WorkspaceError("请填写当前服务商的 API Key。")

    def invoke(self, messages, timeout=60, *, transport=None, on_chunk=None, cancel=None):
        from langchain_openai import ChatOpenAI
        from langsmith import tracing_context
        from openai import APIConnectionError, APIStatusError, AuthenticationError, RateLimitError

        self.validate()
        try:
            local = urlsplit(self.url).hostname in {"localhost", "127.0.0.1", "::1"}
            client_options = dict(transport=transport, trust_env=not local and transport is None,
                                  timeout=timeout, follow_redirects=False)
            options = dict(model=self.model, api_key=self.api_key or "local", base_url=self.url,
                           timeout=timeout, max_retries=0, use_responses_api=False, http_socket_options=())
            if self.provider == "openai":
                options["max_tokens"] = 1800
            with tracing_context(enabled=False):
                if on_chunk is None:
                    with httpx.Client(**client_options) as client:
                        text = ChatOpenAI(http_client=client, **options).invoke(messages).text.strip()
                else:
                    async def stream():
                        async with httpx.AsyncClient(**client_options) as client:
                            model = ChatOpenAI(http_async_client=client, **options)
                            return await self._stream(model, messages, on_chunk, cancel)

                    text = asyncio.run(stream())
        except WorkspaceError:
            raise
        except AuthenticationError as exc:
            raise WorkspaceError(f"{self.name} 鉴权失败，请检查密钥及接口地址。") from exc
        except RateLimitError as exc:
            raise WorkspaceError(f"{self.name} 达到速率或额度限制，请稍后重试。") from exc
        except APIConnectionError as exc:
            raise WorkspaceError(f"无法连接 {self.name}，请检查网络、地址及服务状态。") from exc
        except APIStatusError as exc:
            if on_chunk is not None and exc.status_code in (400, 422):
                raise WorkspaceError(f"{self.name} 返回 HTTP {exc.status_code}，请核对模型参数或关闭流式输出后重试。") from exc
            raise WorkspaceError(f"{self.name} 返回 HTTP {exc.status_code}，请核对地址、模型 ID 和权限。") from exc
        except Exception as exc:
            if on_chunk is not None:
                raise WorkspaceError(f"{self.name} 流式请求失败，请检查网络或在模型设置中关闭流式输出后重试。") from exc
            raise WorkspaceError(f"{self.name} 请求异常，请确认支持 Chat Completions 接口。") from exc
        if not text:
            if on_chunk is not None:
                raise WorkspaceError(f"{self.name} 未返回流式文本，请检查模型或关闭流式输出后重试。")
            raise WorkspaceError(f"{self.name} 返回空文本，请检查模型和参数。")
        return text

    @staticmethod
    async def _stream(model, messages, on_chunk, cancel):
        parts = []

        async def receive():
            async with aclosing(model.astream(messages)) as chunks:
                async for chunk in chunks:
                    if chunk.text:
                        parts.append(chunk.text)
                        on_chunk(chunk.text)

        if cancel is None:
            await receive()
        else:
            # Interrupt a pending network read even when no tokens are arriving.
            task = asyncio.create_task(receive())
            while not task.done():
                if cancel.is_set():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    raise WorkspaceError("已停止生成")
                await asyncio.wait([task], timeout=0.05)
            await task
        return "".join(parts).strip()

