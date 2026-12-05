"""Multi-tier STT Cascade with SaluteSpeech (Tier 1), LAN GigaAM-v2 (Tier 2/3), and dynamic provider registry."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Literal, Optional
from urllib.parse import urlsplit
import uuid

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger("monika.stt")

SALUTE_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
SALUTE_RECOGNIZE_URL = "https://smartspeech.sber.ru/rest/v1/speech:recognize"


class STTProviderProfile(BaseModel):
    """Configurable STT provider/model profile stored in stt_providers.json."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str
    kind: Literal["salute", "openai_http", "faster_whisper"]
    endpoint_url: str = ""
    model: str = "gigaam-v2"
    api_key: str = ""
    salute_scope: str = "SALUTE_SPEECH_PERS"
    enabled: bool = True
    priority: int = 10
    connect_timeout: float = Field(default=2.5, ge=0.2, le=30.0)
    timeout: float = Field(default=20.0, ge=1.0, le=120.0)


def _content_type_for_audio(filename: str) -> str:
    ext = Path(filename or "audio.wav").suffix.lower()
    if ext == ".ogg" or ext == ".opus":
        return "audio/ogg;codecs=opus"
    if ext == ".mp3":
        return "audio/mpeg"
    if ext == ".flac":
        return "audio/flac"
    if ext == ".pcm" or ext == ".raw":
        return "audio/x-pcm;bit=16;rate=16000"
    return "audio/x-pcm;bit=16;rate=16000" if ext == ".wav" else "audio/wav"


