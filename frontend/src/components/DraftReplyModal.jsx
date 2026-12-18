import React, { useState, useEffect } from 'react';
import {
  X,
  Sparkles,
  Copy,
  Check,
  Mail,
  ExternalLink,
  RefreshCw,
  AlertCircle,
} from 'lucide-react';
import { intakeApi, buildGmailComposeUrl, buildMailtoUrl } from '../api/intakeApi';

export default function DraftReplyModal({ target, onClose }) {
  // target = { type: 'email' | 'artifact', id: number, subject?: string }
  const [instruction, setInstruction] = useState('');
  const [tone, setTone] = useState('professional');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [toAddress, setToAddress] = useState('');
  const [ccAddress, setCcAddress] = useState('');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [groundedSources, setGroundedSources] = useState([]);
  const [copied, setCopied] = useState(false);

  const generateDraft = async (customInstruction = instruction, customTone = tone) => {
    if (!target?.id) return;
    setLoading(true);
    setError(null);
    try {
      const payload = {
        instruction: customInstruction.trim() || null,
        tone: customTone,
        recipient_override: toAddress.trim() || null,
      };
      const res =
        target.type === 'artifact'
          ? await intakeApi.draftReplyForArtifact(target.id, payload)
          : await intakeApi.draftReplyForEmail(target.id, payload);

      setToAddress(res.to_address || '');
      setCcAddress(res.cc_address || '');
      setSubject(res.subject || '');
      setBody(res.body || '');
      setGroundedSources(res.grounded_sources || []);
    } catch (err) {
      setError(err.message || 'Failed to draft email reply.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (target?.id) {
      generateDraft('', 'professional');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target?.type, target?.id]);

  if (!target) return null;

  const handleCopyBody = async () => {
    try {
      await navigator.clipboard.writeText(body);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = body;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 2200);
  };

  const gmailUrl = buildGmailComposeUrl({
    to: toAddress,
    cc: ccAddress,
    subject,
    body,
  });

  const mailtoUrl = buildMailtoUrl({
    to: toAddress,
    cc: ccAddress,
    subject,
    body,
  });

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1200,
        background: 'rgba(15, 23, 42, 0.45)',
        backdropFilter: 'blur(3px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '20px',
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: '720px',
          maxHeight: '90vh',
          background: '#FFFFFF',
          borderRadius: '14px',
          border: '1px solid #E2E8F0',
          boxShadow: '0 20px 50px rgba(15, 23, 42, 0.22)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid #E2E8F0',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            background: '#F8FAFC',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', minWidth: 0 }}>
            <div
              style={{
                width: '32px',
                height: '32px',
                borderRadius: '8px',
                background: '#EFF6FF',
                border: '1px solid #BFDBFE',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#2563EB',
                flexShrink: 0,
              }}
            >
              <Sparkles size={16} />
            </div>
            <div style={{ minWidth: 0 }}>
              <h3 style={{ fontSize: '15.5px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Draft Sovereign AI Reply
              </h3>
              <div
                style={{
                  fontSize: '12px',
                  color: '#64748B',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {target.subject || subject || 'Grounded in thread, Risk Profile & client RAG'}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="btn btn-ghost btn-sm"
            style={{ padding: '6px' }}
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>

        {/* Body */}
        <div style={{ padding: '18px 20px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '12px' }}>
          {/* Optional Broker Steer Bar */}
          <div
            style={{
              padding: '12px',
              borderRadius: '10px',
              background: '#F8FAFC',
              border: '1px solid #E2E8F0',
              display: 'flex',
              flexDirection: 'column',
              gap: '8px',
            }}
          >
            <label style={{ fontSize: '11.5px', fontWeight: 700, color: '#334155' }}>
              Optional Direction for AI (leave blank for automatic next-step reply)
            </label>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <input
                type="text"
                className="form-input"
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !loading) {
                    e.preventDefault();
                    generateDraft(instruction, tone);
                  }
                }}
                placeholder="e.g. Confirm $198k equipment total and let Michelle know older machines are gone"
                style={{ flex: 1, minWidth: '220px', fontSize: '12.5px', padding: '7px 10px' }}
              />
              <select
                className="form-select"
                value={tone}
                onChange={(e) => setTone(e.target.value)}
                style={{ width: '130px', fontSize: '12px', padding: '7px 8px' }}
              >
                <option value="professional">Professional</option>
                <option value="concise">Concise</option>
                <option value="warm">Warm</option>
              </select>
              <button
                type="button"
                disabled={loading}
                onClick={() => generateDraft(instruction, tone)}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px' }}
              >
                <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
                <span>{loading ? 'Drafting...' : 'Regenerate'}</span>
              </button>
            </div>
          </div>

          {error && (
            <div
              style={{
                padding: '10px 12px',
                borderRadius: '8px',
                background: '#FEF2F2',
                border: '1px solid #FECACA',
                color: '#991B1B',
                fontSize: '12.5px',
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
              }}
            >
              <AlertCircle size={15} />
              <span>{error}</span>
            </div>
          )}

          {groundedSources.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px' }}>
              <span style={{ fontSize: '11px', fontWeight: 700, color: '#64748B' }}>Grounded in:</span>
              {groundedSources.map((src, idx) => (
                <span
                  key={idx}
                  style={{
                    fontSize: '10.5px',
                    fontWeight: 600,
                    color: '#1D4ED8',
                    background: '#EFF6FF',
                    border: '1px solid #BFDBFE',
                    borderRadius: '999px',
                    padding: '2px 8px',
                  }}
                >
                  {src}
                </span>
              ))}
            </div>
          )}

          {/* To / CC / Subject */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' }}>
            <div>
              <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px' }}>
                To
              </label>
              <input
                type="text"
                className="form-input"
                value={toAddress}
                onChange={(e) => setToAddress(e.target.value)}
                placeholder="recipient@company.com"
                style={{ fontSize: '12.5px', padding: '6px 10px' }}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px' }}>
                CC (Auto-Logs Sent Reply to TwinCover)
              </label>
              <input
                type="text"
                className="form-input"
                value={ccAddress}
                onChange={(e) => setCcAddress(e.target.value)}
                placeholder="oceanfallsinsurance+f9@twincover.com"
                style={{ fontSize: '12.5px', padding: '6px 10px', fontFamily: 'var(--font-mono)' }}
              />
            </div>
          </div>

          <div>
            <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px' }}>
              Subject
            </label>
            <input
              type="text"
              className="form-input"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              style={{ fontSize: '12.5px', padding: '6px 10px' }}
            />
          </div>

          <div>
            <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px' }}>
              Suggested Reply Body (Editable)
            </label>
            {loading && !body ? (
              <div
                style={{
                  padding: '44px 16px',
                  textAlign: 'center',
                  background: '#F8FAFC',
                  border: '1px solid #E2E8F0',
                  borderRadius: '8px',
                  color: '#475569',
                  fontSize: '13px',
                }}
              >
                <RefreshCw size={20} className="animate-spin" color="#2563EB" style={{ margin: '0 auto 8px auto' }} />
                <div>Drafting reply locally from email thread &amp; client RAG...</div>
              </div>
            ) : (
              <textarea
                rows={10}
                className="form-textarea"
                value={body}
                onChange={(e) => setBody(e.target.value)}
                style={{ fontSize: '13px', lineHeight: 1.55, padding: '10px 12px', fontFamily: 'inherit' }}
              />
            )}
          </div>
        </div>

        {/* Action Footer */}
        <div
          style={{
            padding: '14px 20px',
            borderTop: '1px solid #E2E8F0',
            background: '#F8FAFC',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '8px',
          }}
        >
          <span style={{ fontSize: '11.5px', color: '#64748B' }}>
            100% local AI • Nothing is sent automatically
          </span>

          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <button
              type="button"
              disabled={!body}
              onClick={handleCopyBody}
              className="btn btn-secondary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12.5px' }}
              title="Copy reply text to paste directly into an open Gmail thread"
            >
              {copied ? <Check size={14} color="#059669" /> : <Copy size={14} />}
              <span>{copied ? 'Copied!' : 'Copy Reply'}</span>
            </button>

            <a
              href={gmailUrl}
              target="_blank"
              rel="noreferrer"
              className="btn btn-primary btn-sm"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                fontSize: '12.5px',
                textDecoration: 'none',
                pointerEvents: body ? 'auto' : 'none',
                opacity: body ? 1 : 0.5,
              }}
              title="Open Gmail compose pre-filled with To, CC (TwinCover auto-log), Subject, and Body"
            >
              <Mail size={14} />
              <span>Open in Gmail</span>
              <ExternalLink size={12} />
            </a>

            <a
              href={mailtoUrl}
              className="btn btn-secondary btn-sm"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '5px',
                fontSize: '12px',
                textDecoration: 'none',
                pointerEvents: body ? 'auto' : 'none',
                opacity: body ? 1 : 0.5,
              }}
              title="Open in default desktop email client (Outlook / Apple Mail)"
            >
              <Mail size={13} />
              <span>Mail App</span>
            </a>
          </div>
        </div>
      </div>
    </div>
  );
}
