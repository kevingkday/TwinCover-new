-- TwinCover Cloudflare D1 Migration Schema
-- Compatible with Cloudflare D1 (SQLite serverless) & local SQLite

-- 1. Users Table
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    hashed_password TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    agency_name TEXT NOT NULL DEFAULT 'TwinCover Commercial Advisors',
    intake_alias TEXT UNIQUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_intake_alias ON users(intake_alias);

-- 2. Clients Table (Broker Tenant Scoped)
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    account_number TEXT NOT NULL,
    primary_contact TEXT,
    email TEXT,
    phone TEXT,
    address TEXT,
    website TEXT,
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_clients_user_id ON clients(user_id);
CREATE INDEX IF NOT EXISTS idx_clients_name ON clients(name);
CREATE INDEX IF NOT EXISTS idx_clients_account_number ON clients(account_number);

-- 3. Policies Table
CREATE TABLE IF NOT EXISTS policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    document_type TEXT NOT NULL DEFAULT 'policy',
    classification_confidence TEXT,
    classification_engine TEXT,
    raw_text TEXT,
    status TEXT NOT NULL DEFAULT 'uploaded',
    uploaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_policies_client_id ON policies(client_id);

-- 4. Extracted Policy Schedule Fields Table
CREATE TABLE IF NOT EXISTS extracted_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL UNIQUE REFERENCES policies(id) ON DELETE CASCADE,
    insured_name TEXT,
    policy_number TEXT,
    insurer TEXT,
    effective_date TEXT,
    expiry_date TEXT,
    cgl_limit TEXT,
    property_limit TEXT,
    cyber_limit TEXT,
    cyber_deductible TEXT,
    total_premium TEXT,
    raw_json TEXT,
    verified BOOLEAN NOT NULL DEFAULT 0,
    verified_at TIMESTAMP,
    verified_by_user_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_extracted_fields_policy_id ON extracted_fields(policy_id);

-- 5. Letter Templates Table
CREATE TABLE IF NOT EXISTS letter_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    description TEXT,
    category TEXT NOT NULL DEFAULT 'Renewal',
    content TEXT NOT NULL,
    is_system BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_letter_templates_user_id ON letter_templates(user_id);
CREATE INDEX IF NOT EXISTS idx_letter_templates_category ON letter_templates(category);

-- 6. Generated Letters Table
CREATE TABLE IF NOT EXISTS generated_letters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    policy_id INTEGER REFERENCES policies(id) ON DELETE SET NULL,
    template_id INTEGER REFERENCES letter_templates(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_generated_letters_client_id ON generated_letters(client_id);
CREATE INDEX IF NOT EXISTS idx_generated_letters_policy_id ON generated_letters(policy_id);

-- 7. Submissions Table (Pre-Bind Field-to-Underwriter Deal Pipeline)
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    broker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    specialty_line TEXT NOT NULL DEFAULT 'general_commercial',
    status TEXT NOT NULL DEFAULT 'field_capture',
    structured_risk_profile TEXT,
    underwriter_narrative TEXT,
    missing_info_checklist TEXT,
    client_followup_draft TEXT,
    verified_at TIMESTAMP,
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_submissions_client_id ON submissions(client_id);
CREATE INDEX IF NOT EXISTS idx_submissions_broker_id ON submissions(broker_id);
CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status);
CREATE INDEX IF NOT EXISTS idx_submissions_specialty_line ON submissions(specialty_line);

-- 8. Evidence Artifacts Table (Immutable E&O Raw Evidence Vault)
CREATE TABLE IF NOT EXISTS evidence_artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    broker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    artifact_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    raw_text_or_transcript TEXT,
    captured_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    metadata_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_evidence_artifacts_submission_id ON evidence_artifacts(submission_id);
CREATE INDEX IF NOT EXISTS idx_evidence_artifacts_client_id ON evidence_artifacts(client_id);
CREATE INDEX IF NOT EXISTS idx_evidence_artifacts_broker_id ON evidence_artifacts(broker_id);
CREATE INDEX IF NOT EXISTS idx_evidence_artifacts_type ON evidence_artifacts(artifact_type);

-- 9. Market Placements Table (Carrier Placement Matrix)
CREATE TABLE IF NOT EXISTS market_placements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    broker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    carrier_name TEXT NOT NULL,
    target_line TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'drafted',
    quoted_premium TEXT,
    quote_summary_json TEXT,
    notes TEXT,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_market_placements_submission_id ON market_placements(submission_id);
