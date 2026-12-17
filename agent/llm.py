"""
LLM 大模型 HTTP API 调用与向量 Embedding 封装模块。
默认采用标准 HTTP API 接入（兼容 OpenAI / DeepSeek / 通义千问 / 智谱 / Kimi / 中转站及 Gemini API），
只需在 .env 中配置 LLM_BASE_URL、LLM_API_KEY 与 LLM_MODEL 即可直接使用。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from typing import Any, Dict, List, Optional

import httpx


class LLMClient:
    """统一的大模型 API 客户端，封装结构化 JSON 推理与文本向量化能力。"""

    def __init__(
        self,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        embed_model: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> None:
        self.provider = (provider or os.getenv("LLM_PROVIDER", "api")).strip().lower()
        if timeout is not None:
            self.timeout = float(timeout)
        else:
            try:
                self.timeout = float(os.getenv("LLM_TIMEOUT", "45.0").strip() or "45.0")
            except ValueError:
                self.timeout = 45.0

        # 统一接入 API 配置（兼容常见 LLM_* / OPENAI_* / GEMINI_* 环境变量）
        self.api_key = (
            api_key
            or os.getenv("LLM_API_KEY", "").strip()
            or os.getenv("OPENAI_API_KEY", "").strip()
            or os.getenv("GEMINI_API_KEY", "").strip()
        )
        self.base_url = (
            base_url
            or os.getenv("LLM_BASE_URL", "").strip()
            or os.getenv("OPENAI_BASE_URL", "").strip()
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = (
            model
            or os.getenv("LLM_MODEL", "").strip()
            or os.getenv("OPENAI_MODEL", "").strip()
            or os.getenv("GEMINI_MODEL", "").strip()
            or "gpt-4o-mini"
        )
        self.embed_model = (
            embed_model
            or os.getenv("LLM_EMBED_MODEL", "").strip()
            or os.getenv("GEMINI_EMBED_MODEL", "").strip()
            or "text-embedding-3-small"
        )
        self._embed_api_disabled = False
        self._embed_cache: Dict[str, List[float]] = {}

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> Dict[str, Any]:
        """
        调用外部大模型 API 并解析返回的结构化 JSON。
        支持：
        - api / openai：调用 {LLM_BASE_URL}/chat/completions（OpenAI 兼容 REST API）
        - gemini：直接调用 Gemini REST API (generateContent)
        """
        if self.provider == "gemini":
            raw_text = self._call_gemini_rest_chat(system_prompt, user_prompt, temperature)
        else:
            raw_text = self._call_http_chat_completions(system_prompt, user_prompt, temperature)
        return self._extract_json(raw_text)

    def _has_valid_key(self) -> bool:
        placeholders = {
            "",
            "your_api_key_here",
            "your_openai_api_key_here",
            "your_gemini_api_key_here",
        }
        return self.api_key not in placeholders

    def _call_http_chat_completions(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        """
        通过 HTTP POST 调用标准 OpenAI 兼容 /chat/completions 接口。
        若服务商不支持 response_format={"type": "json_object"}，自动降级重试一次。
        """
        if not self._has_valid_key():
            raise RuntimeError("尚未配置有效的 LLM_API_KEY，请在 backend/.env 中填写接入 API 密钥。")

        url = self.base_url if self.base_url.endswith("/chat/completions") else f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        base_payload: Dict[str, Any] = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        with httpx.Client(timeout=self.timeout) as client:
            # 优先携带 response_format 强制 JSON；若部分中转/第三方 API 返回 400/422，则降级不传该字段重试
            payload_with_json = {**base_payload, "response_format": {"type": "json_object"}}
            resp = client.post(url, headers=headers, json=payload_with_json)
            if resp.status_code in (400, 422):
                resp = client.post(url, headers=headers, json=base_payload)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"大模型 API 返回格式异常: {data}")
        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise RuntimeError("大模型 API 返回了空内容")
        return str(content)

    def _call_gemini_rest_chat(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        """通过原生 Gemini REST API (HTTP) 调用 generateContent。"""
        if not self._has_valid_key():
            raise RuntimeError("尚未配置有效的 LLM_API_KEY / GEMINI_API_KEY，请在 backend/.env 中填写。")

        base = (
            self.base_url
            if "generativelanguage.googleapis.com" in self.base_url
            else "https://generativelanguage.googleapis.com/v1beta"
        )
        url = f"{base}/models/{self.model}:generateContent"
        params = {"key": self.api_key}
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
            },
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, params=params, json=payload)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not text:
            raise RuntimeError(f"Gemini API 返回为空: {data}")
        return text

    def embed(self, text: str) -> List[float]:
        """将单条文本转换为语义向量（复用批量接口与内存缓存）。"""
        return self.embed_many([text])[0]

    def embed_many(self, texts: List[str]) -> List[List[float]]:
        """
        批量将多条文本转换为语义向量：
        1. 命中内存缓存直接返回；
        2. 优先用单次 /embeddings 请求批量向量化，若中转站不支持或超时则立即熔断并降级到本地哈希向量，
           避免逐条阻塞导致工具调用超时。
        """
        if not texts:
            return []

        results: List[Optional[List[float]]] = [None] * len(texts)
        uncached_indices: List[int] = []
        uncached_texts: List[str] = []

        for idx, raw in enumerate(texts):
            cleaned = (raw or "").strip()
            if not cleaned:
                results[idx] = [0.0] * 128
                continue
            cached = self._embed_cache.get(cleaned)
            if cached is not None:
                results[idx] = cached
            else:
                uncached_indices.append(idx)
                uncached_texts.append(cleaned)

        if uncached_texts and self._has_valid_key() and self.provider != "gemini" and not self._embed_api_disabled:
            try:
                embed_base = self.base_url[:-17] if self.base_url.endswith("/chat/completions") else self.base_url
                url = f"{embed_base}/embeddings"
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                }
                payload_input: Any = uncached_texts[0] if len(uncached_texts) == 1 else uncached_texts
                payload = {"model": self.embed_model, "input": payload_input}
                with httpx.Client(timeout=5.0) as client:
                    resp = client.post(url, headers=headers, json=payload)
                    if resp.status_code == 200:
                        data = resp.json().get("data") or []
                        if len(data) == len(uncached_texts):
                            data_sorted = sorted(data, key=lambda item: int(item.get("index", 0)))
                            for pos, item in enumerate(data_sorted):
                                emb = item.get("embedding")
                                if isinstance(emb, list) and emb:
                                    vec = list(emb)
                                    target_idx = uncached_indices[pos]
                                    results[target_idx] = vec
                                    if len(self._embed_cache) < 512:
                                        self._embed_cache[uncached_texts[pos]] = vec
                    elif resp.status_code in (400, 401, 403, 404, 405, 501):
                        # 中转站不支持 /embeddings 时及时降级，避免每次检索重复等待
                        self._embed_api_disabled = True
            except Exception:
                self._embed_api_disabled = True

        for idx, raw in enumerate(texts):
            if results[idx] is None:
                cleaned = (raw or "").strip()
                vec = self._local_hash_embedding(cleaned, dim=128)
                results[idx] = vec
                if cleaned and len(self._embed_cache) < 512:
                    self._embed_cache[cleaned] = vec

        return [r if r is not None else [0.0] * 128 for r in results]

    @staticmethod
    def _local_hash_embedding(text: str, dim: int = 128) -> List[float]:
        """本地多粒度字符 N-gram 哈希归一化向量（用于未提供 Embedding API 时的本地 RAG 兜底）。"""
        vec = [0.0] * dim
        normalized = re.sub(r"\s+", " ", text.lower()).strip()
        grams: List[str] = []
        for n in (1, 2, 3):
            if len(normalized) >= n:
                grams.extend(normalized[i : i + n] for i in range(len(normalized) - n + 1))
        for token in grams or [normalized]:
            digest = hashlib.md5(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    @staticmethod
    def _extract_json(raw: str) -> Dict[str, Any]:
        """兼容提取纯 JSON 或包裹在 ```json ... ``` 中的 JSON 响应。"""
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", text)
            if match:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, dict):
                    return parsed
        raise ValueError(f"LLM 未返回合法 JSON 格式: {raw}")
