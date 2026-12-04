import React, { useState, useEffect, useRef } from 'react';
import {
  Shield,
  FileText,
  CheckCircle2,
  AlertCircle,
  Download,
  PenTool,
  Type,
  RotateCcw,
  Lock,
  List,
  RefreshCw,
} from 'lucide-react';
import { esignApi } from '../api/esignApi';
import InteractivePdfFormEditor from '../components/InteractivePdfFormEditor';

function findSignedDateFieldName(fields) {
  for (const f of fields || []) {
    if (f.field_type === 'signature') continue;
    const nameLow = (f.name || '').trim().toLowerCase();
    const labelLow = (f.label || '').trim().toLowerCase();
    if (
      nameLow === 'date' ||
      labelLow === 'date' ||
      labelLow.includes('date signed') ||
      labelLow.includes('signed date') ||
      (f.field_type === 'date' && !labelLow.includes('effective') && !labelLow.includes('renewal'))
    ) {
      return f.name;
    }
  }
  return null;
}

function findFieldNameByKeywords(fields, keywords) {
  for (const f of fields || []) {
    if (f.field_type === 'signature') continue;
    const low = `${f.name || ''} ${f.label || ''}`.toLowerCase();
    if (keywords.some((k) => low.includes(k))) return f.name;
  }
  return null;
}

