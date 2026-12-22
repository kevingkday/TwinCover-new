import os
from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "TwinCover"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api"

    # Database
    DATABASE_URL: str = "sqlite:///./twincover.db"

    # Security
    SECRET_KEY: str = "twincover-production-secret-key-super-secure-change-in-prod-2026"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # Google OAuth
    GOOGLE_CLIENT_ID: Optional[str] = None
    GOOGLE_CLIENT_SECRET: Optional[str] = None

    # External AI & Extraction Services (100% Local Sovereign Node)
    # Consolidated onto single multimodal model (qwen2.5vl:7b) to prevent VRAM model-swapping on 16GB RTX 5080
    EXTRACTOR_URL: str = "http://127.0.0.1:5005/process"
    EXTRACTOR_TOKEN: str = "micronode-secret-key"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    LLM_MODEL: str = "qwen2.5vl:7b"
    VISION_MODEL: str = "qwen2.5vl:7b"
    EMBED_MODEL: str = "nomic-embed-text"

    # High-Precision Frontier LLM for E&O-Critical Multi-Page Proposal Extraction (OpenAI GPT-6.3 Astra)
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_PROPOSAL_MODEL: str = "gpt-6.3-astra"
    OPENAI_REASONING_EFFORT: str = "high"

    # Independent "Agent 2" Side-by-Side E&O Proposal Auditor & Single-Pass Auto-Repair
    PROPOSAL_AUDIT_ENABLED: bool = True
    OPENAI_AUDIT_MODEL: str = ""  # Defaults to OPENAI_PROPOSAL_MODEL when blank
    OPENAI_AUDIT_REASONING_EFFORT: str = "medium"
    PROPOSAL_AUDIT_MAX_REPAIR_PASSES: int = 1

    # Local Audio Transcription (faster-whisper)
    WHISPER_MODEL: str = "large-v3-turbo"
    WHISPER_DEVICE: str = "auto"
    WHISPER_COMPUTE_TYPE: str = "int8"

    # Cloudflare Zero Trust Access (Service Token for remote/tunneled Ollama & Extractor)
    CF_ACCESS_CLIENT_ID: Optional[str] = None
    CF_ACCESS_CLIENT_SECRET: Optional[str] = None

    # ChromaDB & Upload Storage
    CHROMA_PERSIST_DIRECTORY: str = "./chroma_data"
    UPLOAD_DIR: str = "./uploads"
    EVIDENCE_VAULT_DIR: str = "./uploads/evidence_vault"
    INTAKE_STAGING_DIR: str = "./uploads/intake_staging"

    # Universal Email Intake (Cloudflare Email Worker -> Sovereign Node)
    INTAKE_EMAIL_DOMAIN: str = "twincover.com"
    INTAKE_WEBHOOK_SECRET: str = "twincover-intake-webhook-secret-change-in-prod-2026"
    EDGE_INTAKE_QUEUE_URL: Optional[str] = None

    # Optional SignuDoc Integration (Self-Hosted MIT E-Signature Handoff)
    SIGNUDOC_API_URL: Optional[str] = None
    SIGNUDOC_API_KEY: Optional[str] = None
    SIGNUDOC_WEBHOOK_SECRET: Optional[str] = None

    # Outbound Broker Email Notifications (e.g., when a client signs a Renewal / SOV PDF)
    PUBLIC_APP_URL: str = "https://twincover.com"
    NOTIFY_BROKER_ON_SIGN: bool = True
    NOTIFICATION_FROM_EMAIL: Optional[str] = None
    SENDGRID_API_KEY: Optional[str] = None
    RESEND_API_KEY: Optional[str] = None
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_USE_TLS: bool = True

    # CORS
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:3000",
        "*"
    ]

    model_config = SettingsConfigDict(
        env_file=(
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env")),
            ".env",
        ),
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()

# Ensure directories exist
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
os.makedirs(settings.EVIDENCE_VAULT_DIR, exist_ok=True)
os.makedirs(settings.INTAKE_STAGING_DIR, exist_ok=True)
os.makedirs(settings.CHROMA_PERSIST_DIRECTORY, exist_ok=True)
