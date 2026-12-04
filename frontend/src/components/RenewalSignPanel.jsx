import React, { useState, useEffect } from 'react';
import {
  FileText,
  PenTool,
  Upload,
  Sparkles,
  Copy,
  Check,
  ExternalLink,
  Download,
  XCircle,
  CheckCircle2,
  Clock,
  Mail,
  Save,
  Eye,
  AlertCircle,
} from 'lucide-react';
import { esignApi } from '../api/esignApi';

export default function RenewalSignPanel({ submission, onSubmissionRefresh }) {
  const [requests, setRequests] = useState([]);
  const [loading, setLoading] = useState(true);
  const [selectedReq, setSelectedReq] = useState(null);
  const [editableFields, setEditableFields] = useState([]);
  const [editMeta, setEditMeta] = useState({
    title: '',
    signer_name: '',
    signer_email: '',
    signer_position: '',
    broker_note: '',
  });

  // Upload form state
  const [blankPdf, setBlankPdf] = useState(null);
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [copiedKey, setCopiedKey] = useState(null);

  const loadRequests = async () => {
    if (!submission?.id) return;
    setLoading(true);
    try {
      const list = await esignApi.listRequests(submission.id);
      setRequests(list || []);
      if (selectedReq) {
        const refreshed = (list || []).find((r) => r.id === selectedReq.id);
        if (refreshed) {
          syncSelectedRequest(refreshed);
        }
      }
    } catch (err) {
      console.error('Failed to load signature requests:', err);
    } finally {
      setLoading(false);
    }
  };

  const syncSelectedRequest = (req) => {
    setSelectedReq(req);
    setEditableFields(req?.fields || []);
    setEditMeta({
      title: req?.title || '',
      signer_name: req?.signer_name || '',
      signer_email: req?.signer_email || '',
      signer_position: req?.signer_position || '',
      broker_note: req?.broker_note || '',
    });
  };

  useEffect(() => {
    setSelectedReq(null);
    loadRequests();
  }, [submission?.id]);

  const handleCopy = async (text, key) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const el = document.createElement('textarea');
      el.value = text;
      document.body.appendChild(el);
      el.select();
      document.execCommand('copy');
      document.body.removeChild(el);
    }
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2200);
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!blankPdf) {
      setError('Please select this year’s blank carrier renewal PDF.');
      return;
    }
    setCreating(true);
    setError(null);
    try {
      const created = await esignApi.createRequest(submission.id, {
        blankPdf,
      });
      setBlankPdf(null);
      await loadRequests();
      syncSelectedRequest(created);
    } catch (err) {
      setError(err.message || 'Failed to parse PDF and create signing request.');
    } finally {
      setCreating(false);
    }
  };

  const handleOpenBrokerFilledPreview = async (downloadOnly = false) => {
    if (!selectedReq) return;
    setSaving(true);
    setError(null);
    try {
      // Save latest broker edits first so the preview PDF reflects them immediately
      const updated = await esignApi.updateRequest(selectedReq.id, {
        ...editMeta,
        fields: editableFields,
        status: selectedReq.status,
      });
      syncSelectedRequest(updated);
      const blob = await esignApi.fetchBrokerPreviewBlob(updated.id);
      const url = window.URL.createObjectURL(blob);
      if (downloadOnly) {
        const a = document.createElement('a');
        a.href = url;
        a.download = `${updated.blank_pdf_filename.replace(/\.pdf$/i, '')}_PREFILLED.pdf`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(() => window.URL.revokeObjectURL(url), 2000);
      } else {
        window.open(url, '_blank', 'noopener,noreferrer');
      }
    } catch (err) {
      setError(err.message || 'Unable to generate pre-filled PDF preview.');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAndActivate = async (activate = false) => {
    if (!selectedReq) return;
    setSaving(true);
    setError(null);
    try {
      const updated = await esignApi.updateRequest(selectedReq.id, {
        ...editMeta,
        fields: editableFields,
        status: activate ? 'sent' : selectedReq.status,
      });
      await loadRequests();
      syncSelectedRequest(updated);
    } catch (err) {
      setError(err.message || 'Failed to save changes.');
    } finally {
      setSaving(false);
    }
  };

  const handleVoid = async (reqId) => {
    if (!window.confirm('Void this client signing link? The client will no longer be able to use it.')) return;
    try {
      await esignApi.voidRequest(reqId);
      await loadRequests();
    } catch (err) {
      alert('Failed to void request: ' + (err.message || err));
    }
  };

  const getSignUrl = (req) => `${window.location.origin}/sign/${req.token}`;

  const getClientEmailDraft = (req) => {
    const url = getSignUrl(req);
    const greet = req.signer_name ? `Hi ${req.signer_name},` : 'Hello,';
    return (
      `Subject: Action Required: Pre-Filled Renewal Application Ready to Sign — ${req.client_name || submission.client_name}\n\n` +
      `${greet}\n\n` +
      `To save you from printing, scanning, and re-typing last year's details, we have pre-filled your renewal application (${req.blank_pdf_filename}) online.\n\n` +
      `Please click the secure link below to review the pre-filled numbers, update this year's estimate if needed, confirm the declaration questions, and sign from your phone or computer (takes about 60 seconds):\n\n` +
      `${url}\n\n` +
      `Once you click Submit, your signed copy will automatically file back into our system so we can submit to the underwriter right away.\n\n` +
      `Thank you!`
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
      {/* Top Card: Upload Blank PDF + Optional Prior-Year PDF */}
      <div className="glass-panel" style={{ padding: '20px 24px' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px', flexWrap: 'wrap', gap: '10px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div style={{ width: '34px', height: '34px', borderRadius: '9px', background: '#EFF6FF', border: '1px solid #BFDBFE', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#2563EB' }}>
              <PenTool size={17} />
            </div>
            <div>
              <h3 style={{ fontSize: '16px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Pre-Filled Client Renewal &amp; Sovereign E-Sign
              </h3>
              <p style={{ fontSize: '12.5px', color: '#64748B', margin: '2px 0 0 0' }}>
                Upload any blank carrier renewal PDF. TwinCover extracts all labeled form fields, auto-fills from your saved client history, lets you enter/edit values once, and generates a zero-login client signing link.
              </p>
            </div>
          </div>
          <span className="badge badge-verified" style={{ fontSize: '11px' }}>
            $0/mo • Saved to DB + SHA-256 Audit Seal
          </span>
        </div>

        {error && (
          <div style={{ marginBottom: '14px', padding: '10px 12px', borderRadius: '8px', background: '#FEF2F2', border: '1px solid #FECACA', color: '#991B1B', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleCreate} style={{ display: 'flex', alignItems: 'center', gap: '14px', flexWrap: 'wrap' }}>
          <div style={{ flex: 1, minWidth: '280px', padding: '12px 14px', borderRadius: '10px', background: '#F8FAFC', border: '1px dashed #93C5FD' }}>
            <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#0F172A', marginBottom: '6px' }}>
              Upload Blank Renewal / Application PDF *
            </label>
            <input
              type="file"
              accept=".pdf,application/pdf"
              onChange={(e) => setBlankPdf(e.target.files?.[0] || null)}
              style={{ fontSize: '12.5px', width: '100%' }}
            />
            {blankPdf && (
              <div style={{ fontSize: '11.5px', color: '#1D4ED8', marginTop: '4px', fontWeight: 600 }}>
                Selected: {blankPdf.name}
              </div>
            )}
          </div>

          <button
            type="submit"
            disabled={creating || !blankPdf}
            className="btn btn-primary"
            style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', padding: '11px 18px' }}
          >
            <Sparkles size={15} />
            <span>{creating ? 'Extracting PDF Form Fields...' : 'Extract Form Fields'}</span>
          </button>
        </form>
      </div>

      {/* Review & Send Editor for Selected Request */}
      {selectedReq && selectedReq.status !== 'signed' && selectedReq.status !== 'voided' && (
        <div className="glass-panel" style={{ padding: '20px 24px', borderColor: '#93C5FD' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px', marginBottom: '14px', paddingBottom: '10px', borderBottom: '1px solid #E2E8F0' }}>
            <div>
              <h4 style={{ fontSize: '15.5px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Review Pre-Filled Values &amp; Share Client Link
              </h4>
              <p style={{ fontSize: '12px', color: '#64748B', margin: '2px 0 0 0' }}>
                Detected {editableFields.length} fields from <strong>{selectedReq.blank_pdf_filename}</strong> ({selectedReq.is_acroform ? 'Native AcroForm PDF' : 'Flat PDF'}). Edit any value below before sending.
              </p>
            </div>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleOpenBrokerFilledPreview(false)}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                title="Save edits and preview your numbers stamped inside the official carrier PDF"
              >
                <Eye size={13} color="#2563EB" /> Preview Filled PDF
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleOpenBrokerFilledPreview(true)}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                title="Download pre-filled official carrier PDF (ready for SignuDoc or email)"
              >
                <Download size={13} /> Download Pre-Filled PDF
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleSaveAndActivate(false)}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                <Save size={13} /> Save Draft
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleSaveAndActivate(true)}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                <CheckCircle2 size={13} /> {saving ? 'Saving...' : 'Save & Activate Link'}
              </button>
            </div>
          </div>

          {/* Shareable Link Strip */}
          <div style={{ padding: '12px 14px', borderRadius: '10px', background: '#EFF6FF', border: '1px solid #BFDBFE', marginBottom: '16px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
            <div style={{ fontSize: '12px', color: '#1E3A8A', wordBreak: 'break-all' }}>
              <strong>Client Signing Link:</strong>{' '}
              <code style={{ fontFamily: 'var(--font-mono)', fontWeight: 700 }}>{getSignUrl(selectedReq)}</code>
            </div>
            <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
              <button
                type="button"
                onClick={() => handleCopy(getSignUrl(selectedReq), `link_${selectedReq.id}`)}
                className="btn btn-primary btn-sm"
                style={{ fontSize: '11.5px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                {copiedKey === `link_${selectedReq.id}` ? <Check size={12} /> : <Copy size={12} />}
                <span>{copiedKey === `link_${selectedReq.id}` ? 'Copied Link!' : 'Copy Link'}</span>
              </button>
              <button
                type="button"
                onClick={() => handleCopy(getClientEmailDraft(selectedReq), `email_${selectedReq.id}`)}
                className="btn btn-secondary btn-sm"
                style={{ fontSize: '11.5px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                {copiedKey === `email_${selectedReq.id}` ? <Check size={12} /> : <Mail size={12} />}
                <span>{copiedKey === `email_${selectedReq.id}` ? 'Email Copied!' : 'Copy Client Email'}</span>
              </button>
              <a
                href={getSignUrl(selectedReq)}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary btn-sm"
                style={{ fontSize: '11.5px', display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none' }}
              >
                <ExternalLink size={12} /> Open Page
              </a>
            </div>
          </div>

          {/* Signer Details */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '10px', marginBottom: '14px' }}>
            <div>
              <label className="form-label" style={{ fontSize: '11.5px' }}>Signer Name</label>
              <input
                type="text"
                className="form-input"
                style={{ fontSize: '12.5px', padding: '6px 9px' }}
                value={editMeta.signer_name}
                onChange={(e) => setEditMeta((p) => ({ ...p, signer_name: e.target.value }))}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: '11.5px' }}>Position / Title</label>
              <input
                type="text"
                className="form-input"
                style={{ fontSize: '12.5px', padding: '6px 9px' }}
                value={editMeta.signer_position}
                onChange={(e) => setEditMeta((p) => ({ ...p, signer_position: e.target.value }))}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: '11.5px' }}>Signer Email</label>
              <input
                type="email"
                className="form-input"
                style={{ fontSize: '12.5px', padding: '6px 9px' }}
                value={editMeta.signer_email}
                onChange={(e) => setEditMeta((p) => ({ ...p, signer_email: e.target.value }))}
              />
            </div>
          </div>

          <div style={{ marginBottom: '16px' }}>
            <label className="form-label" style={{ fontSize: '11.5px' }}>Message Shown to Client</label>
            <textarea
              rows={2}
              className="form-textarea"
              style={{ fontSize: '12.5px' }}
              value={editMeta.broker_note}
              onChange={(e) => setEditMeta((p) => ({ ...p, broker_note: e.target.value }))}
            />
          </div>

          {/* Pre-Filled PDF Fields Grouped by Section */}
          {(() => {
            const visibleFields = editableFields.filter((f) => f.field_type !== 'signature');
            const secOrder = [];
            const secMap = {};
            for (const f of visibleFields) {
              const s = f.section || 'Application Details';
              if (!secMap[s]) {
                secMap[s] = [];
                secOrder.push(s);
              }
              secMap[s].push(f);
            }
            return (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                {secOrder.map((secName) => (
                  <div key={secName}>
                    <div style={{ fontSize: '12.5px', fontWeight: 800, color: '#0F172A', marginBottom: '8px', textTransform: 'uppercase', letterSpacing: '0.03em' }}>
                      {secName}
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '10px' }}>
                      {secMap[secName].map((field) => {
                        const isWide = field.field_type === 'radio' || field.field_type === 'textarea' || field.label.length > 48;
                        return (
                          <div
                            key={field.name}
                            style={{
                              gridColumn: isWide ? '1 / -1' : 'auto',
                              padding: '9px 11px',
                              borderRadius: '8px',
                              background: field.requires_confirmation ? '#FFFBEB' : '#F8FAFC',
                              border: `1px solid ${field.requires_confirmation ? '#FDE68A' : '#E2E8F0'}`,
                            }}
                          >
                            <div style={{ display: 'flex', justifyContent: 'space-between', gap: '6px', marginBottom: '5px', flexWrap: 'wrap' }}>
                              <label style={{ fontSize: '12px', fontWeight: 700, color: '#1E293B' }}>
                                {field.label}
                              </label>
                              {field.source_hint && (
                                <span style={{ fontSize: '10px', color: '#2563EB', fontWeight: 600 }}>{field.source_hint}</span>
                              )}
                            </div>
                            {field.field_type === 'checkbox' ? (
                              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px' }}>
                                <input
                                  type="checkbox"
                                  checked={Boolean(field.value)}
                                  onChange={(e) => {
                                    const next = [...editableFields];
                                    const realIdx = next.findIndex((x) => x.name === field.name);
                                    if (realIdx >= 0) next[realIdx] = { ...next[realIdx], value: e.target.checked };
                                    setEditableFields(next);
                                  }}
                                />
                                <span>{Boolean(field.value) ? 'Checked' : 'Unchecked (client confirms)'}</span>
                              </label>
                            ) : field.field_type === 'radio' || field.field_type === 'dropdown' ? (
                              <select
                                className="form-select"
                                style={{ fontSize: '12px', padding: '5px 8px' }}
                                value={field.value ?? ''}
                                onChange={(e) => {
                                  const next = [...editableFields];
                                  const realIdx = next.findIndex((x) => x.name === field.name);
                                  if (realIdx >= 0) next[realIdx] = { ...next[realIdx], value: e.target.value };
                                  setEditableFields(next);
                                }}
                              >
                                <option value="">Leave blank (client confirms Yes/No)</option>
                                {(field.options || ['Yes', 'No']).map((opt) => (
                                  <option key={opt} value={opt}>
                                    {opt}
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                type="text"
                                className="form-input"
                                style={{ fontSize: '12.5px', padding: '6px 9px' }}
                                value={field.value ?? ''}
                                onChange={(e) => {
                                  const next = [...editableFields];
                                  const realIdx = next.findIndex((x) => x.name === field.name);
                                  if (realIdx >= 0) next[realIdx] = { ...next[realIdx], value: e.target.value };
                                  setEditableFields(next);
                                }}
                                placeholder={field.requires_confirmation ? 'Left blank for client confirmation' : 'Enter value to pre-fill...'}
                              />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            );
          })()}
        </div>
      )}

      {/* Existing Signature Requests List */}
      <div className="glass-panel" style={{ padding: '20px 24px' }}>
        <h4 style={{ fontSize: '15px', fontWeight: 700, color: '#0F172A', margin: '0 0 12px 0' }}>
          Renewal &amp; Application Signature Requests ({requests.length})
        </h4>

        {loading ? (
          <div style={{ fontSize: '13px', color: '#64748B', padding: '16px 0' }}>Loading signature requests...</div>
        ) : requests.length === 0 ? (
          <div style={{ fontSize: '13px', color: '#64748B', padding: '16px 0' }}>
            No signature links created for this deal yet. Upload a blank carrier PDF above to generate your first pre-filled client signing link.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {requests.map((req) => (
              <div
                key={req.id}
                style={{
                  padding: '14px 16px',
                  borderRadius: '10px',
                  background: selectedReq?.id === req.id ? '#EFF6FF' : '#F8FAFC',
                  border: `1px solid ${selectedReq?.id === req.id ? '#93C5FD' : '#E2E8F0'}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: '12px',
                }}
              >
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                    <FileText size={15} color="#2563EB" />
                    <span style={{ fontSize: '14px', fontWeight: 700, color: '#0F172A' }}>{req.title}</span>
                    {req.status === 'signed' ? (
                      <span className="badge badge-verified" style={{ fontSize: '11px' }}>
                        <CheckCircle2 size={11} /> Signed &amp; Vaulted
                      </span>
                    ) : req.status === 'voided' ? (
                      <span className="badge" style={{ fontSize: '11px', background: '#F1F5F9', color: '#64748B' }}>
                        Voided
                      </span>
                    ) : (
                      <span className="badge badge-pending" style={{ fontSize: '11px' }}>
                        <Clock size={11} /> {req.status}
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: '12px', color: '#64748B', marginTop: '4px' }}>
                    {req.signer_name || 'Signer TBD'} {req.signer_email ? `(${req.signer_email})` : ''} · {req.fields?.length || 0} fields
                    {req.signed_at && ` · Signed ${new Date(req.signed_at).toLocaleString()}`}
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
                  {req.status === 'signed' ? (
                    <button
                      type="button"
                      onClick={() =>
                        esignApi.downloadRequestPdf(
                          req.id,
                          `${req.blank_pdf_filename.replace(/\.pdf$/i, '')}_SIGNED.pdf`
                        )
                      }
                      className="btn btn-primary btn-sm"
                      style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                    >
                      <Download size={13} /> Download Signed PDF
                    </button>
                  ) : req.status !== 'voided' ? (
                    <>
                      <button
                        type="button"
                        onClick={() => syncSelectedRequest(req)}
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '12px' }}
                      >
                        Review / Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => handleCopy(getSignUrl(req), `row_${req.id}`)}
                        className="btn btn-primary btn-sm"
                        style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                      >
                        {copiedKey === `row_${req.id}` ? <Check size={12} /> : <Copy size={12} />}
                        <span>{copiedKey === `row_${req.id}` ? 'Copied' : 'Copy Link'}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleVoid(req.id)}
                        className="btn btn-ghost btn-sm"
                        style={{ fontSize: '12px', color: '#DC2626' }}
                        title="Void signing link"
                      >
                        <XCircle size={13} />
                      </button>
                    </>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
