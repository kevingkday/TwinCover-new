import json
from datetime import datetime
from typing import Optional, List, Dict, Any, Union
from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator, model_validator

from app.core.config import settings


# ==========================================
# Auth & User Schemas
# ==========================================

class UserBase(BaseModel):
    email: EmailStr
    full_name: str = ""
    agency_name: str = "TwinCover Commercial Advisors"


class UserCreate(UserBase):
    password: str = Field(..., min_length=6)


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=1, max_length=255)
    agency_name: Optional[str] = Field(None, min_length=1, max_length=255)

    @field_validator("full_name", "agency_name")
    @classmethod
    def strip_non_empty(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Value cannot be blank")
        return cleaned


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class GoogleAuthRequest(BaseModel):
    credential: str
    agency_name: Optional[str] = None


class UserResponse(UserBase):
    id: int
    intake_alias: Optional[str] = None
    intake_email: Optional[str] = None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_intake_email(self):
        if not self.intake_email and self.intake_alias:
            self.intake_email = f"{self.intake_alias}@{settings.INTAKE_EMAIL_DOMAIN}"
        return self


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class TokenData(BaseModel):
    email: Optional[str] = None
    user_id: Optional[int] = None


# ==========================================
# Client Schemas
# ==========================================

class ClientBase(BaseModel):
    name: str
    account_number: Optional[str] = None
    primary_contact: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    website: Optional[str] = None
    notes: Optional[str] = None
    status: str = "active"

    @field_validator("email", mode="before")
    @classmethod
    def empty_email_to_none(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v


class ClientCreate(ClientBase):
    pass


class ClientUpdate(BaseModel):
    name: Optional[str] = None
    account_number: Optional[str] = None
    primary_contact: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    website: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None

    @field_validator("email", mode="before")
    @classmethod
    def empty_email_to_none(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v


class ClientResponse(ClientBase):
    id: int
    user_id: int
    created_at: datetime
    updated_at: datetime
    policy_count: int = 0
    verified_policy_count: int = 0
    submission_count: int = 0

    model_config = ConfigDict(from_attributes=True)


# ==========================================
# Extracted Fields Schemas
# ==========================================

class CoverageItem(BaseModel):
    name: str
    limit: Optional[str] = None
    deductible: Optional[str] = None
    notes: Optional[str] = None


class ExtractedFieldsBase(BaseModel):
    insured_name: Optional[str] = None
    policy_number: Optional[str] = None
    insurer: Optional[str] = None
    effective_date: Optional[str] = None
    expiry_date: Optional[str] = None
    cgl_limit: Optional[str] = None
    property_limit: Optional[str] = None
    cyber_limit: Optional[str] = None
    cyber_deductible: Optional[str] = None
    total_premium: Optional[str] = None
    coverages: Optional[List[CoverageItem]] = None

    @field_validator("coverages", mode="before")
    @classmethod
    def parse_coverages(cls, v):
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                return []
        return v


class ExtractedFieldsUpdate(ExtractedFieldsBase):
    verified: bool = True


class ExtractedFieldsResponse(ExtractedFieldsBase):
    id: int
    policy_id: int
    raw_json: Optional[str] = None
    verified: bool = False
    verified_at: Optional[datetime] = None
    verified_by_user_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


# ==========================================
# Policy & Document Classification Schemas
# ==========================================

class DocumentClassificationResponse(BaseModel):
    filename: str
    document_type: str
    document_type_label: str
    confidence: float
    probabilities: Dict[str, float]
    is_insurance_document: float
    has_coverage_schedule: float
    total_pages: int = 1
    summary_reason: str
    engine: str


class PolicyResponse(BaseModel):
    id: int
    client_id: int
    filename: str
    file_size: int
    document_type: str = "policy"
    classification_confidence: Optional[str] = None
    classification_engine: Optional[str] = None
    status: str
    uploaded_at: datetime
    extracted_fields: Optional[ExtractedFieldsResponse] = None

    model_config = ConfigDict(from_attributes=True)


class PolicyDetailResponse(PolicyResponse):
    raw_text: Optional[str] = None


# ==========================================
# Letter Template & Generation Schemas
# ==========================================

class LetterTemplateBase(BaseModel):
    name: str
    description: Optional[str] = None
    category: str = "Renewal"
    content: str
    template_type: str = "markdown"
    original_filename: Optional[str] = None


class LetterTemplateCreate(LetterTemplateBase):
    pass


class LetterTemplateUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    content: Optional[str] = None
    template_type: Optional[str] = None
    original_filename: Optional[str] = None


class LetterTemplateResponse(LetterTemplateBase):
    id: int
    user_id: Optional[int] = None
    is_system: bool = False
    template_type: str = "markdown"
    original_filename: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class GenerateLetterRequest(BaseModel):
    client_id: int
    policy_id: int
    template_id: int
    custom_instructions: Optional[str] = None
    use_llm_polish: bool = True


class GeneratedLetterResponse(BaseModel):
    id: int
    client_id: int
    policy_id: Optional[int] = None
    template_id: Optional[int] = None
    title: str
    content: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ExportDocxRequest(BaseModel):
    title: str
    content: str
    client_name: Optional[str] = None
    policy_number: Optional[str] = None
    template_id: Optional[int] = None
    policy_id: Optional[int] = None


# ==========================================
# RAG Schemas
# ==========================================

class RagSourceChunk(BaseModel):
    policy_id: int
    filename: str
    section_title: Optional[str] = None
    chunk_index: int
    content: str
    score: Optional[float] = None


class RagQueryRequest(BaseModel):
    client_id: int
    query: str
    top_k: int = 4


class RagQueryResponse(BaseModel):
    query: str
    client_id: int
    answer: str
    sources: List[RagSourceChunk] = []
    model_used: str = "local"


# ==========================================
# System Health & Connectivity Schemas
# ==========================================

class ServiceStatus(BaseModel):
    name: str
    url: str
    is_online: bool
    status_message: str


class SystemHealthResponse(BaseModel):
    app_version: str
    database: ServiceStatus
    jev_classifier: Optional[ServiceStatus] = None
    extractor_microservice: ServiceStatus
    ollama_llm: ServiceStatus
    whisper_transcription: Optional[ServiceStatus] = None
    chroma_vector_db: ServiceStatus
    all_operational: bool


# ==========================================
# Phase 1: Pre-Bind Producer Copilot Schemas
# ==========================================

class SourceCitation(BaseModel):
    artifact_id: str
    artifact_type: str  # photo, audio, pdf, spreadsheet, text_note
    reference: str      # e.g., "site_photo_02.jpg", "00:42 - 00:58", "Page 1"
    excerpt: str


class CitedUnderwritingField(BaseModel):
    field_key: str
    label: str
    value: Optional[str] = None
    confidence: float = 0.90
    category: str = "Underwriting Profile"
    citations: List[SourceCitation] = []


class ChecklistSubItem(BaseModel):
    id: str
    label: str
    captured: bool = False
    matched_evidence: Optional[str] = None
    prompt: Optional[str] = None


class MissingInfoItem(BaseModel):
    id: str
    item: str
    severity: str = "required"  # required, recommended
    specialty_line: str = "general_commercial"
    resolved: bool = False
    status: str = "missing"  # missing, partial, complete
    evidence_summary: Optional[str] = None
    photo_prompt: Optional[str] = None
    reason: Optional[str] = None
    sub_items: Optional[List[ChecklistSubItem]] = None


class EvidenceArtifactResponse(BaseModel):
    id: int
    artifact_key: str = ""
    submission_id: int
    client_id: int
    broker_id: int
    artifact_type: str
    file_path: str
    raw_text_or_transcript: Optional[Any] = None
    captured_at: datetime
    metadata_json: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("raw_text_or_transcript", mode="before")
    @classmethod
    def parse_raw_transcript(cls, v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return {"text": v}
        return v

    @field_validator("metadata_json", mode="before")
    @classmethod
    def parse_metadata_json(cls, v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return {}
        return v or {}


class MarketPlacementCreate(BaseModel):
    carrier_name: str
    target_line: str
    status: str = "drafted"
    quoted_premium: Optional[str] = None
    quote_summary_json: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None


class MarketPlacementUpdate(BaseModel):
    carrier_name: Optional[str] = None
    target_line: Optional[str] = None
    status: Optional[str] = None
    quoted_premium: Optional[str] = None
    quote_summary_json: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None


class MarketPlacementResponse(BaseModel):
    id: int
    submission_id: int
    client_id: int
    broker_id: int
    carrier_name: str
    target_line: str
    status: str
    quoted_premium: Optional[str] = None
    quote_summary_json: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("quote_summary_json", mode="before")
    @classmethod
    def parse_quote_summary(cls, v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return {}
        return v or {}


class SubmissionCreate(BaseModel):
    client_id: int
    title: str
    specialty_line: str = "general_commercial"
    status: str = "field_capture"
    initial_note: Optional[str] = None


class SubmissionUpdate(BaseModel):
    title: Optional[str] = None
    specialty_line: Optional[str] = None
    status: Optional[str] = None
    structured_risk_profile: Optional[List[CitedUnderwritingField]] = None
    underwriter_narrative: Optional[str] = None
    missing_info_checklist: Optional[List[MissingInfoItem]] = None
    client_followup_draft: Optional[str] = None
    verified: Optional[bool] = None


class SubmissionJobResponse(BaseModel):
    id: str
    submission_id: int
    client_id: int
    broker_id: int
    job_type: str
    status: str
    progress: int
    current_step: str
    receipt: str = "Processing Capture"
    payload_json: Optional[Dict[str, Any]] = None
    result_json: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("payload_json", "result_json", mode="before")
    @classmethod
    def parse_job_json(cls, v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return {}
        return v


class SubmissionResponse(BaseModel):
    id: int
    client_id: int
    broker_id: int
    client_name: Optional[str] = None
    title: str
    specialty_line: str
    status: str
    structured_risk_profile: List[CitedUnderwritingField] = []
    underwriter_narrative: Optional[str] = None
    missing_info_checklist: List[MissingInfoItem] = []
    client_followup_draft: Optional[str] = None
    verified_at: Optional[datetime] = None
    verified_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    artifact_count: int = 0
    placement_count: int = 0
    intake_email: Optional[str] = None
    deal_intake_email: Optional[str] = None
    evidence_artifacts: List[EvidenceArtifactResponse] = []
    market_placements: List[MarketPlacementResponse] = []
    latest_job: Optional[SubmissionJobResponse] = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("structured_risk_profile", mode="before")
    @classmethod
    def parse_risk_profile(cls, v):
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                return []
        return v or []

    @field_validator("missing_info_checklist", mode="before")
    @classmethod
    def parse_checklist(cls, v):
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                return []
        return v or []


# ==========================================
# Universal Email Intake Schemas
# ==========================================

class IntakeWebhookAttachment(BaseModel):
    filename: str
    content_type: Optional[str] = "application/octet-stream"
    size: int = 0
    content_base64: Optional[str] = None


class IntakeWebhookPayload(BaseModel):
    intake_alias: str
    deal_submission_id: Optional[int] = None
    message_id: str
    in_reply_to: Optional[str] = None
    references: Optional[List[str]] = None
    from_address: str
    from_name: Optional[str] = None
    to_addresses: List[str] = []
    cc_addresses: List[str] = []
    subject: str = ""
    body_text: str = ""
    received_at: Optional[datetime] = None
    attachments: List[IntakeWebhookAttachment] = []


class SuggestedSubmissionItem(BaseModel):
    submission_id: int
    title: str
    client_name: str
    score: float
    reason: str


class InboundEmailUwUpdateItem(BaseModel):
    category: str = "risk_profile"  # "risk_profile" | "checklist"
    field_key: str
    field_label: str
    value: str
    artifact_key: Optional[str] = None
    excerpt: Optional[str] = None


class InboundEmailResponse(BaseModel):
    id: int
    user_id: int
    submission_id: Optional[int] = None
    submission_title: Optional[str] = None
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    message_id: str
    in_reply_to: Optional[str] = None
    from_address: str
    from_name: Optional[str] = None
    to_addresses: List[str] = []
    cc_addresses: List[str] = []
    subject: str
    body_text: Optional[str] = None
    cleaned_body_text: Optional[str] = None
    snippet: str = ""
    attachments_meta: List[Dict[str, Any]] = []
    attachment_count: int = 0
    match_status: str
    match_reason: Optional[str] = None
    match_confidence: Optional[float] = None
    suggested_submission_ids: List[int] = []
    suggested_submissions: List[SuggestedSubmissionItem] = []
    uw_updates: List[InboundEmailUwUpdateItem] = []
    inferred_client_name: Optional[str] = None
    inferred_contact_email: Optional[str] = None
    inferred_contact_name: Optional[str] = None
    received_at: datetime
    created_at: datetime


class IntakeInboxResponse(BaseModel):
    intake_alias: Optional[str] = None
    intake_email: Optional[str] = None
    needs_review_count: int = 0
    needs_review: List[InboundEmailResponse] = []
    auto_filed: List[InboundEmailResponse] = []


class IntakeAssignRequest(BaseModel):
    submission_id: int
    run_sync: bool = False


class IntakeCreateSubmissionRequest(BaseModel):
    client_name: Optional[str] = None
    contact_name: Optional[str] = None
    contact_email: Optional[str] = None
    title: Optional[str] = None
    specialty_line: str = "general_commercial"
    run_sync: bool = False


class DraftEmailReplyRequest(BaseModel):
    instruction: Optional[str] = None
    tone: str = "professional"  # "professional" | "concise" | "warm"
    recipient_override: Optional[str] = None


class DraftEmailReplyResponse(BaseModel):
    to_address: str = ""
    to_name: Optional[str] = None
    cc_address: Optional[str] = None
    subject: str
    body: str
    grounded_sources: List[str] = []
    model_used: str = "local"


# ==========================================
# Native Sovereign Renewal Fill & Sign Schemas
# ==========================================

class SignatureFieldSchema(BaseModel):
    name: str
    label: str
    field_type: str = "text"  # text, textarea, checkbox, radio, dropdown, signature, date
    page: int = 1
    rect: Optional[List[float]] = None
    widget_rects: Optional[Dict[str, Any]] = None
    options: Optional[List[str]] = None
    on_value: Optional[str] = None
    value: Optional[Any] = ""
    prior_value: Optional[Any] = None
    source_hint: Optional[str] = None
    required: bool = False
    requires_confirmation: bool = False
    section: str = "Application Details"


class CarrierFormTemplateResponse(BaseModel):
    id: int
    user_id: int
    carrier_id: Optional[int] = None
    product_id: Optional[int] = None
    name: str
    carrier_name: Optional[str] = None
    specialty_line: str = "general_commercial"
    filename: str
    source_url: Optional[str] = None
    is_shared: bool = False
    field_count: int = 0
    is_acroform: bool = True
    created_at: datetime
    updated_at: datetime


class SaveCompletedPdfRequest(BaseModel):
    values: Dict[str, Any] = {}
    signer_name: Optional[str] = None
    signer_email: Optional[str] = None
    signer_position: Optional[str] = None
    signed_date: Optional[str] = None
    title: Optional[str] = None
    save_to_vault: bool = True


class SignatureRequestUpdate(BaseModel):
    title: Optional[str] = None
    signer_name: Optional[str] = None
    signer_email: Optional[str] = None
    signer_position: Optional[str] = None
    broker_note: Optional[str] = None
    fields: Optional[List[SignatureFieldSchema]] = None
    status: Optional[str] = None  # draft or sent


class SignatureRequestResponse(BaseModel):
    id: int
    token: str
    submission_id: int
    client_id: int
    broker_id: int
    client_name: Optional[str] = None
    title: str
    signer_name: Optional[str] = None
    signer_email: Optional[str] = None
    signer_position: Optional[str] = None
    broker_note: Optional[str] = None
    blank_pdf_filename: str
    has_prior_pdf: bool = False
    is_acroform: bool = True
    fields: List[SignatureFieldSchema] = []
    filled_values: Optional[Dict[str, Any]] = None
    broker_review_flags: List[Dict[str, Any]] = []
    proposal_metadata: Optional[Dict[str, Any]] = None
    proposal_audit: Optional[Dict[str, Any]] = None
    legal_notice_text: Optional[str] = None
    status: str
    sign_path: str
    signed_artifact_id: Optional[int] = None
    signed_sha256: Optional[str] = None
    viewed_at: Optional[datetime] = None
    signed_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PublicSignaturePageResponse(BaseModel):
    token: str
    title: str
    agency_name: str
    broker_name: str
    broker_email: str
    client_name: str
    signer_name: Optional[str] = None
    signer_email: Optional[str] = None
    signer_position: Optional[str] = None
    broker_note: Optional[str] = None
    blank_pdf_filename: str
    fields: List[SignatureFieldSchema] = []
    legal_notice_text: Optional[str] = None
    status: str
    signed_at: Optional[datetime] = None
    signed_sha256: Optional[str] = None
    expires_at: Optional[datetime] = None


class PublicSignatureSubmitRequest(BaseModel):
    values: Dict[str, Any] = {}
    signer_name: str
    signer_position: Optional[str] = None
    signer_email: Optional[str] = None
    signed_date: Optional[str] = None
    signature_data_url: Optional[str] = None
    typed_signature: Optional[str] = None
    consent_accepted: bool = True


# ==========================================
# Carrier Knowledge Base & Market Directory Schemas
# ==========================================

class CarrierUnderwriterContact(BaseModel):
    name: str
    title: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    office: Optional[str] = None
    profile_url: Optional[str] = None


class CarrierWordingResponse(BaseModel):
    id: int
    carrier_id: int
    product_id: Optional[int] = None
    form_code: Optional[str] = None
    title: str
    document_type: str = "wording"
    filename: str
    source_url: Optional[str] = None
    page_count: int = 0
    indexed_in_rag: bool = False
    created_at: datetime
    updated_at: datetime


class CarrierProductSummary(BaseModel):
    id: int
    carrier_id: int
    carrier_name: Optional[str] = None
    slug: str
    name: str
    specialty_line: str = "general_commercial"
    category: Optional[str] = None
    source_url: Optional[str] = None
    overview_text: Optional[str] = None
    target_risks: List[str] = []
    excluded_territories: Optional[str] = None
    submission_emails: List[str] = []
    underwriters: List[CarrierUnderwriterContact] = []
    application_count: int = 0
    wording_count: int = 0
    updated_at: datetime


class CarrierProductDetail(CarrierProductSummary):
    applications: List[CarrierFormTemplateResponse] = []
    wordings: List[CarrierWordingResponse] = []


class CarrierResponse(BaseModel):
    id: int
    slug: str
    name: str
    website: Optional[str] = None
    portal_url: Optional[str] = None
    main_phone: Optional[str] = None
    notes: Optional[str] = None
    product_count: int = 0
    application_count: int = 0
    wording_count: int = 0
    last_synced_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class CarrierCoverageQueryRequest(BaseModel):
    question: str
    carrier_id: Optional[int] = None
    product_id: Optional[int] = None
    top_k: int = 6


class CarrierCoverageCitation(BaseModel):
    wording_id: Optional[int] = None
    product_id: Optional[int] = None
    carrier_name: str
    product_name: Optional[str] = None
    form_code: Optional[str] = None
    title: str
    section_title: Optional[str] = None
    excerpt: str
    score: float = 0.0
    source_url: Optional[str] = None


class CarrierCoverageQueryResponse(BaseModel):
    question: str
    answer: str
    citations: List[CarrierCoverageCitation] = []
    model_used: str = "local"


class GenerateProposalFromQuoteRequest(BaseModel):
    quote_artifact_id: int
    brokerage_fee: float = 0.0
    custom_instructions: Optional[str] = None
    title: Optional[str] = None
    review_only: bool = False
    mode: Optional[str] = None  # "review_draft" | "bind_ready"


class RegenerateProposalPdfRequest(BaseModel):
    named_insured: Optional[str] = None
    policy_term_start: Optional[str] = None
    policy_term_end: Optional[str] = None
    carrier_name: Optional[str] = None
    quote_or_policy_ref: Optional[str] = None
    mode: Optional[str] = None  # "review_draft" | "bind_ready"


class ProposalAuditActionRequest(BaseModel):
    action: str  # "dismiss" | "reopen" | "apply_fixes"
    issue_ids: List[str] = []
    broker_note: Optional[str] = None
    broker_instructions: Optional[str] = None
    per_issue_notes: Optional[Dict[str, str]] = None
