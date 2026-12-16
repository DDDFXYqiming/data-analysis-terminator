from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

import httpx

from terminator.config.settings import Settings
from terminator.logger import get_logger

logger = get_logger()


# 指标内部可能捕获模型异常并返回固定统计段。保留该次试跑的降级原因，不改变正式报告的回退行为。
_preview: ContextVar[tuple[bool, list[str]] | None] = ContextVar("metric_preview", default=None)


@contextmanager
def preview_inference(allowed: bool) -> Iterator[list[str]]:
    warnings: list[str] = []
    token = _preview.set((allowed, warnings))
    try:
        yield warnings
    finally:
        _preview.reset(token)


class OpenAICompatibleClient:

    def __init__(self, settings: Settings | None = None):
        from terminator.config.settings import get_settings

        self._settings = settings or get_settings()
        self._base_url = (self._settings.llm_base_url or "").strip().rstrip("/")
        self._model = self._settings.llm_model.strip()
        self._api_key = self._settings.llm_api_key

    @property
    def is_available(self) -> bool:
        return bool(self._base_url and self._model and (self._api_key or "").strip())

    @property
    def model(self) -> str:
        """当前模型名。给 `/api/chat` 的返回带上，方便前端显示和排障。"""
        return self._model

    @property
    def protocol(self) -> str:
        """当前协议。默认是一个常量而不是猜出来的：不认识的取值按 OpenAI Chat 处理。

        不抛错是刻意的——配置文件写错一个字就让整个报告链路挂掉，
        代价远大于「按默认协议试一下」。
        """
        known = {"openai-chat", "openai-responses", "anthropic-messages"}
        value = (self._settings.llm_protocol or "").strip().lower()
        return value if value in known else "openai-chat"

    def headers(self) -> dict[str, str]:
        api_key = self._api_key or ""
        if self._settings.llm_auth_type == "x-server-param":
            return {
                "X-Server-Param": api_key,
                "Content-Type": "application/json",
            }
        if self.protocol == "anthropic-messages":
            # Anthropic 用 x-api-key，不是 Bearer；另外必须带版本头，
            # 缺了会被拒（400），而错误信息不会直说是少了这个头。
            return {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def endpoint(self) -> str:
        if self.protocol == "openai-responses":
            return f"{self._base_url}/responses"
        if self.protocol == "anthropic-messages":
            return f"{self._base_url}/messages"
        return f"{self._base_url}/chat/completions"

    def list_models(self) -> list[str]:
        response = httpx.get(f"{self._base_url}/models", headers=self.headers(), timeout=6.0)
        response.raise_for_status()
        body = response.json()
        items = body.get("data") if isinstance(body, dict) else body
        if not isinstance(items, list):
            return []
        names = []
        for item in items:
            name = item.get("id") if isinstance(item, dict) else item
            if (
                isinstance(name, str) and name and len(name) <= 256
                and name.isprintable() and name.strip() == name and name not in names
                and (not self._api_key or self._api_key not in name)
            ):
                names.append(name)
                if len(names) >= 200:
                    break
        return names

    def apply_thinking(self, body: dict[str, Any]) -> None:
        effort = (self._settings.llm_reasoning_effort or "").strip().lower()
        if self.protocol == "openai-chat":
            body.pop("reasoning_effort", None)
            body.pop("thinking", None)
            if effort == "off":
                if "deepseek" in self.model.lower():
                    body["thinking"] = {"type": "disabled"}
                else:
                    body["chat_template_kwargs"] = {**(body.get("chat_template_kwargs") or {}), "enable_thinking": False}
            elif effort:
                body["reasoning_effort"] = effort
            elif "chat_template_kwargs" not in body and self._settings.llm_disable_thinking:
                body["chat_template_kwargs"] = {"enable_thinking": False}
        elif self.protocol == "openai-responses":
            if effort:
                body["reasoning"] = {"effort": "none" if effort == "off" else effort}
            else:
                body.pop("reasoning", None)
        elif effort == "off":
            body["thinking"] = {"type": "disabled"}

    def _to_anthropic_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """OpenAI 形状 → Anthropic Messages。

        两处结构差异必须在这里抹平，否则请求发出去也读不回来：

        1. `system` 是顶层字段，不能留在 messages 里；
        2. `max_tokens` 必填 —— OpenAI 侧可选，Anthropic 侧漏了直接 400。
        """
        messages = list(payload.get("messages") or [])
        system = "\n".join(
            m.get("content", "") for m in messages if m.get("role") == "system"
        ).strip()
        rest = [m for m in messages if m.get("role") != "system"]
        out: dict[str, Any] = {
            "model": payload.get("model"),
            "messages": rest,
            # 4096 是够用的对话上限；报告里偶有长回答，给到 8192 更稳。
            "max_tokens": payload.get("max_tokens") or 8192,
        }
        if system:
            out["system"] = system
        self.apply_thinking(out)
        if payload.get("temperature") is not None:
            out["temperature"] = payload["temperature"]
        return out

    def _to_responses_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """OpenAI 形状 → Responses API。

        它用 `input` 而不是 `messages`，且 `input` 接受 Chat 那种 role/content
        数组，所以消息本身不用改写，只换键名。
        """
        out: dict[str, Any] = {
            "model": payload.get("model"),
            "input": payload.get("messages") or [],
        }
        self.apply_thinking(out)
        if payload.get("temperature") is not None:
            out["temperature"] = payload["temperature"]
        return out

    @staticmethod
    def _text_from_anthropic(data: dict[str, Any]) -> str:
        """Anthropic 的 content 是块数组，只有 type=="text" 的块是正文。"""
        return "".join(
            block.get("text", "")
            for block in (data.get("content") or [])
            if isinstance(block, dict) and block.get("type") == "text"
        )

    @staticmethod
    def _text_from_responses(data: dict[str, Any]) -> str:
        """Responses API 的正文在 output[].content[].text，同样是块结构。"""
        parts: list[str] = []
        for item in data.get("output") or []:
            if not isinstance(item, dict):
                continue
            for block in item.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "output_text":
                    parts.append(block.get("text", ""))
        return "".join(parts)

    def _post(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        protocol = self.protocol
        body = payload
        if protocol == "anthropic-messages":
            body = self._to_anthropic_payload(payload)
        elif protocol == "openai-responses":
            body = self._to_responses_payload(payload)
        response = httpx.post(
            self.endpoint(),
            headers=self.headers(),
            json=body,
            timeout=self._settings.llm_timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()
        if protocol == "anthropic-messages":
            # Anthropic 的 usage 是 input_tokens/output_tokens，按键名对不上，
            # 统一成 OpenAI 的名字，免得下游日志里一半有一半没有。
            usage = data.get("usage") or {}
            return self._text_from_anthropic(data), {
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
                "total_tokens": (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0),
            }
        if protocol == "openai-responses":
            usage = data.get("usage") or {}
            return self._text_from_responses(data), usage
        return data["choices"][0]["message"]["content"], data.get("usage") or {}

    def _stream(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        # 只有 OpenAI Chat 实现了流式。另外两个协议退回非流式：它们的
        # 流式事件格式各不相同，硬套一套 SSE 解析只会让人以为支持了其实没有。
        # 宁可慢一次，也不要返回半截内容。
        if self.protocol != "openai-chat":
            return self._post(payload)

        parts: list[str] = []
        usage: dict[str, Any] = {}
        with httpx.stream(
            "POST",
            f"{self._base_url}/chat/completions",
            headers=self.headers(),
            json={**payload, "stream": True},
            timeout=self._settings.llm_timeout_seconds,
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if not chunk:
                    continue
                if chunk == "[DONE]":
                    break
                event = json.loads(chunk)
                error = event.get("error")
                if error:
                    raise RuntimeError(f"LLM 流式调用失败: {error}")
                usage = event.get("usage") or usage
                for choice in event.get("choices") or []:
                    content = (choice.get("delta") or {}).get("content")
                    if content:
                        parts.append(content)
        return "".join(parts), usage

    def _request(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if self._settings.llm_stream:
            return self._stream(payload)
        return self._post(payload)

    def chat(
        self,
        prompt: str,
        system_message: str | None = None,
        chat_template_kwargs: dict[str, Any] | None = None,
    ) -> str:
        """单轮对话。保留原签名 —— 现有调用点一个都不用改。"""
        messages: list[dict[str, str]] = []
        if system_message:
            messages.append({"role": "system", "content": system_message})
        messages.append({"role": "user", "content": prompt})
        return self.chat_messages(messages, chat_template_kwargs=chat_template_kwargs)

    def chat_messages(
        self,
        messages: list[dict[str, str]],
        chat_template_kwargs: dict[str, Any] | None = None,
    ) -> str:
        """多轮对话。

        `chat()` 现在就是它的一层薄包装 —— 单轮 = 只有一条 user 消息。
        抽出来而不是在 `chat()` 里加分支：报告生成那些调用点不该因为
        多了个对话功能而多走一次判断。
        """
        trial = _preview.get()
        if trial is not None and not trial[0]:
            trial[1].append("本次试跑未确认模型调用，已停止推理")
            raise RuntimeError(trial[1][-1])
        if not self.is_available:
            if trial is not None:
                trial[1].append("模型未配置，请检查服务设置")
            logger.error("LLM 调用跳过: LLM 未配置 (缺少模型服务地址、模型名或密钥)")
            raise RuntimeError("LLM not configured (missing LLM_BASE_URL, LLM_MODEL or LLM_API_KEY)")

        logger.info("[LLM输入] 模型=%s 消息数=%d", self._model, len(messages))

        try:
            payload: dict[str, Any] = {
                "model": self._model,
                "messages": messages,
                "temperature": 0.1,
            }
            if chat_template_kwargs is not None:
                payload["chat_template_kwargs"] = chat_template_kwargs
            if self.protocol == "openai-chat":
                self.apply_thinking(payload)
            for attempt in range(2):
                try:
                    content, usage = self._request(payload)
                    break
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if attempt:
                        raise
                    logger.warning("[LLM输出] 传输失败，重试一次，类型=%s", type(exc).__name__)
            logger.info(f"[LLM输出] 响应长度={len(content) if content else 0}")
            if usage:
                logger.info(
                    f"[LLM输出-usage] "
                    f"prompt_tokens={usage.get('prompt_tokens', 0)} "
                    f"completion_tokens={usage.get('completion_tokens', 0)} "
                    f"total_tokens={usage.get('total_tokens', 0)}"
                )
            logger.info("=" * 60)
            if trial is not None and not (content or "").strip():
                trial[1].append("模型没有返回可用正文，请重试")
            return content
        except Exception as e:
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
            logger.error("[LLM输出] 调用失败，类型=%s HTTP=%s", type(e).__name__, status)
            if trial is not None:
                reason = f"模型服务返回 HTTP {status}" if status else "模型服务调用失败"
                if isinstance(e, httpx.TimeoutException):
                    reason = "模型服务超时"
                trial[1].append(f"{reason}，请检查配置后重试")
                raise RuntimeError(trial[1][-1]) from e
            raise


_llm_client: OpenAICompatibleClient | None = None


def get_llm_client() -> OpenAICompatibleClient:
    global _llm_client
    if _llm_client is None:
        from terminator.config.settings import get_settings as _get_settings

        _llm_client = OpenAICompatibleClient(_get_settings())
    return _llm_client


def reset_llm_client() -> None:
    """丢掉进程级 client 单例，下次 `get_llm_client()` 会按当前配置重建。

    为什么光清 `get_settings` 的缓存不够：`OpenAICompatibleClient.__init__` 把
    `base_url` / `model` / `api_key` 抠出来存成了**实例字段**。即使
    `get_settings()` 已经读到新值，这个对象仍抱着旧的，而且 `get_llm_client()`
    一旦初始化过就再也不重建 —— 两处缓存叠在一起，「保存成功」和「实际生效」
    才能长期不一致。

    刻意只清引用、不 dispose：client 里没有连接池或后台任务，
    旧对象被丢弃即释放，重建成本就是一次构造。
    """
    global _llm_client
    _llm_client = None

