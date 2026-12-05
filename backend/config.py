import os
from pathlib import Path
from typing import Optional, List, Dict, Any
import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# Корневая папка проекта и бэкенда
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

# Загрузка .env из backend/.env или корня
load_dotenv(BACKEND_DIR / ".env")
load_dotenv(PROJECT_ROOT / ".env")


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 23333
    debug: bool = True


class CLIProxyConfig(BaseModel):
    base_url: str = "http://192.168.0.40:8317/v1"
    api_key: str = ""
    primary_model: str = "deepseek-v4.1-flash-1017-kinetic"
    vision_model: str = "deepseek-v4.1-flash-1017-kinetic"
    vision_fallback_model: str = ""
    reasoning_model: str = "deepseek-v4-pro"
    fallback_model: str = "deepseek-v4.1-flash"
    timeout_seconds: int = 60


class KineticConfig(BaseModel):
    base_url: str = "https://api.kineticrouter.com/v1"
    api_key: str = ""
    primary_model: str = "deepseek-v4.1-flash-1017"
    fallback_model: str = "deepseek-v4.1-flash"
    reasoning_model: str = "deepseek-v4-pro"
    timeout_seconds: int = 60


class OpenRouterConfig(BaseModel):
    api_key: str = ""
    base_url: str = "https://openrouter.ai/api/v1"
    primary_model: str = "deepseek/deepseek-v4-flash"
    vision_model: str = "qwen/qwen3.8-flash"
    vision_fallback_model: str = "nvidia/nemotron-3.5-super-vl:free"
    reasoning_model: str = "google/gemini-3.7-flash"
    free_fallback_model: str = "nvidia/nemotron-3.5-lightning:free"
    timeout_seconds: int = 60


class LMStudioConfig(BaseModel):
    base_url: str = "http://127.0.0.1:1234/v1"
    api_key: str = "lm-studio"
    local_model: str = "Qwen/Qwen3.8-27B"
    timeout_seconds: int = 90


class LLMConfig(BaseModel):
    default_provider: str = "cliproxy"
    cliproxy: CLIProxyConfig = Field(default_factory=CLIProxyConfig)
    kinetic: KineticConfig = Field(default_factory=KineticConfig)
    openrouter: OpenRouterConfig = Field(default_factory=OpenRouterConfig)
    lmstudio: LMStudioConfig = Field(default_factory=LMStudioConfig)


class MemoryConfig(BaseModel):
    sqlite_db_path: str = "backend/data/memory.db"
    diary_export_dir: str = "memory_diary"
    vector_backend: str = "sqlite_fts5"
    core_memory_max_tokens: int = 500

    def get_resolved_db_path(self) -> Path:
        p = Path(self.sqlite_db_path)
        if p.is_absolute():
            return p
        return PROJECT_ROOT / p

    def get_resolved_diary_dir(self) -> Path:
        p = Path(self.diary_export_dir)
        if p.is_absolute():
            return p
        return PROJECT_ROOT / p


class VoiceConfig(BaseModel):
    fish_audio_url: str = "http://192.168.0.9:7865/v1/tts"
    fallback_tts_url: Optional[str] = "http://192.168.0.40:7865/v1/tts"
    reference_id: Optional[str] = "monika"
    silent_mode: bool = False
    prefetch_mode: str = "first_then_bg"  # first_then_bg | all_blocking | off
    max_cache_entries: int = 32
    stt_url: Optional[str] = None
    stt_api_key: Optional[str] = None
    stt_model: str = "whisper-1"
    salute_auth_key: Optional[str] = None
    salute_scope: str = "SALUTE_SPEECH_PERS"
    stt_pc_url: Optional[str] = "http://192.168.0.9:7870/v1/audio/transcriptions"
    stt_server_url: Optional[str] = "http://192.168.0.40:7870/v1/audio/transcriptions"
    stt_connect_timeout: float = 2.5
    stt_timeout_seconds: float = 20.0
    stt_providers_file: Optional[str] = "backend/data/stt_providers.json"
    wake_word_default: str = "моника"
    voiceprint_threshold: float = 0.65
    state_file: Optional[str] = "backend/data/voice_state.json"
    timeout_seconds: float = 60.0


