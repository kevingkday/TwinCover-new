import React, { useState, useEffect, useMemo } from 'react';
import {
  Building2,
  Search,
  Mail,
  Phone,
  ExternalLink,
  FileText,
  BookOpen,
  Users,
  Sparkles,
  Download,
  Eye,
  Copy,
  Check,
  AlertTriangle,
  ShieldCheck,
  Send,
  Layers,
} from 'lucide-react';
import { carriersApi } from '../api/carriersApi';
import {
  buildEmailComposeUrl,
  getPreferredEmailClient,
  isExternalWebmail,
} from '../utils/emailCompose';

const SPECIALTY_LABELS = {
  all: 'All Risk Lines',
  general_commercial: 'General Commercial / Property',
  construction: 'Construction & Trades',
  marine: 'Marine & Watercraft',
  cyber_ai: 'Cyber, Tech & Professional',
  environmental: 'Environmental & Pollution',
};

const QUICK_QUESTIONS = [
  'Is sewer back-up covered on Premier commercial property, and what form applies?',
  'What are the submission emails and underwriters for General Commercial Property?',
  'What earthquake or flood endorsements does Premier offer for commercial property?',
  'What marine pleasurecraft or commercial vessel applications does Premier have?',
];

export default function CarrierLibrary({ onNavigate }) {
  const [carriers, setCarriers] = useState([]);
  const [selectedCarrierId, setSelectedCarrierId] = useState(null);
  const [products, setProducts] = useState([]);
  const [selectedProductId, setSelectedProductId] = useState(null);
  const [productDetail, setProductDetail] = useState(null);

  const [searchQuery, setSearchQuery] = useState('');
  const [specialtyFilter, setSpecialtyFilter] = useState('all');

  const [loadingCarriers, setLoadingCarriers] = useState(true);
  const [loadingProducts, setLoadingProducts] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState(null);
  const [copiedKey, setCopiedKey] = useState(null);

  // Coverage Q&A state
  const [question, setQuestion] = useState('');
  const [scopeToProduct, setScopeToProduct] = useState(false);
  const [asking, setAsking] = useState(false);
  const [qaResult, setQaResult] = useState(null);
  const [qaError, setQaError] = useState(null);

  useEffect(() => {
    loadCarriers();
  }, []);

  useEffect(() => {
    if (selectedCarrierId) {
      loadProducts(selectedCarrierId);
    }
  }, [selectedCarrierId]);

  useEffect(() => {
    if (selectedProductId) {
      loadProductDetail(selectedProductId);
    } else {
      setProductDetail(null);
    }
  }, [selectedProductId]);

  const loadCarriers = async () => {
    setLoadingCarriers(true);
    setError(null);
    try {
      const list = await carriersApi.listCarriers();
      setCarriers(list || []);
      if (list && list.length > 0) {
        setSelectedCarrierId(list[0].id);
      }
    } catch (err) {
      setError(err?.message || 'Failed to load carriers.');
    } finally {
      setLoadingCarriers(false);
    }
  };

  const loadProducts = async (carrierId) => {
    setLoadingProducts(true);
    try {
      const list = await carriersApi.searchProducts({ carrierId });
      setProducts(list || []);
      if (list && list.length > 0) {
        // Default to General Commercial Property if present, otherwise first product
        const gcp = list.find((p) => p.slug === 'general-commercial-property');
        setSelectedProductId(gcp ? gcp.id : list[0].id);
      } else {
        setSelectedProductId(null);
      }
    } catch (err) {
      setError(err?.message || 'Failed to load carrier products.');
    } finally {
      setLoadingProducts(false);
    }
  };

  const loadProductDetail = async (productId) => {
    setLoadingDetail(true);
    try {
      const detail = await carriersApi.getProductDetail(productId);
      setProductDetail(detail);
    } catch (err) {
      console.error('Failed to load product detail:', err);
    } finally {
      setLoadingDetail(false);
    }
  };

  const selectedCarrier = useMemo(
    () => carriers.find((c) => c.id === selectedCarrierId) || null,
    [carriers, selectedCarrierId]
  );

  const filteredProducts = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return products.filter((p) => {
      if (specialtyFilter !== 'all' && p.specialty_line !== specialtyFilter) {
        return false;
      }
      if (q) {
        const hay = `${p.name || ''} ${p.overview_text || ''} ${(p.target_risks || []).join(' ')} ${(p.submission_emails || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [products, searchQuery, specialtyFilter]);

  const handleCopy = (text, key) => {
    navigator.clipboard?.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 1800);
  };

  const handleAskCoverage = async (e, overrideQuestion = null) => {
    if (e) e.preventDefault();
    const q = (overrideQuestion ?? question).trim();
    if (!q) return;
    if (overrideQuestion) setQuestion(overrideQuestion);

    setAsking(true);
    setQaError(null);
    try {
      const res = await carriersApi.queryCoverage({
        question: q,
        carrierId: selectedCarrierId,
        productId: scopeToProduct && selectedProductId ? selectedProductId : null,
        topK: 6,
      });
      setQaResult(res);
    } catch (err) {
      setQaError(err?.message || 'Coverage query failed.');
    } finally {
      setAsking(false);
    }
  };

  return (
    <div style={{ maxWidth: '1320px', margin: '0 auto', padding: '24px 20px 48px', display: 'flex', flexDirection: 'column', gap: '20px' }}>
      {/* Page Header & Carrier Selector */}
      <div className="glass-panel" style={{ padding: '20px 24px' }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{ width: '42px', height: '42px', borderRadius: '11px', background: '#EFF6FF', border: '1px solid #BFDBFE', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#2563EB' }}>
              <Building2 size={22} />
            </div>
            <div>
              <h1 style={{ fontSize: '20px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Markets &amp; Carrier Knowledge Base
              </h1>
              <p style={{ fontSize: '13px', color: '#64748B', margin: '3px 0 0 0' }}>
                Browse carrier risk classes, fillable PDF applications, policy wordings, underwriter contacts, and ask coverage questions.
              </p>
            </div>
          </div>

          {selectedCarrier && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              {selectedCarrier.main_phone && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px', color: '#334155', background: '#F8FAFC', border: '1px solid #E2E8F0', padding: '5px 10px', borderRadius: '8px' }}>
                  <Phone size={13} color="#2563EB" />
                  {selectedCarrier.main_phone}
                </span>
              )}
              {selectedCarrier.portal_url && (
                <a
                  href={selectedCarrier.portal_url}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-secondary btn-sm"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none' }}
                >
                  <ExternalLink size={13} />
                  <span>Broker Portal</span>
                </a>
              )}
              {selectedCarrier.website && (
                <a
                  href={selectedCarrier.website}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-ghost btn-sm"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none' }}
                >
                  <ExternalLink size={13} />
                  <span>Carrier Site</span>
                </a>
              )}
            </div>
          )}
        </div>

        {/* Carrier Pills */}
        {loadingCarriers ? (
          <div style={{ marginTop: '14px', fontSize: '13px', color: '#64748B' }}>Loading carriers...</div>
        ) : carriers.length === 0 ? (
          <div style={{ marginTop: '14px', padding: '14px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0', fontSize: '13px', color: '#475569' }}>
            No carriers imported yet. Run <code>python backend/import_premier.py</code> to ingest Premier Group&apos;s catalog.
          </div>
        ) : (
          <div style={{ display: 'flex', gap: '10px', marginTop: '16px', flexWrap: 'wrap' }}>
            {carriers.map((c) => {
              const active = c.id === selectedCarrierId;
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => setSelectedCarrierId(c.id)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '10px',
                    padding: '10px 14px',
                    borderRadius: '10px',
                    border: active ? '1.5px solid #2563EB' : '1px solid #E2E8F0',
                    background: active ? '#EFF6FF' : '#FFFFFF',
                    cursor: 'pointer',
                    textAlign: 'left',
                  }}
                >
                  <div>
                    <div style={{ fontSize: '13.5px', fontWeight: 700, color: active ? '#1D4ED8' : '#0F172A' }}>
                      {c.name}
                    </div>
                    <div style={{ fontSize: '11.5px', color: '#64748B', marginTop: '2px' }}>
                      {c.product_count} Products • {c.application_count} Fillable Apps • {c.wording_count} Wordings
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {error && (
          <div style={{ marginTop: '12px', padding: '10px 12px', borderRadius: '8px', background: '#FEF2F2', border: '1px solid #FECACA', color: '#991B1B', fontSize: '13px' }}>
            {error}
          </div>
        )}
      </div>

      {/* Coverage & Underwriting Q&A Panel */}
      {selectedCarrier && (
        <div className="glass-panel" style={{ padding: '18px 22px', borderLeft: '4px solid #2563EB' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px', marginBottom: '10px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <Sparkles size={17} color="#2563EB" />
              <h2 style={{ fontSize: '15px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Ask {selectedCarrier.name} Coverage &amp; Underwriting AI
              </h2>
            </div>
            {productDetail && (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px', color: '#475569', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={scopeToProduct}
                  onChange={(e) => setScopeToProduct(e.target.checked)}
                  style={{ accentColor: '#2563EB' }}
                />
                <span>Scope to <strong>{productDetail.name}</strong> only</span>
              </label>
            )}
          </div>

          <form onSubmit={handleAskCoverage} style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <input
              type="text"
              className="form-input"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={`Ask about ${selectedCarrier.name} wordings, endorsements, appetite, or underwriter contacts...`}
              style={{ flex: 1, minWidth: '260px', fontSize: '13px' }}
            />
            <button
              type="submit"
              disabled={asking || !question.trim()}
              className="btn btn-primary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '0 16px' }}
            >
              <Send size={14} />
              <span>{asking ? 'Searching Wordings...' : 'Ask Coverage AI'}</span>
            </button>
          </form>

          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' }}>
            {QUICK_QUESTIONS.map((qq) => (
              <button
                key={qq}
                type="button"
                onClick={() => handleAskCoverage(null, qq)}
                style={{
                  fontSize: '11px',
                  color: '#334155',
                  background: '#F8FAFC',
                  border: '1px solid #E2E8F0',
                  borderRadius: '999px',
                  padding: '4px 10px',
                  cursor: 'pointer',
                }}
              >
                {qq}
              </button>
            ))}
          </div>

          {qaError && (
            <div style={{ marginTop: '10px', padding: '8px 12px', borderRadius: '8px', background: '#FEF2F2', border: '1px solid #FECACA', color: '#991B1B', fontSize: '12.5px' }}>
              {qaError}
            </div>
          )}

          {qaResult && (
            <div style={{ marginTop: '14px', padding: '14px 16px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #DBEAFE' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '8px' }}>
                <span style={{ fontSize: '11.5px', fontWeight: 700, color: '#1D4ED8', textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                  Grounded Coverage Answer
                </span>
                <span style={{ fontSize: '11px', color: '#64748B' }}>Model: {qaResult.model_used}</span>
              </div>
              <div style={{ fontSize: '13.5px', color: '#0F172A', lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>
                {qaResult.answer}
              </div>

              {qaResult.citations && qaResult.citations.length > 0 && (
                <div style={{ marginTop: '12px', paddingTop: '10px', borderTop: '1px solid #E2E8F0' }}>
                  <div style={{ fontSize: '11.5px', fontWeight: 700, color: '#475569', marginBottom: '6px' }}>
                    Sources &amp; Wordings Cited ({qaResult.citations.length})
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '8px' }}>
                    {qaResult.citations.map((cit, idx) => (
                      <div key={idx} style={{ padding: '8px 10px', borderRadius: '8px', background: '#FFFFFF', border: '1px solid #E2E8F0', fontSize: '12px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '6px' }}>
                          <strong style={{ color: '#0F172A', fontSize: '12px' }}>
                            {cit.form_code ? `Form #${cit.form_code} — ` : ''}{cit.title}
                          </strong>
                          {cit.wording_id && (
                            <button
                              type="button"
                              onClick={() => carriersApi.openWordingPdfInNewTab(cit.wording_id)}
                              className="btn btn-ghost btn-sm"
                              style={{ padding: '2px 6px', fontSize: '11px', color: '#2563EB' }}
                              title="Open wording PDF"
                            >
                              <Eye size={12} />
                            </button>
                          )}
                        </div>
                        <div style={{ fontSize: '11px', color: '#64748B', marginTop: '3px', lineHeight: 1.45 }}>
                          {cit.excerpt?.slice(0, 180)}...
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Two-Column Product Directory + Product Dossier */}
      {selectedCarrier && (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(300px, 370px) 1fr', gap: '18px', alignItems: 'start' }}>
          {/* Left: Product List */}
          <div className="glass-panel" style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13.5px', fontWeight: 700, color: '#0F172A' }}>
                <Layers size={15} color="#2563EB" />
                <span>Risk Classes ({filteredProducts.length})</span>
              </div>
            </div>

            <div style={{ position: 'relative' }}>
              <Search size={14} color="#64748B" style={{ position: 'absolute', left: '10px', top: '50%', transform: 'translateY(-50%)' }} />
              <input
                type="text"
                className="form-input"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search risks (Property, Marine, Contractors...)"
                style={{ fontSize: '12.5px', padding: '7px 10px 7px 30px', width: '100%' }}
              />
            </div>

            <select
              className="form-select"
              value={specialtyFilter}
              onChange={(e) => setSpecialtyFilter(e.target.value)}
              style={{ fontSize: '12.5px', padding: '6px 10px' }}
            >
              {Object.entries(SPECIALTY_LABELS).map(([k, label]) => (
                <option key={k} value={k}>{label}</option>
              ))}
            </select>

            <div style={{ maxHeight: '640px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '6px', paddingRight: '2px' }}>
              {loadingProducts ? (
                <div style={{ padding: '16px', fontSize: '12.5px', color: '#64748B', textAlign: 'center' }}>Loading products...</div>
              ) : filteredProducts.length === 0 ? (
                <div style={{ padding: '16px', fontSize: '12.5px', color: '#64748B', textAlign: 'center' }}>No matching products.</div>
              ) : (
                filteredProducts.map((p) => {
                  const active = p.id === selectedProductId;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => setSelectedProductId(p.id)}
                      style={{
                        textAlign: 'left',
                        padding: '10px 12px',
                        borderRadius: '9px',
                        border: active ? '1.5px solid #2563EB' : '1px solid #E2E8F0',
                        background: active ? '#EFF6FF' : '#FFFFFF',
                        cursor: 'pointer',
                      }}
                    >
                      <div style={{ fontSize: '13px', fontWeight: active ? 700 : 600, color: active ? '#1D4ED8' : '#0F172A' }}>
                        {p.name}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '4px', fontSize: '11px', color: '#64748B', flexWrap: 'wrap' }}>
                        <span>{p.application_count} apps</span>
                        <span>•</span>
                        <span>{p.wording_count} wordings</span>
                        {p.underwriters?.length > 0 && (
                          <>
                            <span>•</span>
                            <span>{p.underwriters.length} UW</span>
                          </>
                        )}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Right: Product Dossier */}
          <div className="glass-panel" style={{ padding: '20px 24px', minHeight: '420px' }}>
            {loadingDetail ? (
              <div style={{ padding: '24px', fontSize: '13px', color: '#64748B' }}>Loading product dossier...</div>
            ) : !productDetail ? (
              <div style={{ padding: '24px', fontSize: '13px', color: '#64748B' }}>Select a product on the left to inspect its applications, wordings, submission emails, and underwriter contacts.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
                {/* Product Header */}
                <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px', borderBottom: '1px solid #E2E8F0', paddingBottom: '14px' }}>
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                      <h2 style={{ fontSize: '18px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                        {productDetail.name}
                      </h2>
                      <span className="badge badge-verified" style={{ fontSize: '11px' }}>
                        {SPECIALTY_LABELS[productDetail.specialty_line] || productDetail.specialty_line}
                      </span>
                    </div>
                    {productDetail.excluded_territories && (
                      <div style={{ marginTop: '8px', display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '4px 10px', borderRadius: '6px', background: '#FEF3C7', border: '1px solid #FDE68A', color: '#92400E', fontSize: '12px', fontWeight: 600 }}>
                        <AlertTriangle size={13} />
                        <span>{productDetail.excluded_territories}</span>
                      </div>
                    )}
                  </div>
                  <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    {productDetail.source_url && (
                      <a
                        href={productDetail.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="btn btn-secondary btn-sm"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none' }}
                      >
                        <ExternalLink size={13} />
                        <span>Product Page</span>
                      </a>
                    )}
                    {onNavigate && (
                      <button
                        type="button"
                        onClick={() => onNavigate('copilot')}
                        className="btn btn-primary btn-sm"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                      >
                        <ShieldCheck size={14} />
                        <span>Open in Pre-Bind Copilot</span>
                      </button>
                    )}
                  </div>
                </div>

                {/* Submission Emails + Underwriter Contacts */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '14px' }}>
                  <div style={{ padding: '12px 14px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
                      <Mail size={14} color="#2563EB" />
                      <span>Submission &amp; Processing Emails</span>
                    </div>
                    {productDetail.submission_emails?.length > 0 ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        {productDetail.submission_emails.map((email) => {
                          const provider = getPreferredEmailClient();
                          const href = buildEmailComposeUrl({
                            to: email,
                            subject: `New Submission — ${productDetail.name}`,
                            provider,
                          });
                          return (
                            <div key={email} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '6px', fontSize: '12.5px' }}>
                              <a
                                href={href}
                                target={isExternalWebmail(provider) ? '_blank' : undefined}
                                rel={isExternalWebmail(provider) ? 'noreferrer' : undefined}
                                style={{ color: '#2563EB', fontWeight: 600, textDecoration: 'none', wordBreak: 'break-all' }}
                              >
                                {email}
                              </a>
                              <button
                                type="button"
                                onClick={() => handleCopy(email, email)}
                                className="btn btn-ghost btn-sm"
                                style={{ padding: '3px 6px' }}
                                title="Copy email"
                              >
                                {copiedKey === email ? <Check size={13} color="#16A34A" /> : <Copy size={13} />}
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div style={{ fontSize: '12px', color: '#64748B' }}>No direct submission email listed on product page.</div>
                    )}
                  </div>

                  <div style={{ padding: '12px 14px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
                      <Users size={14} color="#2563EB" />
                      <span>Underwriter Contacts ({productDetail.underwriters?.length || 0})</span>
                    </div>
                    {productDetail.underwriters?.length > 0 ? (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                        {productDetail.underwriters.map((uw, idx) => (
                          <a
                            key={idx}
                            href={uw.profile_url || '#'}
                            target="_blank"
                            rel="noreferrer"
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '4px',
                              padding: '4px 9px',
                              borderRadius: '999px',
                              background: '#FFFFFF',
                              border: '1px solid #CBD5E1',
                              fontSize: '12px',
                              color: '#0F172A',
                              textDecoration: 'none',
                              fontWeight: 600,
                            }}
                          >
                            <span>{uw.name}</span>
                            {uw.office && <span style={{ color: '#64748B', fontWeight: 400 }}>({uw.office})</span>}
                          </a>
                        ))}
                      </div>
                    ) : (
                      <div style={{ fontSize: '12px', color: '#64748B' }}>No named underwriters listed on this product page.</div>
                    )}
                  </div>
                </div>

                {/* Linked Fillable Applications */}
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
                    <FileText size={15} color="#2563EB" />
                    <span>Fillable PDF Applications ({productDetail.applications?.length || 0})</span>
                  </div>
                  {productDetail.applications?.length > 0 ? (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                      {productDetail.applications.map((app) => (
                        <div
                          key={app.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: '10px',
                            padding: '9px 12px',
                            borderRadius: '8px',
                            background: '#FFFFFF',
                            border: '1px solid #E2E8F0',
                          }}
                        >
                          <div>
                            <div style={{ fontSize: '13px', fontWeight: 600, color: '#0F172A' }}>{app.name}</div>
                            <div style={{ fontSize: '11.5px', color: '#64748B' }}>{app.filename}</div>
                          </div>
                          <span className="badge badge-verified" style={{ fontSize: '11px', whiteSpace: 'nowrap' }}>
                            {app.field_count} fillable fields
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div style={{ fontSize: '12.5px', color: '#64748B', padding: '10px 12px', borderRadius: '8px', background: '#F8FAFC', border: '1px dashed #CBD5E1' }}>
                      No product-specific application linked here — all 204 Premier fillable applications are searchable directly inside any deal&apos;s Renewal Fill &amp; Sign panel.
                    </div>
                  )}
                </div>

                {/* Linked Policy Wordings & Endorsements */}
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
                    <BookOpen size={15} color="#2563EB" />
                    <span>Policy Wordings, Endorsements &amp; Fact Sheets ({productDetail.wordings?.length || 0})</span>
                  </div>
                  {productDetail.wordings?.length > 0 ? (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                      {productDetail.wordings.map((w) => (
                        <div
                          key={w.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: '10px',
                            padding: '9px 12px',
                            borderRadius: '8px',
                            background: '#FFFFFF',
                            border: '1px solid #E2E8F0',
                            flexWrap: 'wrap',
                          }}
                        >
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div style={{ fontSize: '13px', fontWeight: 600, color: '#0F172A' }}>
                              {w.form_code ? <span style={{ color: '#2563EB', marginRight: '6px' }}>[{w.form_code}]</span> : null}
                              {w.title}
                            </div>
                            <div style={{ fontSize: '11px', color: '#64748B', marginTop: '2px' }}>
                              {w.document_type} • {w.page_count} page{w.page_count === 1 ? '' : 's'}
                              {w.indexed_in_rag ? ' • Indexed for AI Coverage Q&A' : ' • PDF stored (scanned image)'}
                            </div>
                          </div>
                          <div style={{ display: 'flex', gap: '6px' }}>
                            <button
                              type="button"
                              onClick={() => carriersApi.openWordingPdfInNewTab(w.id)}
                              className="btn btn-secondary btn-sm"
                              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '11.5px' }}
                            >
                              <Eye size={13} />
                              <span>View</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => carriersApi.downloadWordingPdf(w.id, w.filename)}
                              className="btn btn-ghost btn-sm"
                              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '11.5px' }}
                            >
                              <Download size={13} />
                              <span>PDF</span>
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div style={{ fontSize: '12.5px', color: '#64748B' }}>No wordings linked on this product page.</div>
                  )}
                </div>

                {/* Target Risks / Appetite Overview */}
                {(productDetail.target_risks?.length > 0 || productDetail.overview_text) && (
                  <div>
                    <div style={{ fontSize: '13.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
                      Target Risks &amp; Program Highlights
                    </div>
                    {productDetail.target_risks?.length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginBottom: '10px' }}>
                        {productDetail.target_risks.map((risk, idx) => (
                          <span
                            key={idx}
                            style={{
                              fontSize: '11.5px',
                              color: '#334155',
                              background: '#F1F5F9',
                              padding: '4px 9px',
                              borderRadius: '6px',
                            }}
                          >
                            {risk}
                          </span>
                        ))}
                      </div>
                    )}
                    {productDetail.overview_text && (
                      <div style={{ fontSize: '12.5px', color: '#475569', lineHeight: 1.6, whiteSpace: 'pre-wrap', background: '#F8FAFC', padding: '12px 14px', borderRadius: '8px', border: '1px solid #E2E8F0', maxHeight: '220px', overflowY: 'auto' }}>
                        {productDetail.overview_text}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