export default function ClientSignPage({ token }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [activeTab, setActiveTab] = useState('pdf'); // 'pdf' | 'form'

  const [values, setValues] = useState({});
  const [signerName, setSignerName] = useState('');
  const [signerPosition, setSignerPosition] = useState('');
  const [signerEmail, setSignerEmail] = useState('');
  const [signedDate, setSignedDate] = useState(() =>
    new Date().toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
  );
  const [consentAccepted, setConsentAccepted] = useState(false);

  // Signature pad state
  const [sigMode, setSigMode] = useState('draw'); // 'draw' | 'type'
  const [typedSignature, setTypedSignature] = useState('');
  const [hasDrawn, setHasDrawn] = useState(false);
  const [drawnPreviewUrl, setDrawnPreviewUrl] = useState(null);
  const canvasRef = useRef(null);
  const drawingRef = useRef(false);
  const signSectionRef = useRef(null);

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState(null);
  const [signedReceipt, setSignedReceipt] = useState(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await esignApi.getPublicRequest(token);
        if (!active) return;
        setData(res);

        const todayStr = new Date().toLocaleDateString('en-US', {
          month: 'short',
          day: 'numeric',
          year: 'numeric',
        });
        const initVals = {};
        for (const f of res.fields || []) {
          initVals[f.name] = f.value ?? (f.field_type === 'checkbox' ? false : '');
        }
        // Pre-fill Date Signed box directly on the PDF if blank (never overwrite Effective Date)
        const dateField = findSignedDateFieldName(res.fields);
        if (dateField && !initVals[dateField]) {
          initVals[dateField] = todayStr;
        }
        setValues(initVals);
        setSignerName(res.signer_name || '');
        setSignerPosition(res.signer_position || '');
        setSignerEmail(res.signer_email || '');
        setTypedSignature(res.signer_name || '');

        // Default to direct-on-PDF if the carrier form has AcroForm rects
        const hasRects = (res.fields || []).some((f) => Array.isArray(f.rect) && f.rect.length === 4);
        setActiveTab(hasRects ? 'pdf' : 'form');

        if (res.status === 'signed') {
          setSignedReceipt({
            signed_at: res.signed_at,
            signed_sha256: res.signed_sha256,
            download_url: esignApi.getPublicSignedUrl(token),
          });
        }
      } catch (err) {
        if (!active) return;
        setError(err.message || 'This signing link is invalid or has expired.');
      } finally {
        if (active) setLoading(false);
      }
    };
    if (token) load();
    return () => {
      active = false;
    };
  }, [token]);

  // Keep PDF footer fields (Printed Name, Position, Date) two-way synced with Declaration state
  const handleChangePdfField = (fieldName, val) => {
    setValues((prev) => ({ ...prev, [fieldName]: val }));
    const fieldObj = (data?.fields || []).find((f) => f.name === fieldName);
    if (!fieldObj) return;
    const low = `${fieldObj.name || ''} ${fieldObj.label || ''}`.toLowerCase();
    const nameLow = (fieldObj.name || '').trim().toLowerCase();
    const labelLow = (fieldObj.label || '').trim().toLowerCase();
    if (low.includes('print name') || low.includes('printed name')) {
      setSignerName(String(val || ''));
    } else if (low.includes('position') || low.includes('title')) {
      setSignerPosition(String(val || ''));
    } else if (nameLow === 'date' || labelLow === 'date' || labelLow.includes('date signed')) {
      setSignedDate(String(val || ''));
    }
  };

  const handleSignerNameChange = (val) => {
    setSignerName(val);
    const fn = findFieldNameByKeywords(data?.fields, ['print name', 'printed name']);
    if (fn) setValues((prev) => ({ ...prev, [fn]: val }));
  };

  const handleSignerPositionChange = (val) => {
    setSignerPosition(val);
    const fn = findFieldNameByKeywords(data?.fields, ['position']);
    if (fn) setValues((prev) => ({ ...prev, [fn]: val }));
  };

  const handleSignedDateChange = (val) => {
    setSignedDate(val);
    const fn = findSignedDateFieldName(data?.fields);
    if (fn) setValues((prev) => ({ ...prev, [fn]: val }));
  };

  const scrollToSignaturePad = () => {
    signSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  // Canvas pointer handlers (supports both mouse and mobile touch)
  const getCanvasCoords = (e) => {
    const canvas = canvasRef.current;
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    return {
      x: (e.clientX - rect.left) * scaleX,
      y: (e.clientY - rect.top) * scaleY,
    };
  };

  const handlePointerDown = (e) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    canvas.setPointerCapture?.(e.pointerId);
    drawingRef.current = true;
    const ctx = canvas.getContext('2d');
    const { x, y } = getCanvasCoords(e);
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.strokeStyle = '#0F172A';
    ctx.lineWidth = 2.6;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
  };

  const handlePointerMove = (e) => {
    if (!drawingRef.current || !canvasRef.current) return;
    const ctx = canvasRef.current.getContext('2d');
    const { x, y } = getCanvasCoords(e);
    ctx.lineTo(x, y);
    ctx.stroke();
    if (!hasDrawn) setHasDrawn(true);
  };

  const handlePointerUp = () => {
    if (drawingRef.current && canvasRef.current) {
      setDrawnPreviewUrl(canvasRef.current.toDataURL('image/png'));
    }
    drawingRef.current = false;
  };

  const handleClearCanvas = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    setHasDrawn(false);
    setDrawnPreviewUrl(null);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitError(null);

    if (!signerName.trim()) {
      setSubmitError('Please enter your printed full name.');
      return;
    }
    if (!consentAccepted) {
      setSubmitError('Please check the Applicant Certification box before signing.');
      return;
    }
    let sigDataUrl = null;
    if (sigMode === 'draw') {
      if (!hasDrawn || !canvasRef.current) {
        setSubmitError('Please draw your signature in the signature box (or switch to Type Signature).');
        return;
      }
      sigDataUrl = canvasRef.current.toDataURL('image/png');
    } else if (!typedSignature.trim()) {
      setSubmitError('Please type your signature.');
      return;
    }

    setSubmitting(true);
    try {
      const res = await esignApi.submitPublicSignature(token, {
        values,
        signer_name: signerName.trim(),
        signer_position: signerPosition.trim() || null,
        signer_email: signerEmail.trim() || null,
        signed_date: signedDate.trim() || null,
        signature_data_url: sigDataUrl,
        typed_signature: sigMode === 'type' ? typedSignature.trim() : null,
        consent_accepted: true,
      });
      setSignedReceipt({
        signed_at: res.signed_at,
        signed_sha256: res.signed_sha256,
        download_url: esignApi.getPublicSignedUrl(token),
      });
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (err) {
      setSubmitError(err.message || 'Unable to submit signature.');
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) {
    return (
      <div style={{ minHeight: '100vh', background: '#F8FAFC', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
        <RefreshCw size={28} className="animate-spin" color="#2563EB" />
        <div style={{ marginTop: '12px', fontSize: '14px', color: '#475569', fontWeight: 600 }}>
          Loading secure renewal application...
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div style={{ minHeight: '100vh', background: '#F8FAFC', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
        <div style={{ maxWidth: '480px', width: '100%', background: '#FFFFFF', border: '1px solid #E2E8F0', borderRadius: '14px', padding: '28px', textAlign: 'center' }}>
          <AlertCircle size={34} color="#DC2626" style={{ margin: '0 auto 12px auto' }} />
          <h1 style={{ fontSize: '18px', fontWeight: 800, color: '#0F172A', margin: '0 0 8px 0' }}>
            Signing Link Unavailable
          </h1>
          <p style={{ fontSize: '13.5px', color: '#475569', margin: 0, lineHeight: 1.5 }}>
            {error || 'This signing request could not be found.'}
          </p>
        </div>
      </div>
    );
  }

  const editableFields = (data.fields || []).filter(
    (f) => f.field_type !== 'signature' && f.section !== 'Applicant Signature & Declaration'
  );
  const sectionsOrder = [];
  const sectionsMap = {};
  for (const f of editableFields) {
    const sec = f.section || 'Application Details';
    if (!sectionsMap[sec]) {
      sectionsMap[sec] = [];
      sectionsOrder.push(sec);
    }
    sectionsMap[sec].push(f);
  }

  return (
    <div style={{ minHeight: '100vh', background: '#F8FAFC', paddingBottom: '64px' }}>
      {/* Branded Broker Header */}
      <header
        style={{
          background: '#FFFFFF',
          borderBottom: '1px solid #E2E8F0',
          padding: '16px 24px',
        }}
      >
        <div style={{ maxWidth: '1160px', margin: '0 auto', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div style={{ width: '36px', height: '36px', borderRadius: '10px', background: '#2563EB', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#FFFFFF' }}>
              <Shield size={19} />
            </div>
            <div>
              <div style={{ fontSize: '15px', fontWeight: 800, color: '#0F172A' }}>
                {data.agency_name}
              </div>
              <div style={{ fontSize: '12px', color: '#64748B' }}>
                Prepared by {data.broker_name} {data.broker_email ? `(${data.broker_email})` : ''}
              </div>
            </div>
          </div>

          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '5px',
              fontSize: '11.5px',
              fontWeight: 700,
              color: '#047857',
              background: '#ECFDF5',
              border: '1px solid #A7F3D0',
              padding: '4px 10px',
              borderRadius: '999px',
            }}
          >
            <Lock size={12} /> Encrypted E-Sign &amp; Audit Seal
          </span>
        </div>
      </header>

      <div style={{ maxWidth: '1160px', margin: '0 auto', padding: '24px 20px' }}>
        {/* Document Title Card */}
        <div style={{ background: '#FFFFFF', border: '1px solid #E2E8F0', borderRadius: '14px', padding: '20px 24px', marginBottom: '18px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px', flexWrap: 'wrap' }}>
            <span style={{ fontSize: '11px', fontWeight: 700, padding: '2px 9px', borderRadius: '999px', background: '#EFF6FF', color: '#1D4ED8', border: '1px solid #BFDBFE' }}>
              Named Insured: {data.client_name}
            </span>
            <span style={{ fontSize: '11.5px', color: '#64748B' }}>
              Official Form: {data.blank_pdf_filename}
            </span>
          </div>
          <h1 style={{ fontSize: '21px', fontWeight: 800, color: '#0F172A', margin: '4px 0 8px 0' }}>
            {data.title}
          </h1>
          {data.broker_note && !signedReceipt && (
            <div style={{ padding: '12px 14px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0', fontSize: '13.5px', color: '#334155', lineHeight: 1.55 }}>
              {data.broker_note}
            </div>
          )}
        </div>

        {/* Signed Confirmation State */}
        {signedReceipt ? (
          <div style={{ background: '#FFFFFF', border: '1px solid #A7F3D0', borderRadius: '14px', padding: '32px 24px', textAlign: 'center' }}>
            <CheckCircle2 size={46} color="#059669" style={{ margin: '0 auto 12px auto' }} />
            <h2 style={{ fontSize: '20px', fontWeight: 800, color: '#0F172A', margin: '0 0 8px 0' }}>
              Application Signed &amp; Submitted
            </h2>
            <p style={{ fontSize: '14px', color: '#475569', maxWidth: '540px', margin: '0 auto 20px auto', lineHeight: 1.55 }}>
              Thank you. Your completed and electronically signed renewal application has been sealed with an E&amp;O Audit Certificate and filed directly with <strong>{data.agency_name}</strong>.
            </p>

            <div style={{ display: 'flex', justifyContent: 'center', gap: '12px', flexWrap: 'wrap', marginBottom: '20px' }}>
              <a
                href={signedReceipt.download_url}
                download
                className="btn btn-primary"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', textDecoration: 'none' }}
              >
                <Download size={16} />
                <span>Download Signed Copy (.PDF)</span>
              </a>
            </div>

            <div style={{ display: 'inline-block', textAlign: 'left', padding: '12px 16px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0', fontSize: '12px', color: '#475569', maxWidth: '100%' }}>
              <div><strong>Signed UTC:</strong> {signedReceipt.signed_at ? new Date(signedReceipt.signed_at).toLocaleString() : '—'}</div>
              {signedReceipt.signed_sha256 && (
                <div style={{ marginTop: '4px', wordBreak: 'break-all' }}>
                  <strong>Tamper-Evident SHA-256:</strong>{' '}
                  <code style={{ fontFamily: 'var(--font-mono)', fontSize: '11px' }}>{signedReceipt.signed_sha256}</code>
                </div>
              )}
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
            {/* View Mode Toggle: Direct on Official PDF (Default) vs Simple Form */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
              <div style={{ display: 'flex', gap: '8px' }}>
                <button
                  type="button"
                  onClick={() => setActiveTab('pdf')}
                  className={`btn ${activeTab === 'pdf' ? 'btn-primary' : 'btn-secondary'}`}
                  style={{ fontSize: '13px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                >
                  <FileText size={15} />
                  <span>Edit Directly on Official PDF</span>
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('form')}
                  className={`btn ${activeTab === 'form' ? 'btn-primary' : 'btn-secondary'}`}
                  style={{ fontSize: '13px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                >
                  <List size={15} />
                  <span>Simple Form View</span>
                </button>
              </div>

              <button
                type="button"
                onClick={scrollToSignaturePad}
                className="btn btn-secondary btn-sm"
                style={{ fontSize: '12.5px', display: 'inline-flex', alignItems: 'center', gap: '6px', borderColor: '#93C5FD', color: '#1D4ED8' }}
              >
                <PenTool size={13} />
                <span>Jump to Sign &amp; Submit</span>
              </button>
            </div>

            {activeTab === 'pdf' ? (
              <InteractivePdfFormEditor
                publicToken={token}
                mode="client"
                fields={data.fields || []}
                values={values}
                onChangeValue={handleChangePdfField}
                signaturePreviewUrl={sigMode === 'draw' ? drawnPreviewUrl : null}
                typedSignaturePreview={sigMode === 'type' ? typedSignature : ''}
                onClickSignatureBox={scrollToSignaturePad}
              />
            ) : (
              <>
                {sectionsOrder.map((secName) => (
                  <div
                    key={secName}
                    style={{
                      background: '#FFFFFF',
                      border: '1px solid #E2E8F0',
                      borderRadius: '14px',
                      padding: '20px 24px',
                    }}
                  >
                    <h2 style={{ fontSize: '15px', fontWeight: 800, color: '#0F172A', margin: '0 0 14px 0', paddingBottom: '10px', borderBottom: '1px solid #F1F5F9' }}>
                      {secName}
                    </h2>

                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '14px' }}>
                      {sectionsMap[secName].map((field) => {
                        const val = values[field.name];
                        const isFullWidth =
                          field.field_type === 'textarea' ||
                          field.field_type === 'checkbox' ||
                          field.field_type === 'radio' ||
                          field.label.length > 48;

                        return (
                          <div
                            key={field.name}
                            style={{
                              gridColumn: isFullWidth ? '1 / -1' : 'auto',
                              padding: field.requires_confirmation ? '12px' : '0',
                              borderRadius: field.requires_confirmation ? '10px' : '0',
                              background: field.requires_confirmation ? '#FFFBEB' : 'transparent',
                              border: field.requires_confirmation ? '1px solid #FDE68A' : 'none',
                            }}
                          >
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '5px', flexWrap: 'wrap' }}>
                              <label style={{ fontSize: '12.5px', fontWeight: 700, color: '#1E293B' }}>
                                {field.label}
                                {field.required && <span style={{ color: '#DC2626' }}> *</span>}
                              </label>
                              {field.requires_confirmation && (
                                <span style={{ fontSize: '10.5px', fontWeight: 700, color: '#B45309', background: '#FEF3C7', padding: '1px 7px', borderRadius: '999px' }}>
                                  Please confirm
                                </span>
                              )}
                            </div>

                            {field.field_type === 'checkbox' ? (
                              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', cursor: 'pointer', fontSize: '13.5px', color: '#0F172A' }}>
                                <input
                                  type="checkbox"
                                  checked={Boolean(val)}
                                  onChange={(e) => handleChangePdfField(field.name, e.target.checked)}
                                  style={{ width: '17px', height: '17px', accentColor: '#2563EB' }}
                                />
                                <span>{Boolean(val) ? 'Checked (Yes)' : 'Unchecked'}</span>
                              </label>
                            ) : field.field_type === 'radio' || field.field_type === 'dropdown' ? (
                              <select
                                className="form-select"
                                value={val || ''}
                                onChange={(e) => handleChangePdfField(field.name, e.target.value)}
                              >
                                <option value="">Select an option...</option>
                                {(field.options || ['No', 'Yes']).map((opt) => (
                                  <option key={opt} value={opt}>
                                    {opt}
                                  </option>
                                ))}
                              </select>
                            ) : field.field_type === 'textarea' ? (
                              <textarea
                                rows={3}
                                className="form-textarea"
                                value={val || ''}
                                onChange={(e) => handleChangePdfField(field.name, e.target.value)}
                                placeholder="Enter details if applicable..."
                              />
                            ) : (
                              <input
                                type="text"
                                className="form-input"
                                value={val || ''}
                                onChange={(e) => handleChangePdfField(field.name, e.target.value)}
                                placeholder="Enter value..."
                              />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </>
            )}

            {/* Electronic Signature & Submit Card */}
            <div
              ref={signSectionRef}
              style={{ background: '#FFFFFF', border: '1.5px solid #93C5FD', borderRadius: '14px', padding: '22px 24px', boxShadow: '0 4px 16px rgba(37, 99, 235, 0.06)' }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
                <PenTool size={18} color="#2563EB" />
                <h2 style={{ fontSize: '16px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                  Electronic Signature &amp; Submit
                </h2>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: '12px', marginBottom: '16px' }}>
                <div>
                  <label className="form-label">Printed Name *</label>
                  <input
                    type="text"
                    required
                    className="form-input"
                    value={signerName}
                    onChange={(e) => handleSignerNameChange(e.target.value)}
                    placeholder="Full legal name"
                  />
                </div>
                <div>
                  <label className="form-label">Position / Title</label>
                  <input
                    type="text"
                    className="form-input"
                    value={signerPosition}
                    onChange={(e) => handleSignerPositionChange(e.target.value)}
                    placeholder="e.g. Medical Director / President"
                  />
                </div>
                <div>
                  <label className="form-label">Email Address</label>
                  <input
                    type="email"
                    className="form-input"
                    value={signerEmail}
                    onChange={(e) => setSignerEmail(e.target.value)}
                    placeholder="you@company.ca"
                  />
                </div>
                <div>
                  <label className="form-label">Date</label>
                  <input
                    type="text"
                    className="form-input"
                    value={signedDate}
                    onChange={(e) => handleSignedDateChange(e.target.value)}
                  />
                </div>
              </div>

              {/* Draw vs Type Toggle */}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px', flexWrap: 'wrap', gap: '8px' }}>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <button
                    type="button"
                    onClick={() => setSigMode('draw')}
                    className={`btn btn-sm ${sigMode === 'draw' ? 'btn-primary' : 'btn-secondary'}`}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                  >
                    <PenTool size={13} /> Draw Signature
                  </button>
                  <button
                    type="button"
                    onClick={() => setSigMode('type')}
                    className={`btn btn-sm ${sigMode === 'type' ? 'btn-primary' : 'btn-secondary'}`}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                  >
                    <Type size={13} /> Type Signature
                  </button>
                </div>
                {sigMode === 'draw' && (
                  <button
                    type="button"
                    onClick={handleClearCanvas}
                    className="btn btn-ghost btn-sm"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '12px' }}
                  >
                    <RotateCcw size={13} /> Clear
                  </button>
                )}
              </div>

              {sigMode === 'draw' ? (
                <div style={{ border: '2px dashed #CBD5E1', borderRadius: '10px', background: '#FFFFFF', position: 'relative', overflow: 'hidden' }}>
                  <canvas
                    ref={canvasRef}
                    width={680}
                    height={150}
                    onPointerDown={handlePointerDown}
                    onPointerMove={handlePointerMove}
                    onPointerUp={handlePointerUp}
                    onPointerLeave={handlePointerUp}
                    style={{ width: '100%', height: '150px', display: 'block', touchAction: 'none', cursor: 'crosshair' }}
                  />
                  {!hasDrawn && (
                    <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#94A3B8', fontSize: '13px' }}>
                      Sign here with your mouse or finger — your signature will appear inside the PDF box above
                    </div>
                  )}
                </div>
              ) : (
                <div>
                  <input
                    type="text"
                    className="form-input"
                    value={typedSignature}
                    onChange={(e) => setTypedSignature(e.target.value)}
                    placeholder="Type your full name to generate signature"
                  />
                  <div
                    style={{
                      marginTop: '10px',
                      padding: '18px 20px',
                      borderRadius: '10px',
                      background: '#F8FAFC',
                      border: '1px solid #E2E8F0',
                      fontFamily: 'Georgia, "Times New Roman", serif',
                      fontStyle: 'italic',
                      fontSize: '28px',
                      color: '#0F172A',
                      minHeight: '68px',
                    }}
                  >
                    {typedSignature || 'Your signature preview'}
                  </div>
                </div>
              )}

              {/* Consent Checkbox */}
              <label
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: '10px',
                  marginTop: '16px',
                  padding: '12px',
                  borderRadius: '10px',
                  background: '#EFF6FF',
                  border: '1px solid #BFDBFE',
                  cursor: 'pointer',
                  fontSize: '13px',
                  color: '#0F172A',
                  lineHeight: 1.45,
                }}
              >
                <input
                  type="checkbox"
                  checked={consentAccepted}
                  onChange={(e) => setConsentAccepted(e.target.checked)}
                  style={{ marginTop: '2px', width: '18px', height: '18px', accentColor: '#2563EB' }}
                />
                <span>
                  <strong>I certify</strong> that all statements made in this application are complete and accurate, I am authorized to sign on behalf of <strong>{data.client_name}</strong>, and I agree that my electronic signature carries the same legal effect as a handwritten signature.
                </span>
              </label>

              {submitError && (
                <div style={{ marginTop: '14px', padding: '10px 14px', borderRadius: '8px', background: '#FEF2F2', border: '1px solid #FECACA', color: '#991B1B', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <AlertCircle size={16} />
                  <span>{submitError}</span>
                </div>
              )}

              <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '18px' }}>
                <button
                  type="submit"
                  disabled={submitting}
                  className="btn btn-primary"
                  style={{ padding: '11px 24px', fontSize: '14.5px', fontWeight: 700, display: 'inline-flex', alignItems: 'center', gap: '8px' }}
                >
                  <CheckCircle2 size={17} />
                  <span>{submitting ? 'Sealing Signed PDF...' : 'Sign & Submit Application'}</span>
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