def _mask_secret(secret: str) -> str:
    clean = (secret or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "***"
    return clean[:3] + "..." + clean[-3:]


class STTCascade:
    """
    Ordered multi-tier STT router:
    1. Dynamic profiles from `stt_providers.json` (user can add/edit endpoints & priorities).
    2. Default seeded tiers when configured: SaluteSpeech -> PC GigaAM-v2 -> Server GigaAM-v2 -> local faster-whisper.
    """

    def __init__(
        self,
        *,
        providers_file: Optional[Path] = None,
        salute_auth_key: Optional[str] = None,
        salute_scope: str = "SALUTE_SPEECH_PERS",
        pc_stt_url: Optional[str] = None,
        server_stt_url: Optional[str] = None,
        custom_http_url: Optional[str] = None,
        custom_http_api_key: Optional[str] = None,
        custom_http_model: str = "whisper-1",
        connect_timeout: float = 2.5,
        timeout_seconds: float = 20.0,
        faster_whisper_fn: Optional[Callable[[bytes, str], Any]] = None,
        has_faster_whisper_fn: Optional[Callable[[], bool]] = None,
        http_client_factory: Optional[Callable[..., httpx.AsyncClient]] = None,
        allow_env_override: bool = True,
    ) -> None:
        self._providers_file = Path(providers_file) if providers_file else None
        self.salute_auth_key = (salute_auth_key or "").strip()
        self.salute_scope = (salute_scope or "SALUTE_SPEECH_PERS").strip()
        self.pc_stt_url = (pc_stt_url or "").strip()
        self.server_stt_url = (server_stt_url or "").strip()
        self.custom_http_url = (custom_http_url or "").strip()
        self.custom_http_api_key = (custom_http_api_key or "").strip()
        self.custom_http_model = (custom_http_model or "whisper-1").strip()
        self.connect_timeout = max(0.3, float(connect_timeout))
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self._faster_whisper_fn = faster_whisper_fn
        self._has_faster_whisper_fn = has_faster_whisper_fn
        self._http_client_factory = http_client_factory
        self.allow_env_override = bool(allow_env_override)

        self._salute_token: Optional[str] = None
        self._salute_token_exp: float = 0.0
        self._profiles: List[STTProviderProfile] = []
        self._load_or_seed_profiles()

    def _build_client(self, *, connect_timeout: float, total_timeout: float, verify: Any = True) -> httpx.AsyncClient:
        timeout = httpx.Timeout(total_timeout, connect=min(connect_timeout, total_timeout))
        if self._http_client_factory is not None:
            return self._http_client_factory(timeout=timeout, trust_env=False)
        return httpx.AsyncClient(timeout=timeout, trust_env=False, verify=verify)

    def _default_profiles(self) -> List[STTProviderProfile]:
        items: List[STTProviderProfile] = []
        if self.salute_auth_key:
            items.append(STTProviderProfile(
                id="salute_speech",
                name="Сбер SaluteSpeech (Tier 1)",
                kind="salute",
                endpoint_url=SALUTE_RECOGNIZE_URL,
                model="salute-speech",
                api_key=self.salute_auth_key,
                salute_scope=self.salute_scope,
                enabled=True,
                priority=10,
                connect_timeout=self.connect_timeout,
                timeout=self.timeout_seconds,
            ))
        if self.custom_http_url:
            items.append(STTProviderProfile(
                id="custom_http",
                name="Custom HTTP STT",
                kind="openai_http",
                endpoint_url=self.custom_http_url,
                model=self.custom_http_model,
                api_key=self.custom_http_api_key,
                enabled=True,
                priority=15,
                connect_timeout=self.connect_timeout,
                timeout=self.timeout_seconds,
            ))
        if self.pc_stt_url:
            items.append(STTProviderProfile(
                id="pc_gigaam",
                name="ПК GigaAM-v2 (Tier 2)",
                kind="openai_http",
                endpoint_url=self.pc_stt_url,
                model="gigaam-v2",
                enabled=True,
                priority=20,
                connect_timeout=self.connect_timeout,
                timeout=self.timeout_seconds,
            ))
        if self.server_stt_url:
            items.append(STTProviderProfile(
                id="server_gigaam",
                name="Сервер GigaAM-v2 (Tier 3)",
                kind="openai_http",
                endpoint_url=self.server_stt_url,
                model="gigaam-v2",
                enabled=True,
                priority=30,
                connect_timeout=self.connect_timeout,
                timeout=self.timeout_seconds,
            ))
        if self._has_faster_whisper_fn and self._has_faster_whisper_fn():
            items.append(STTProviderProfile(
                id="faster_whisper",
                name="Local faster-whisper",
                kind="faster_whisper",
                model="base",
                enabled=True,
                priority=40,
            ))
        return items

    def _load_or_seed_profiles(self) -> None:
        if self._providers_file is not None and self._providers_file.exists():
            try:
                raw = json.loads(self._providers_file.read_text(encoding="utf-8"))
                loaded = [STTProviderProfile.model_validate(item) for item in raw if isinstance(item, dict)]
                if loaded:
                    self._profiles = sorted(loaded, key=lambda p: p.priority)
                    return
            except Exception as exc:
                logger.warning("Failed to load stt_providers.json: %s", exc)
        self._profiles = sorted(self._default_profiles(), key=lambda p: p.priority)

    def _save_profiles(self) -> None:
        if self._providers_file is None:
            return
        try:
            self._providers_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._providers_file.with_suffix(".tmp")
            data = [p.model_dump(mode="json") for p in self._profiles]
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._providers_file)
        except Exception as exc:
            logger.warning("Failed to persist stt_providers.json: %s", exc)

    def list_providers(self, *, mask_secrets: bool = True) -> List[Dict[str, Any]]:
        profiles = sorted(self._profiles, key=lambda p: p.priority)
        out: List[Dict[str, Any]] = []
        for p in profiles:
            d = p.model_dump(mode="json")
            if mask_secrets:
                d["has_api_key"] = bool(p.api_key)
                d["api_key"] = _mask_secret(p.api_key)
            out.append(d)
        return out

    def upsert_provider(self, profile: STTProviderProfile) -> Dict[str, Any]:
        replaced = False
        updated: List[STTProviderProfile] = []
        for existing in self._profiles:
            if existing.id == profile.id:
                # Preserve existing secret if UI sent masked or empty string on edit.
                new_key = profile.api_key
                if not new_key or "..." in new_key or new_key == "***":
                    new_key = existing.api_key
                profile = profile.model_copy(update={"api_key": new_key})
                updated.append(profile)
                replaced = True
            else:
                updated.append(existing)
        if not replaced:
            updated.append(profile)
        self._profiles = sorted(updated, key=lambda p: p.priority)
        self._save_profiles()
        return [d for d in self.list_providers(mask_secrets=True) if d["id"] == profile.id][0]

    def delete_provider(self, provider_id: str) -> bool:
        before = len(self._profiles)
        self._profiles = [p for p in self._profiles if p.id != provider_id]
        if len(self._profiles) < before:
            self._save_profiles()
            return True
        return False

    def _effective_profiles(self) -> List[STTProviderProfile]:
        # Allow runtime env MONIKA_STT_URL override unless explicitly disabled (e.g. stt_url="")
        env_url = os.getenv("MONIKA_STT_URL", "").strip() if self.allow_env_override else ""
        profiles = [p for p in sorted(self._profiles, key=lambda x: x.priority) if p.enabled]
        if env_url and not any(p.endpoint_url == env_url for p in profiles):
            profiles.insert(0, STTProviderProfile(
                id="env_stt",
                name="Env MONIKA_STT_URL",
                kind="openai_http",
                endpoint_url=env_url,
                model=self.custom_http_model,
                api_key=os.getenv("MONIKA_STT_API_KEY", "").strip(),
                priority=5,
                connect_timeout=self.connect_timeout,
                timeout=self.timeout_seconds,
            ))
        if not profiles and self._has_faster_whisper_fn and self._has_faster_whisper_fn():
            profiles.append(STTProviderProfile(
                id="faster_whisper",
                name="Local faster-whisper",
                kind="faster_whisper",
                model="base",
                priority=40,
            ))
        return profiles

    async def _get_salute_token(self, profile: STTProviderProfile) -> str:
        now = time.monotonic()
        if self._salute_token and now < self._salute_token_exp - 30.0:
            return self._salute_token

        auth_key = (profile.api_key or self.salute_auth_key or os.getenv("SALUTE_SPEECH_AUTH_KEY", "")).strip()
        if not auth_key:
            raise RuntimeError("SaluteSpeech authorization key is not configured")

        ca_bundle = os.getenv("SALUTE_CA_BUNDLE", "").strip()
        verify: Any = ca_bundle if ca_bundle else True
        headers = {
            "Authorization": f"Basic {auth_key}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        async with self._build_client(connect_timeout=profile.connect_timeout, total_timeout=profile.timeout, verify=verify) as client:
            resp = await client.post(
                SALUTE_OAUTH_URL,
                headers=headers,
                data={"scope": profile.salute_scope or "SALUTE_SPEECH_PERS"},
            )
            resp.raise_for_status()
            payload = resp.json()
            tok = str(payload.get("access_token") or "").strip()
            if not tok:
                raise RuntimeError("SaluteSpeech OAuth response missing access_token")
            expires_at = payload.get("expires_at")
            ttl = 29 * 60.0
            if isinstance(expires_at, (int, float)) and expires_at > 1_000_000_000:
                # expires_at may be ms or seconds epoch
                exp_sec = float(expires_at) / 1000.0 if expires_at > 1e12 else float(expires_at)
                ttl = max(60.0, min(29 * 60.0, exp_sec - time.time()))
            self._salute_token = tok
            self._salute_token_exp = now + ttl
            return tok

    async def _call_salute(self, profile: STTProviderProfile, audio_bytes: bytes, filename: str, language: str) -> Dict[str, Any]:
        token = await self._get_salute_token(profile)
        ca_bundle = os.getenv("SALUTE_CA_BUNDLE", "").strip()
        verify: Any = ca_bundle if ca_bundle else True
        url = (profile.endpoint_url or SALUTE_RECOGNIZE_URL).strip()
        # Note: if WAV is uploaded with 44-byte RIFF header and SmartSpeech wants raw PCM or WAV,
        # SmartSpeech accepts audio/x-pcm;bit=16;rate=16000 (skipping 44-byte WAV header) or OGG/Opus.
        payload_bytes = audio_bytes
        ctype = _content_type_for_audio(filename)
        if filename.lower().endswith(".wav") and len(audio_bytes) > 44 and audio_bytes[:4] == b"RIFF":
            payload_bytes = audio_bytes[44:]
            ctype = "audio/x-pcm;bit=16;rate=16000"

        params = {"language": "ru-RU" if language.lower().startswith("ru") else language}
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": ctype,
        }
        async with self._build_client(connect_timeout=profile.connect_timeout, total_timeout=profile.timeout, verify=verify) as client:
            resp = await client.post(url, params=params, headers=headers, content=payload_bytes)
            resp.raise_for_status()
            data = resp.json()
        res_field = data.get("result")
        if isinstance(res_field, list):
            text = " ".join(str(x).strip() for x in res_field if str(x).strip()).strip()
        else:
            text = str(res_field or data.get("text") or "").strip()
        return {
            "text": text,
            "language": language,
            "backend": "salute",
            "tier": profile.id,
            "model": profile.model or "salute-speech",
        }

    async def _call_openai_http(self, profile: STTProviderProfile, audio_bytes: bytes, filename: str, language: str) -> Dict[str, Any]:
        headers: Dict[str, str] = {}
        if profile.api_key:
            headers["Authorization"] = f"Bearer {profile.api_key}"
        files = {"file": (filename, audio_bytes, "audio/wav")}
        data = {"model": profile.model or "gigaam-v2", "language": language}
        async with self._build_client(connect_timeout=profile.connect_timeout, total_timeout=profile.timeout) as client:
            resp = await client.post(profile.endpoint_url, headers=headers, files=files, data=data)
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "json" in ctype:
                body = resp.json()
                text = str(body.get("text") or "").strip()
                lang = str(body.get("language") or language)
            else:
                try:
                    body = resp.json()
                    text = str(body.get("text") or "").strip()
                    lang = str(body.get("language") or language)
                except Exception:
                    text = resp.text.strip()
                    lang = language
        return {
            "text": text,
            "language": lang,
            "backend": "http",
            "tier": profile.id,
            "model": profile.model,
        }

    async def transcribe(self, audio_bytes: bytes, filename: str, language: str) -> Dict[str, Any]:
        profiles = self._effective_profiles()
        if not profiles:
            raise RuntimeError("no_stt_providers")

        errors: List[str] = []
        for profile in profiles:
            t0 = time.perf_counter()
            try:
                if profile.kind == "salute":
                    res = await self._call_salute(profile, audio_bytes, filename, language)
                elif profile.kind == "openai_http":
                    if not profile.endpoint_url:
                        continue
                    res = await self._call_openai_http(profile, audio_bytes, filename, language)
                elif profile.kind == "faster_whisper":
                    if not self._faster_whisper_fn or not (self._has_faster_whisper_fn and self._has_faster_whisper_fn()):
                        continue
                    res = await self._faster_whisper_fn(audio_bytes, language)
                    res["tier"] = profile.id
                else:
                    continue

                res["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                if errors:
                    res["fallbacks_tried"] = errors
                return res
            except Exception as exc:
                err_msg = f"{profile.id}:{type(exc).__name__}"
                errors.append(err_msg)
                logger.warning("STT tier %s failed (%s), falling back...", profile.id, exc)
                continue

        raise RuntimeError("; ".join(errors) if errors else "all_stt_tiers_failed")

    async def probe_tiers(self) -> List[Dict[str, Any]]:
        statuses: List[Dict[str, Any]] = []
        for p in sorted(self._profiles, key=lambda x: x.priority):
            available = False
            if not p.enabled:
                available = False
            elif p.kind == "salute":
                available = bool((p.api_key or self.salute_auth_key or os.getenv("SALUTE_SPEECH_AUTH_KEY", "")).strip())
            elif p.kind == "faster_whisper":
                available = bool(self._has_faster_whisper_fn and self._has_faster_whisper_fn())
            elif p.kind == "openai_http" and p.endpoint_url:
                parsed = urlsplit(p.endpoint_url)
                probe_url = f"{parsed.scheme}://{parsed.netloc}/v1/health" if parsed.scheme and parsed.netloc else p.endpoint_url
                try:
                    async with self._build_client(connect_timeout=1.0, total_timeout=1.5) as client:
                        r = await client.get(probe_url)
                        available = r.status_code < 500
                except Exception:
                    available = False
            statuses.append({
                "id": p.id,
                "name": p.name,
                "kind": p.kind,
                "model": p.model,
                "enabled": p.enabled,
                "priority": p.priority,
                "available": available,
            })
        return statuses