class PerceptionConfig(BaseModel):
    enabled: bool = True
    source_mode: str = "client"  # client = gaming PC; server only for explicit diagnostics
    stale_seconds: int = 120
    # Как часто опрашивать окно/нагрузку (без скриншотов).
    heartbeat_seconds: int = 20
    # Сколько дней хранить сэмплы телеметрии.
    keep_days: int = 7
    game_vision_interval_seconds: int = 240
    work_vision_interval_seconds: int = 900
    app_session_duration_minutes: int = 10
    session_grace_seconds: int = 300
    session_min_persist_minutes: int = 10
    vision_proactive_cooldown_seconds: int = 900
    vision_state_file: str = "backend/data/vision_state.json"
    vision_storage_dir: str = "backend/data/vision_frames"
    vision_save_frames: bool = False
    vision_storage_max_mb: int = 250
    privacy_mode_default: bool = False
    # Скриншоты и computer-use отключены по умолчанию (opt-in Vision — только при allow_screenshots=True).
    allow_computer_use: bool = False
    allow_screenshots: bool = False
    vision_max_bytes: int = 2_000_000
    vision_rotate_models: bool = False


class AutonomyConfig(BaseModel):
    idle_enabled: bool = True
    idle_interval_seconds: float = 1800.0
    min_idle_seconds: float = 1800.0
    telegram_enabled: bool = True
    telegram_poll_timeout: int = 25
    reminder_check_interval_seconds: float = 60.0


class SecurityConfig(BaseModel):
    profile: str = "SAFE"
    audit_log_path: str = "backend/data/audit.log"
    action_log_path: str = "backend/data/actions.log"
    allowed_workspaces: List[str] = Field(default_factory=lambda: ["workspace", "memory_diary"])

    def get_resolved_audit_log(self) -> Path:
        p = Path(self.audit_log_path)
        if p.is_absolute():
            return p
        return PROJECT_ROOT / p

    def get_resolved_action_log(self) -> Path:
        p = Path(self.action_log_path)
        if p.is_absolute():
            return p
        return PROJECT_ROOT / p


