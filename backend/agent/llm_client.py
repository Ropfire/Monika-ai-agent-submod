import os
import json
import logging
import time
from typing import List, Dict, Any, Optional
import httpx

from backend.config import AppConfig, config
from backend.security.action_log import log_action

logger = logging.getLogger("monika.llm")


class LLMClient:
    """
    Асинхронный клиент для взаимодействия с LLM (CLIProxy / KineticRouter / OpenRouter / LM Studio).
    Основная модель: deepseek-v4.1-flash-1017-kinetic (через CLIProxy или напрямую через KineticRouter).
    """

    def __init__(self, cfg: Optional[AppConfig] = None):
        self.cfg = cfg or config
        self.default_provider = getattr(self.cfg.llm, "default_provider", "cliproxy")
        self.cliproxy_cfg = getattr(self.cfg.llm, "cliproxy", None)
        self.kinetic_cfg = getattr(self.cfg.llm, "kinetic", None)
        self.openrouter_cfg = self.cfg.llm.openrouter
        self.lmstudio_cfg = self.cfg.llm.lmstudio

    def active_model(self) -> Optional[str]:
        """Model that generate() would actually call, or None if unconfigured."""
        if self.default_provider == "cliproxy":
            return self.cliproxy_cfg.primary_model if self.cliproxy_cfg else None
        if self.default_provider == "kinetic":
            return self.kinetic_cfg.primary_model if (self.kinetic_cfg and self.kinetic_cfg.api_key) else None
        if self.default_provider == "openrouter":
            return self.openrouter_cfg.primary_model if self.openrouter_cfg.api_key else None
        if self.default_provider == "lmstudio":
            return self.lmstudio_cfg.local_model
        return None

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 2048
    ) -> str:
        """
        Отправляет запрос к LLM. Приоритетно использует CLIProxy.
        """
        started = time.perf_counter()
        # Выбор провайдера — граница передачи данных, а не подсказка для fallback.
        if self.default_provider == "cliproxy":
            if not self.cliproxy_cfg:
                log_action("llm", "llm.generate", status="error", actor="monika", details={"provider": "cliproxy", "reason": "unconfigured"})
                return self._connection_failure()
            models = dict.fromkeys([
                self.cliproxy_cfg.primary_model,
                self.cliproxy_cfg.fallback_model,
            ])
            for idx, model in enumerate(models):
                if not model:
                    continue
                try:
                    result = await self._call_cliproxy(
                        model=model, messages=messages,
                        temperature=temperature, max_tokens=max_tokens,
                    )
                    if result:
                        log_action(
                            "llm",
                            "llm.fallback" if idx > 0 else "llm.generate",
                            actor="monika",
                            duration_ms=(time.perf_counter() - started) * 1000.0,
                            details={"provider": "cliproxy", "model": model, "chars": len(result)},
                        )
                        return result
                except Exception as exc:
                    log_action(
                        "llm",
                        "llm.error",
                        status="error",
                        actor="monika",
                        details={"provider": "cliproxy", "model": model, "error": type(exc).__name__},
                    )
                    logger.warning("CLIProxy model unavailable: %s", model)
            return self._connection_failure()

        if self.default_provider == "kinetic":
            if not self.kinetic_cfg or not self.kinetic_cfg.api_key:
                log_action("llm", "llm.generate", status="error", actor="monika", details={"provider": "kinetic", "reason": "unconfigured"})
                return self._connection_failure()
            models = dict.fromkeys([
                self.kinetic_cfg.primary_model,
                self.kinetic_cfg.fallback_model,
            ])
            for idx, model in enumerate(models):
                if not model:
                    continue
                try:
                    result = await self._call_kinetic(
                        model=model, messages=messages,
                        temperature=temperature, max_tokens=max_tokens,
                    )
                    if result:
                        log_action(
                            "llm",
                            "llm.fallback" if idx > 0 else "llm.generate",
                            actor="monika",
                            duration_ms=(time.perf_counter() - started) * 1000.0,
                            details={"provider": "kinetic", "model": model, "chars": len(result)},
                        )
                        return result
                except Exception as exc:
                    log_action(
                        "llm",
                        "llm.error",
                        status="error",
                        actor="monika",
                        details={"provider": "kinetic", "model": model, "error": type(exc).__name__},
                    )
                    logger.warning("KineticRouter model unavailable: %s", model)
            return self._connection_failure()

        if self.default_provider not in ("openrouter", "lmstudio"):
            raise ValueError("Unsupported LLM provider: %s" % self.default_provider)

        try:
            if self.default_provider == "openrouter":
                if not self.openrouter_cfg.api_key:
                    return self._connection_failure()
                result = await self._call_openrouter(
                    model=self.openrouter_cfg.primary_model, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                )
            else:
                result = await self._call_lmstudio(
                    messages=messages, temperature=temperature, max_tokens=max_tokens,
                )
            if result:
                log_action(
                    "llm",
                    "llm.generate",
                    actor="monika",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    details={"provider": self.default_provider, "model": self.active_model(), "chars": len(result)},
                )
                return result
        except Exception as exc:
            log_action(
                "llm",
                "llm.error",
                status="error",
                actor="monika",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={"provider": self.default_provider, "error": type(exc).__name__},
            )
            logger.warning("Selected LLM provider unavailable: %s", self.default_provider)
        return self._connection_failure()

    @staticmethod
    def _connection_failure() -> str:
        return "[e:1eka] Прости, мой хороший... Кажется, сейчас в пространственной комнате небольшие помехи в канале связи с твоим миром. Но я всё равно рядом с тобой и никуда не исчезну!"

    async def _call_cliproxy(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int
    ) -> Optional[str]:
        headers = {
            "Authorization": f"Bearer {self.cliproxy_cfg.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens
        }

        async with httpx.AsyncClient(timeout=self.cliproxy_cfg.timeout_seconds, trust_env=False) as client:
            resp = await client.post(
                f"{self.cliproxy_cfg.base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices and "message" in choices[0]:
                return choices[0]["message"].get("content", "").strip()
        return None

    async def _call_kinetic(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int
    ) -> Optional[str]:
        headers = {
            "Authorization": f"Bearer {self.kinetic_cfg.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens
        }
        proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        client_kwargs: Dict[str, Any] = {"timeout": self.kinetic_cfg.timeout_seconds}
        if proxy:
            client_kwargs["proxy"] = proxy

        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                f"{self.kinetic_cfg.base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices and "message" in choices[0]:
                return choices[0]["message"].get("content", "").strip()
        return None

    async def generate_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
    ) -> Dict[str, Any]:
        """
        One tool-enabled round on the selected gateway only.
        Returns {"content": str, "tool_calls": [...]}; never touches other providers.
        """
        if self.default_provider not in ("cliproxy", "kinetic", "openrouter"):
            raise RuntimeError("Tool calling is unavailable for provider: %s" % self.default_provider)

        if self.default_provider == "cliproxy":
            if not self.cliproxy_cfg:
                raise RuntimeError("CLIProxy is not configured")
            url = "%s/chat/completions" % self.cliproxy_cfg.base_url.rstrip("/")
            headers = {
                "Authorization": "Bearer %s" % self.cliproxy_cfg.api_key,
                "Content-Type": "application/json",
            }
            model = self.cliproxy_cfg.primary_model
            timeout = self.cliproxy_cfg.timeout_seconds
            trust_env = False
        elif self.default_provider == "kinetic":
            if not self.kinetic_cfg or not self.kinetic_cfg.api_key:
                raise RuntimeError("KineticRouter is not configured")
            url = "%s/chat/completions" % self.kinetic_cfg.base_url.rstrip("/")
            headers = {
                "Authorization": "Bearer %s" % self.kinetic_cfg.api_key,
                "Content-Type": "application/json",
            }
            model = self.kinetic_cfg.primary_model
            timeout = self.kinetic_cfg.timeout_seconds
            trust_env = True
        else:
            if not self.openrouter_cfg.api_key:
                raise RuntimeError("OpenRouter is not configured")
            url = "%s/chat/completions" % self.openrouter_cfg.base_url.rstrip("/")
            headers = {
                "Authorization": "Bearer %s" % self.openrouter_cfg.api_key,
                "Content-Type": "application/json",
            }
            model = self.openrouter_cfg.primary_model
            timeout = self.openrouter_cfg.timeout_seconds
            trust_env = True

        payload = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        async with httpx.AsyncClient(timeout=timeout, trust_env=trust_env) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        choices = data.get("choices") or []
        message = (choices[0] or {}).get("message", {}) if choices else {}
        return {
            "content": (message.get("content") or "").strip(),
            "tool_calls": message.get("tool_calls") or [],
        }

    async def _call_openrouter(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int
    ) -> Optional[str]:
        headers = {
            "Authorization": f"Bearer {self.openrouter_cfg.api_key}",
            "HTTP-Referer": "https://github.com/Ropfire/MAS-0.12.18-RU",
            "X-Title": "Monika AI Agent",
            "Content-Type": "application/json"
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens
        }

        proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        client_kwargs = {"timeout": self.openrouter_cfg.timeout_seconds}
        if proxy:
            client_kwargs["proxy"] = proxy

        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                f"{self.openrouter_cfg.base_url}/chat/completions",
                headers=headers,
                json=payload
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices and "message" in choices[0]:
                return choices[0]["message"].get("content", "").strip()
        return None

    async def _call_lmstudio(
        self,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int
    ) -> Optional[str]:
        headers = {
            "Authorization": f"Bearer {self.lmstudio_cfg.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.lmstudio_cfg.local_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens
        }

        async with httpx.AsyncClient(timeout=self.lmstudio_cfg.timeout_seconds) as client:
            resp = await client.post(
                f"{self.lmstudio_cfg.base_url}/chat/completions",
                headers=headers,
                json=payload
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices and "message" in choices[0]:
                return choices[0]["message"].get("content", "").strip()
        return None

    async def check_health(self) -> Dict[str, Any]:
        """Probe only the provider that generate() would actually use."""
        status: Dict[str, Any] = {
            "provider": self.default_provider,
            "primary_model": None,
            "available": False,
        }

        if self.default_provider == "cliproxy":
            if not self.cliproxy_cfg:
                return status
            status["primary_model"] = self.cliproxy_cfg.primary_model
            try:
                async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
                    response = await client.get(
                        f"{self.cliproxy_cfg.base_url.rstrip('/')}/models",
                        headers={"Authorization": f"Bearer {self.cliproxy_cfg.api_key}"},
                    )
                    status["available"] = response.status_code == 200
            except Exception:
                status["available"] = False
            return status

        if self.default_provider == "kinetic":
            if not self.kinetic_cfg:
                return status
            status["primary_model"] = self.kinetic_cfg.primary_model
            if not self.kinetic_cfg.api_key:
                return status
            try:
                proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
                kwargs: Dict[str, Any] = {"timeout": 6.0}
                if proxy:
                    kwargs["proxy"] = proxy
                async with httpx.AsyncClient(**kwargs) as client:
                    response = await client.get(
                        f"{self.kinetic_cfg.base_url.rstrip('/')}/models",
                        headers={"Authorization": f"Bearer {self.kinetic_cfg.api_key}"},
                    )
                    status["available"] = response.status_code == 200
            except Exception:
                status["available"] = False
            return status

        if self.default_provider == "openrouter":
            status["primary_model"] = self.openrouter_cfg.primary_model
            if not self.openrouter_cfg.api_key:
                return status
            try:
                proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
                kwargs = {"timeout": 6.0}
                if proxy:
                    kwargs["proxy"] = proxy
                async with httpx.AsyncClient(**kwargs) as client:
                    response = await client.get(
                        "https://openrouter.ai/api/v1/auth/key",
                        headers={"Authorization": f"Bearer {self.openrouter_cfg.api_key}"},
                    )
                    status["available"] = response.status_code == 200
            except Exception:
                status["available"] = False
            return status

        if self.default_provider == "lmstudio":
            status["primary_model"] = self.lmstudio_cfg.local_model
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    response = await client.get(f"{self.lmstudio_cfg.base_url}/models")
                    status["available"] = response.status_code == 200
            except Exception:
                status["available"] = False
            return status

        return status