CREATE INDEX IF NOT EXISTS idx_market_placements_client_id ON market_placements(client_id);
CREATE INDEX IF NOT EXISTS idx_market_placements_broker_id ON market_placements(broker_id);

-- 10. Submission Jobs Table (Asynchronous Background Job Queue)
CREATE TABLE IF NOT EXISTS submission_jobs (
    id TEXT PRIMARY KEY,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    broker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL DEFAULT 'capture_ingestion',
    status TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER NOT NULL DEFAULT 0,
    current_step TEXT NOT NULL DEFAULT 'Processing Capture',
    payload_json TEXT,
    result_json TEXT,
    error_message TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_submission_jobs_submission_id ON submission_jobs(submission_id);
CREATE INDEX IF NOT EXISTS idx_submission_jobs_broker_id ON submission_jobs(broker_id);
CREATE INDEX IF NOT EXISTS idx_submission_jobs_status ON submission_jobs(status);

-- 11. Inbound Emails Table (Universal Forward & BCC Email Intake)
CREATE TABLE IF NOT EXISTS inbound_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    submission_id INTEGER REFERENCES submissions(id) ON DELETE SET NULL,
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    message_id TEXT NOT NULL UNIQUE,
    in_reply_to TEXT,
    from_address TEXT NOT NULL,
    from_name TEXT,
    to_addresses_json TEXT,
    cc_addresses_json TEXT,
    subject TEXT NOT NULL DEFAULT '',
    body_text TEXT,
    cleaned_body_text TEXT,
    attachments_meta_json TEXT,
    match_status TEXT NOT NULL DEFAULT 'needs_review',
    match_reason TEXT,
    match_confidence REAL,
    received_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_inbound_emails_user_id ON inbound_emails(user_id);
CREATE INDEX IF NOT EXISTS idx_inbound_emails_submission_id ON inbound_emails(submission_id);
CREATE INDEX IF NOT EXISTS idx_inbound_emails_message_id ON inbound_emails(message_id);
CREATE INDEX IF NOT EXISTS idx_inbound_emails_in_reply_to ON inbound_emails(in_reply_to);
CREATE INDEX IF NOT EXISTS idx_inbound_emails_match_status ON inbound_emails(match_status);

-- 12. Edge Intake Queue Table (Cloudflare Email Worker 24/7 Offline Buffer)
CREATE TABLE IF NOT EXISTS edge_intake_queue (
    id TEXT PRIMARY KEY,
    intake_alias TEXT NOT NULL,
    deal_submission_id INTEGER,
    message_id TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    attachments_r2_json TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    error_message TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    acked_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_edge_intake_queue_status ON edge_intake_queue(status);
CREATE INDEX IF NOT EXISTS idx_edge_intake_queue_created_at ON edge_intake_queue(created_at);

-- 13. Signature Requests Table (Native Sovereign Renewal Fill & Sign)
CREATE TABLE IF NOT EXISTS signature_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    broker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    signer_name TEXT,
    signer_email TEXT,
    signer_position TEXT,
    broker_note TEXT,
    blank_pdf_path TEXT NOT NULL,
    blank_pdf_filename TEXT NOT NULL,
    prior_pdf_path TEXT,
    fields_schema_json TEXT NOT NULL DEFAULT '[]',
    filled_values_json TEXT,
    legal_notice_text TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    signed_pdf_path TEXT,
    signed_artifact_id INTEGER,
    signed_sha256 TEXT,
    signer_ip TEXT,
    signer_user_agent TEXT,
    viewed_at TIMESTAMP,
    signed_at TIMESTAMP,
    expires_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_signature_requests_token ON signature_requests(token);
CREATE INDEX IF NOT EXISTS idx_signature_requests_submission_id ON signature_requests(submission_id);
CREATE INDEX IF NOT EXISTS idx_signature_requests_broker_id ON signature_requests(broker_id);
CREATE INDEX IF NOT EXISTS idx_signature_requests_status ON signature_requests(status);

-- 14. Carrier Form Templates Library (Reusable Fillable Carrier PDFs)
CREATE TABLE IF NOT EXISTS carrier_form_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    carrier_name TEXT,
    specialty_line TEXT NOT NULL DEFAULT 'general_commercial',
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    fields_schema_json TEXT NOT NULL DEFAULT '[]',
    legal_notice_text TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_carrier_form_templates_user_id ON carrier_form_templates(user_id);