class SmartHomeConfig(BaseModel):
    enabled: bool = False
    ha_url: str = "http://192.168.0.40:8123"
    ha_token: str = ""
    default_policy: str = "allow_all"  # allow_all | allowlist
    protected_domains: List[str] = Field(
        default_factory=lambda: ["lock", "alarm_control_panel", "siren"]
    )
    allow_cameras: bool = False
    ws_enabled: bool = True
    proactive_events_enabled: bool = True
    proactive_cooldown_seconds: int = 1800
    state_cache_ttl_seconds: int = 30
    timeout_seconds: float = 10.0
    state_file: str = "backend/data/smarthome_state.json"


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    perception: PerceptionConfig = Field(default_factory=PerceptionConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    smarthome: SmartHomeConfig = Field(default_factory=SmartHomeConfig)


def load_config(config_path: Optional[str] = None) -> AppConfig:
    """Загружает конфигурацию из YAML файла с наложением переменных окружения."""
    path = Path(config_path) if config_path else BACKEND_DIR / "config.yaml"
    data: Dict[str, Any] = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

    config = AppConfig(**data)

    # Заполнение ключей CLIProxy, KineticRouter и OpenRouter из окружения
    env_cliproxy_key = os.getenv("CLIPROXY_API_KEY")
    if env_cliproxy_key:
        config.llm.cliproxy.api_key = env_cliproxy_key
    elif not config.llm.cliproxy.api_key:
        config.llm.cliproxy.api_key = "local-cliproxy"

    env_kinetic_key = os.getenv("KINETIC_API_KEY")
    if env_kinetic_key and not config.llm.kinetic.api_key:
        config.llm.kinetic.api_key = env_kinetic_key

    env_openrouter_key = os.getenv("OPENROUTER_API_KEY")
    if env_openrouter_key and not config.llm.openrouter.api_key:
        config.llm.openrouter.api_key = env_openrouter_key

    # Поддержка URL и параметров озвучки/STT из переменных окружения
    env_fish_audio = os.getenv("FISH_AUDIO_URL")
    if env_fish_audio:
        config.voice.fish_audio_url = env_fish_audio
    env_ref_id = os.getenv("FISH_AUDIO_REFERENCE_ID")
    if env_ref_id:
        config.voice.reference_id = env_ref_id
    env_silent = os.getenv("MONIKA_VOICE_SILENT_MODE")
    if env_silent is not None and env_silent.strip() != "":
        config.voice.silent_mode = env_silent.strip().lower() in ("1", "true", "yes", "on")
    env_prefetch = os.getenv("MONIKA_TTS_PREFETCH_MODE")
    if env_prefetch and env_prefetch.strip().lower() in ("first_then_bg", "all_blocking", "off"):
        config.voice.prefetch_mode = env_prefetch.strip().lower()
    env_stt_url = os.getenv("MONIKA_STT_URL")
    if env_stt_url:
        config.voice.stt_url = env_stt_url
    env_stt_key = os.getenv("MONIKA_STT_API_KEY")
    if env_stt_key:
        config.voice.stt_api_key = env_stt_key
    env_stt_model = os.getenv("MONIKA_STT_MODEL")
    if env_stt_model:
        config.voice.stt_model = env_stt_model

    # Opt-in Vision & Autonomy env overrides
    env_screenshots = os.getenv("MONIKA_ALLOW_SCREENSHOTS")
    if env_screenshots is not None and env_screenshots.strip() != "":
        config.perception.allow_screenshots = env_screenshots.strip().lower() in ("1", "true", "yes", "on")
    env_vision_model = os.getenv("MONIKA_VISION_MODEL")
    if env_vision_model and env_vision_model.strip():
        config.llm.cliproxy.vision_model = env_vision_model.strip()
    env_vision_fallback = os.getenv("MONIKA_VISION_FALLBACK_MODEL")
    if env_vision_fallback and env_vision_fallback.strip():
        config.llm.cliproxy.vision_fallback_model = env_vision_fallback.strip()
    env_save_frames = os.getenv("MONIKA_VISION_SAVE_FRAMES")
    if env_save_frames is not None and env_save_frames.strip() != "":
        config.perception.vision_save_frames = env_save_frames.strip().lower() in ("1", "true", "yes", "on")
    env_storage_mb = os.getenv("MONIKA_VISION_STORAGE_MAX_MB")
    if env_storage_mb and env_storage_mb.strip().isdigit():
        config.perception.vision_storage_max_mb = max(10, int(env_storage_mb.strip()))
    env_privacy = os.getenv("MONIKA_PRIVACY_MODE")
    if env_privacy is not None and env_privacy.strip() != "":
        config.perception.privacy_mode_default = env_privacy.strip().lower() in ("1", "true", "yes", "on")
    env_idle = os.getenv("MONIKA_IDLE_ENABLED")
    if env_idle is not None and env_idle.strip() != "":
        config.autonomy.idle_enabled = env_idle.strip().lower() in ("1", "true", "yes", "on")

    # Smart Home (Home Assistant) env overrides
    env_ha_url = os.getenv("MONIKA_HA_URL")
    if env_ha_url and env_ha_url.strip():
        config.smarthome.ha_url = env_ha_url.strip().rstrip("/")
    env_ha_token = os.getenv("MONIKA_HA_TOKEN")
    if env_ha_token and env_ha_token.strip():
        config.smarthome.ha_token = env_ha_token.strip()
        config.smarthome.enabled = True
    env_ha_enabled = os.getenv("MONIKA_HA_ENABLED")
    if env_ha_enabled is not None and env_ha_enabled.strip() != "":
        config.smarthome.enabled = env_ha_enabled.strip().lower() in ("1", "true", "yes", "on")
    env_ha_cams = os.getenv("MONIKA_HA_ALLOW_CAMERAS")
    if env_ha_cams is not None and env_ha_cams.strip() != "":
        config.smarthome.allow_cameras = env_ha_cams.strip().lower() in ("1", "true", "yes", "on")

    # Переопределение путей: нужно для контейнера и для проверок на временной БД,
    # чтобы тесты и smoke-запуски не трогали рабочую память.
    env_db_path = os.getenv("MONIKA_MEMORY_DB")
    if env_db_path:
        config.memory.sqlite_db_path = env_db_path
    env_diary_dir = os.getenv("MONIKA_DIARY_DIR")
    if env_diary_dir:
        config.memory.diary_export_dir = env_diary_dir
    env_profile = os.getenv("MONIKA_SECURITY_PROFILE")
    if env_profile:
        config.security.profile = env_profile
    env_action_log = os.getenv("MONIKA_ACTION_LOG_PATH")
    if env_action_log:
        config.security.action_log_path = env_action_log

    # Создание директорий базы данных и логов при необходимости
    db_file = config.memory.get_resolved_db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    diary_dir = config.memory.get_resolved_diary_dir()
    diary_dir.mkdir(parents=True, exist_ok=True)

    audit_file = config.security.get_resolved_audit_log()
    audit_file.parent.mkdir(parents=True, exist_ok=True)

    action_file = config.security.get_resolved_action_log()
    action_file.parent.mkdir(parents=True, exist_ok=True)

    return config


config = load_config()
