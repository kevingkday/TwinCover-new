import React, { useState, useEffect, useMemo } from 'react';
import {
  FileText,
  PenTool,
  Upload,
  FolderOpen,
  Copy,
  Check,
  ExternalLink,
  Download,
  XCircle,
  CheckCircle2,
  Clock,
  Mail,
  Save,
  Send,
  Trash2,
  AlertCircle,
  AlertTriangle,
  List,
  FileCheck2,
  Search,
  Sparkles,
} from 'lucide-react';
import { esignApi } from '../api/esignApi';
import InteractivePdfFormEditor from './InteractivePdfFormEditor';
import {
  EMAIL_CLIENT_OPTIONS,
  buildEmailComposeUrl,
  getPreferredEmailClient,
  isExternalWebmail,
  setPreferredEmailClient,
} from '../utils/emailCompose';

export default function RenewalSignPanel({ submission, onSubmissionRefresh }) {
  const [templates, setTemplates] = useState([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState('');
  const [templateSearch, setTemplateSearch] = useState('');
  const [templateCarrierFilter, setTemplateCarrierFilter] = useState('all');
  const [templateSpecialtyFilter, setTemplateSpecialtyFilter] = useState('all');
  const [requests, setRequests] = useState([]);
  const [loading, setLoading] = useState(true);

  const uniqueCarriers = useMemo(() => {
    const set = new Set();
    for (const t of templates) {
      if (t.carrier_name) set.add(t.carrier_name);
    }
    return Array.from(set).sort();
  }, [templates]);

  const filteredTemplates = useMemo(() => {
    const q = templateSearch.trim().toLowerCase();
    return templates.filter((t) => {
      if (templateCarrierFilter !== 'all' && (t.carrier_name || '') !== templateCarrierFilter) {
        return false;
      }
      if (templateSpecialtyFilter !== 'all' && (t.specialty_line || '') !== templateSpecialtyFilter) {
        return false;
      }
      if (q) {
        const hay = `${t.name || ''} ${t.carrier_name || ''} ${t.filename || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [templates, templateSearch, templateCarrierFilter, templateSpecialtyFilter]);

  const selectedTemplateObj = useMemo(
    () => templates.find((t) => String(t.id) === String(selectedTemplateId)) || null,
    [templates, selectedTemplateId]
  );

  // Active in-PDF editing session
  const [selectedReq, setSelectedReq] = useState(null);
  const [editorMode, setEditorMode] = useState('pdf'); // 'pdf' | 'list'
  const [fieldValues, setFieldValues] = useState({});
  const [editMeta, setEditMeta] = useState({
    title: '',
    signer_name: '',
    signer_email: '',
    signer_position: '',
    broker_note: '',
  });

  // Upload new carrier PDF state
  const [blankPdf, setBlankPdf] = useState(null);
  const [saveAsTemplate, setSaveAsTemplate] = useState(true);
  const [templateName, setTemplateName] = useState('');
  const [carrierName, setCarrierName] = useState('');

  // Proposed Summary of Coverage generator from any Quote PDF in Evidence Vault
  const pdfVaultArtifacts = useMemo(() => {
    const arts = [...(submission?.evidence_artifacts || [])]
      .filter((a) => {
        const fname = (a.metadata_json?.original_filename || '').toLowerCase();
        return a.artifact_type === 'pdf' || fname.endsWith('.pdf');
      })
      .sort((a, b) => (b.id || 0) - (a.id || 0));
    return arts;
  }, [submission?.evidence_artifacts]);

  const [selectedQuoteArtifactId, setSelectedQuoteArtifactId] = useState('');
  const [proposalBrokerageFee, setProposalBrokerageFee] = useState('');
  const [proposalCustomNotes, setProposalCustomNotes] = useState('');
  const [proposalReviewOnly, setProposalReviewOnly] = useState(true);
  const [generatingProposal, setGeneratingProposal] = useState(false);
  const [proposalElapsedSec, setProposalElapsedSec] = useState(0);
  const [proposalProgress, setProposalProgress] = useState({
    stage: 'preprocessing',
    progress: 0,
    stageLabel: '',
  });

  useEffect(() => {
    if (pdfVaultArtifacts.length === 0) {
      setSelectedQuoteArtifactId('');
      return;
    }
    const stillExists = pdfVaultArtifacts.some((a) => String(a.id) === String(selectedQuoteArtifactId));
    if (!stillExists) {
      const preferred =
        pdfVaultArtifacts.find((a) =>
          (a.metadata_json?.original_filename || '').toLowerCase().includes('quote')
        ) || pdfVaultArtifacts[0];
      setSelectedQuoteArtifactId(String(preferred.id));
    }
  }, [pdfVaultArtifacts]);

  const handleGenerateProposalFromQuote = async (e) => {
    e.preventDefault();
    if (!selectedQuoteArtifactId) {
      setError('Please select a carrier quote PDF from the Evidence Vault.');
      return;
    }
    setGeneratingProposal(true);
    setProposalElapsedSec(0);
    setProposalProgress({
      stage: 'preprocessing',
      progress: 8,
      stageLabel: 'Loading carrier quote PDF from Evidence Vault...',
    });
    setError(null);
    setSuccessMsg(null);
    const tickTimer = setInterval(() => {
      setProposalElapsedSec((s) => s + 1);
    }, 1000);
    try {
      const feeNum = parseFloat(String(proposalBrokerageFee || '0').replace(/[^0-9.]/g, '')) || 0;
      const created = await esignApi.generateProposalFromQuote(
        submission.id,
        {
          quote_artifact_id: Number(selectedQuoteArtifactId),
          brokerage_fee: feeNum,
          custom_instructions: proposalCustomNotes.trim() || null,
          review_only: proposalReviewOnly,
          mode: proposalReviewOnly ? 'review_draft' : 'bind_ready',
        },
        {
          onProgress: (info) => {
            if (typeof info === 'number') {
              setProposalElapsedSec(info);
            } else if (info && typeof info === 'object') {
              setProposalProgress({
                stage: info.stage || 'extracting',
                progress: info.progress ?? 35,
                stageLabel: info.stageLabel || 'Analyzing carrier quote...',
              });
            }
          },
        }
      );
      await loadTemplatesAndRequests();
      syncSelectedRequest(created);
      setEditorMode('pdf');
      const flagCount = Array.isArray(created?.broker_review_flags) ? created.broker_review_flags.length : 0;
      setSuccessMsg(
        proposalReviewOnly
          ? `Generated Draft for Review Only PDF (signature page omitted)${flagCount ? ` with ${flagCount} broker-only E&O review flag(s) shown below` : ''}.`
          : `Generated Bind-Ready Proposed Summary of Coverage & Instructions to Bind${flagCount ? ` with ${flagCount} broker-only E&O review flag(s) shown below` : ''}. Review below and click Copy Client Link or Email Client when ready.`
      );
    } catch (err) {
      setError(err.message || 'Failed to generate Proposed Summary of Coverage.');
    } finally {
      clearInterval(tickTimer);
      setGeneratingProposal(false);
    }
  };

  const [showAdvisoryFlags, setShowAdvisoryFlags] = useState(false);
  const [showAuditDetails, setShowAuditDetails] = useState(false);
  const [showDismissedAudit, setShowDismissedAudit] = useState(false);
  const [selectedAuditIds, setSelectedAuditIds] = useState([]);
  const [auditIssueNotes, setAuditIssueNotes] = useState({});
  const [applyingAuditAction, setApplyingAuditAction] = useState(false);
  const [regeneratingPdf, setRegeneratingPdf] = useState(false);
  const [pdfVersion, setPdfVersion] = useState(0);
  const [proposalMetaEdit, setProposalMetaEdit] = useState({
    named_insured: '',
    policy_term_start: '',
    policy_term_end: '',
    carrier_name: '',
    quote_or_policy_ref: '',
    mode: 'review_draft',
  });
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [sendingSignuDoc, setSendingSignuDoc] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [copiedKey, setCopiedKey] = useState(null);
  const [emailProvider, setEmailProvider] = useState(() => getPreferredEmailClient());

  const loadTemplatesAndRequests = async () => {
    if (!submission?.id) return;
    setLoading(true);
    try {
      const [tmpls, reqs] = await Promise.all([
        esignApi.listTemplates().catch(() => []),
        esignApi.listRequests(submission.id).catch(() => []),
      ]);
      setTemplates(tmpls || []);
      setRequests(reqs || []);
      if (selectedReq) {
        const refreshed = (reqs || []).find((r) => r.id === selectedReq.id);
        if (refreshed) {
          syncSelectedRequest(refreshed);
        }
      }
    } catch (err) {
      console.error('Failed to load carrier forms/requests:', err);
    } finally {
      setLoading(false);
    }
  };

  const syncSelectedRequest = (req) => {
    setSelectedReq(req);
    const vals = {};
    for (const f of req?.fields || []) {
      vals[f.name] = (req?.filled_values && req.filled_values[f.name] !== undefined)
        ? req.filled_values[f.name]
        : (f.value ?? (f.field_type === 'checkbox' ? false : ''));
    }
    setFieldValues(vals);
    setEditMeta({
      title: req?.title || '',
      signer_name: req?.signer_name || '',
      signer_email: req?.signer_email || '',
      signer_position: req?.signer_position || '',
      broker_note: req?.broker_note || '',
    });
    setShowAdvisoryFlags(false);
    setShowAuditDetails(false);
    setShowDismissedAudit(false);
    setSelectedAuditIds([]);
    setAuditIssueNotes({});
    if (req?.proposal_metadata) {
      setProposalMetaEdit({
        named_insured: req.proposal_metadata.named_insured || '',
        policy_term_start: req.proposal_metadata.policy_term_start || '',
        policy_term_end: req.proposal_metadata.policy_term_end || '',
        carrier_name: req.proposal_metadata.carrier_name || '',
        quote_or_policy_ref: req.proposal_metadata.quote_or_policy_ref || '',
        mode: req.proposal_metadata.mode || 'review_draft',
      });
    }
  };

  const handleRegenerateProposalPdf = async () => {
    if (!selectedReq) return;
    setRegeneratingPdf(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const updated = await esignApi.regenerateProposalPdf(selectedReq.id, {
        named_insured: proposalMetaEdit.named_insured,
        policy_term_start: proposalMetaEdit.policy_term_start,
        policy_term_end: proposalMetaEdit.policy_term_end,
        carrier_name: proposalMetaEdit.carrier_name,
        quote_or_policy_ref: proposalMetaEdit.quote_or_policy_ref,
        mode: proposalMetaEdit.mode,
      });
      syncSelectedRequest(updated);
      setPdfVersion((v) => v + 1);
      await loadTemplatesAndRequests();
      setSuccessMsg('Instantly regenerated PDF with your updated metadata (no AI re-run required).');
    } catch (err) {
      setError(err.message || 'Failed to regenerate PDF.');
    } finally {
      setRegeneratingPdf(false);
    }
  };

  const handleToggleAuditSelect = (issueId) => {
    setSelectedAuditIds((prev) =>
      prev.includes(issueId) ? prev.filter((id) => id !== issueId) : [...prev, issueId]
    );
  };

  const handleDismissAuditIssues = async (issueIds = []) => {
    if (!selectedReq) return;
    setApplyingAuditAction(true);
    setError(null);
    try {
      const updated = await esignApi.applyAuditActions(selectedReq.id, {
        action: 'dismiss',
        issue_ids: issueIds,
        per_issue_notes: auditIssueNotes,
      });
      syncSelectedRequest(updated);
      await loadTemplatesAndRequests();
      setSuccessMsg(
        issueIds.length === 1
          ? 'Dismissed audit item and logged in E&O audit trail.'
          : 'Dismissed remaining audit items and logged in E&O audit trail.'
      );
    } catch (err) {
      setError(err.message || 'Failed to dismiss audit item.');
    } finally {
      setApplyingAuditAction(false);
    }
  };

  const handleReopenAuditIssue = async (issueId) => {
    if (!selectedReq) return;
    setApplyingAuditAction(true);
    setError(null);
    try {
      const updated = await esignApi.applyAuditActions(selectedReq.id, {
        action: 'reopen',
        issue_ids: [issueId],
      });
      syncSelectedRequest(updated);
      await loadTemplatesAndRequests();
    } catch (err) {
      setError(err.message || 'Failed to restore audit item.');
    } finally {
      setApplyingAuditAction(false);
    }
  };

  const handleApplySelectedAuditFixes = async () => {
    if (!selectedReq || selectedAuditIds.length === 0) return;
    setApplyingAuditAction(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const count = selectedAuditIds.length;
      const updated = await esignApi.applyAuditActions(selectedReq.id, {
        action: 'apply_fixes',
        issue_ids: selectedAuditIds,
        per_issue_notes: auditIssueNotes,
      });
      syncSelectedRequest(updated);
      setPdfVersion((v) => v + 1);
      await loadTemplatesAndRequests();
      setSuccessMsg(`Applied targeted AI fix for ${count} selected E&O item${count === 1 ? '' : 's'} and refreshed the PDF preview.`);
    } catch (err) {
      setError(err.message || 'Failed to apply selected fixes.');
    } finally {
      setApplyingAuditAction(false);
    }
  };

  useEffect(() => {
    setSelectedReq(null);
    setSuccessMsg(null);
    setError(null);
    loadTemplatesAndRequests();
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

  const handleOpenFromTemplate = async () => {
    if (!selectedTemplateId) return;
    setCreating(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const created = await esignApi.createRequest(submission.id, {
        templateId: Number(selectedTemplateId),
      });
      await loadTemplatesAndRequests();
      syncSelectedRequest(created);
      setEditorMode('pdf');
      setSuccessMsg('Loaded saved carrier form and auto-filled known client & prior-year values.');
    } catch (err) {
      setError(err.message || 'Failed to open carrier form template.');
    } finally {
      setCreating(false);
    }
  };

  const handleUploadNewForm = async (e) => {
    e.preventDefault();
    if (!blankPdf) {
      setError('Please choose a blank fillable carrier PDF.');
      return;
    }
    setCreating(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const created = await esignApi.createRequest(submission.id, {
        blankPdf,
        saveAsTemplate,
        templateName: templateName.trim(),
        carrierName: carrierName.trim(),
      });
      setBlankPdf(null);
      setTemplateName('');
      setCarrierName('');
      await loadTemplatesAndRequests();
      syncSelectedRequest(created);
      setEditorMode('pdf');
      setSuccessMsg(
        saveAsTemplate
          ? 'Carrier PDF loaded and saved to your reusable Carrier Form Library.'
          : 'Carrier PDF loaded and ready to fill directly on screen.'
      );
    } catch (err) {
      setError(err.message || 'Failed to load carrier PDF.');
    } finally {
      setCreating(false);
    }
  };

  const handleDeleteTemplate = async (templateId) => {
    if (!window.confirm('Remove this blank form from your Carrier Form Library?')) return;
    try {
      await esignApi.deleteTemplate(templateId);
      if (String(selectedTemplateId) === String(templateId)) {
        setSelectedTemplateId('');
      }
      await loadTemplatesAndRequests();
    } catch (err) {
      setError(err.message || 'Failed to delete template.');
    }
  };

  const handleChangeFieldValue = (fieldName, value) => {
    setFieldValues((prev) => ({ ...prev, [fieldName]: value }));
    setSuccessMsg(null);
  };

  const handleSavePdfAndSyncDb = async ({ saveToVault = true, downloadMode = null } = {}) => {
    if (!selectedReq) return;
    setSaving(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await esignApi.saveCompletedPdf(selectedReq.id, {
        values: fieldValues,
        title: editMeta.title,
        signer_name: editMeta.signer_name,
        signer_email: editMeta.signer_email,
        signer_position: editMeta.signer_position,
        save_to_vault: saveToVault,
      });
      syncSelectedRequest(res.request);
      await loadTemplatesAndRequests();
      if (saveToVault && onSubmissionRefresh) {
        onSubmissionRefresh();
      }
      if (downloadMode) {
        const base = selectedReq.blank_pdf_filename.replace(/\.pdf$/i, '');
        const suffix = downloadMode === 'fillable' ? 'FILLABLE' : 'FOR_SIGNUDOC';
        await esignApi.downloadCompletedPdf(selectedReq.id, downloadMode, `${base}_${suffix}.pdf`);
        setSuccessMsg(`Saved values to database and downloaded ${base}_${suffix}.pdf.`);
      } else {
        setSuccessMsg('Saved all PDF values to database and archived completed PDF in Evidence Vault (ready for SignuDoc).');
      }
    } catch (err) {
      setError(err.message || 'Failed to save completed PDF.');
    } finally {
      setSaving(false);
    }
  };

  const handleSendToSignuDoc = async () => {
    if (!selectedReq) return;
    setSendingSignuDoc(true);
    setError(null);
    setSuccessMsg(null);
    try {
      // Save latest PDF edits to DB first
      await esignApi.saveCompletedPdf(selectedReq.id, {
        values: fieldValues,
        title: editMeta.title,
        signer_name: editMeta.signer_name,
        signer_email: editMeta.signer_email,
        signer_position: editMeta.signer_position,
        save_to_vault: true,
      });
      await esignApi.sendToSignuDoc(selectedReq.id);
      await loadTemplatesAndRequests();
      setSuccessMsg('Completed PDF sent to SignuDoc for client signature!');
    } catch (err) {
      setError(err.message || 'Failed to send to SignuDoc.');
    } finally {
      setSendingSignuDoc(false);
    }
  };

  const handleVoid = async (reqId) => {
    if (!window.confirm('Archive/void this form session?')) return;
    try {
      await esignApi.voidRequest(reqId);
      if (selectedReq?.id === reqId) {
        setSelectedReq(null);
      }
      await loadTemplatesAndRequests();
    } catch (err) {
      alert('Failed to void request: ' + (err.message || err));
    }
  };

  const handleCopyClientLink = async () => {
    if (!selectedReq) return;
    setSaving(true);
    setError(null);
    try {
      // Save any latest PDF edits to DB first so the client immediately sees them
      const res = await esignApi.saveCompletedPdf(selectedReq.id, {
        values: fieldValues,
        title: editMeta.title,
        signer_name: editMeta.signer_name,
        signer_email: editMeta.signer_email,
        signer_position: editMeta.signer_position,
        save_to_vault: false,
      });
      if (selectedReq.status === 'draft') {
        await esignApi.updateRequest(selectedReq.id, { status: 'sent' });
      }
      syncSelectedRequest(res.request);
      await loadTemplatesAndRequests();
      const url = getSignUrl(selectedReq);
      await handleCopy(url, `top_link_${selectedReq.id}`);
      setSuccessMsg(`Saved your edits and copied the client signing link (${url}). Email it to the client so they can edit directly on the PDF and sign.`);
    } catch (err) {
      setError(err.message || 'Failed to save & copy client link.');
    } finally {
      setSaving(false);
    }
  };

  const getMailtoHref = (req) => {
    const url = getSignUrl(req);
    return buildEmailComposeUrl({
      to: editMeta.signer_email || req.signer_email || '',
      subject: `Please Review & Sign: ${editMeta.title || req.title}`,
      body: `Hi ${editMeta.signer_name || req.signer_name || 'there'},\n\nPlease review, update any figures if needed, and electronically sign your renewal application directly on the form here (no login required):\n${url}\n\nThank you!`,
      provider: emailProvider,
    });
  };

  const getSignUrl = (req) => `${window.location.origin}/sign/${req.token}`;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
      {/* Top Card: Carrier Fillable Form Library + Upload */}
      <div className="glass-panel" style={{ padding: '20px 24px' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px', flexWrap: 'wrap', gap: '10px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div style={{ width: '34px', height: '34px', borderRadius: '9px', background: '#EFF6FF', border: '1px solid #BFDBFE', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#2563EB' }}>
              <FileCheck2 size={18} />
            </div>
            <div>
              <h3 style={{ fontSize: '16px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                Carrier Fillable PDF Forms &amp; SignuDoc Handoff
              </h3>
              <p style={{ fontSize: '12.5px', color: '#64748B', margin: '2px 0 0 0' }}>
                Select a saved carrier PDF (or upload a new one), fill values directly inside the PDF itself, save all answers to the database for next year, and send to SignuDoc for signature.
              </p>
            </div>
          </div>
          <span className="badge badge-verified" style={{ fontSize: '11px' }}>
            Direct PDF Editing • Auto-Saved to DB
          </span>
        </div>

        {error && (
          <div style={{ marginBottom: '14px', padding: '10px 12px', borderRadius: '8px', background: '#FEF2F2', border: '1px solid #FECACA', color: '#991B1B', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        {successMsg && (
          <div style={{ marginBottom: '14px', padding: '10px 12px', borderRadius: '8px', background: '#ECFDF5', border: '1px solid #A7F3D0', color: '#065F46', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <CheckCircle2 size={16} />
            <span>{successMsg}</span>
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: '16px' }}>
          {/* Option 1: Pick from Saved Carrier Form Library (Searchable) */}
          <div style={{ padding: '14px', borderRadius: '10px', background: '#F8FAFC', border: '1px solid #E2E8F0', display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '6px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12.5px', fontWeight: 700, color: '#0F172A' }}>
                <FolderOpen size={15} color="#2563EB" />
                <span>1. Pick from Saved Carrier Forms ({filteredTemplates.length} / {templates.length})</span>
              </div>
              {selectedTemplateObj && !selectedTemplateObj.is_shared && (
                <button
                  type="button"
                  onClick={() => handleDeleteTemplate(Number(selectedTemplateId))}
                  className="btn btn-ghost btn-sm"
                  style={{ color: '#DC2626', padding: '4px 6px' }}
                  title="Delete selected personal template from library"
                >
                  <Trash2 size={13} />
                </button>
              )}
            </div>

            {templates.length === 0 ? (
              <div style={{ fontSize: '12px', color: '#64748B', lineHeight: 1.5 }}>
                No carrier forms saved yet. Upload a blank carrier PDF on the right with <strong>Save to Library</strong> checked — next time you can open it in 1 click.
              </div>
            ) : (
              <>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '6px' }}>
                  <select
                    className="form-select"
                    value={templateCarrierFilter}
                    onChange={(e) => setTemplateCarrierFilter(e.target.value)}
                    style={{ fontSize: '12px', padding: '5px 8px' }}
                  >
                    <option value="all">All Carriers ({uniqueCarriers.length})</option>
                    {uniqueCarriers.map((c) => (
                      <option key={c} value={c}>{c}</option>
                    ))}
                  </select>
                  <select
                    className="form-select"
                    value={templateSpecialtyFilter}
                    onChange={(e) => setTemplateSpecialtyFilter(e.target.value)}
                    style={{ fontSize: '12px', padding: '5px 8px' }}
                  >
                    <option value="all">All Risk Lines</option>
                    <option value="general_commercial">General Commercial / Property</option>
                    <option value="construction">Construction &amp; Trades</option>
                    <option value="marine">Marine &amp; Watercraft</option>
                    <option value="cyber_ai">Cyber, Tech &amp; Professional</option>
                    <option value="environmental">Environmental &amp; Pollution</option>
                  </select>
                </div>

                <div style={{ position: 'relative' }}>
                  <Search size={13} color="#64748B" style={{ position: 'absolute', left: '9px', top: '50%', transform: 'translateY(-50%)' }} />
                  <input
                    type="text"
                    className="form-input"
                    value={templateSearch}
                    onChange={(e) => setTemplateSearch(e.target.value)}
                    placeholder="Search forms by risk (e.g. Contractors, Marine, Homeowners, Cyber)..."
                    style={{ fontSize: '12px', padding: '6px 8px 6px 28px', width: '100%' }}
                  />
                </div>

                <div
                  style={{
                    maxHeight: '165px',
                    overflowY: 'auto',
                    borderRadius: '8px',
                    border: '1px solid #E2E8F0',
                    background: '#FFFFFF',
                  }}
                >
                  {filteredTemplates.length === 0 ? (
                    <div style={{ padding: '12px', fontSize: '12px', color: '#64748B', textAlign: 'center' }}>
                      No matching carrier forms. Try clearing the search or filter.
                    </div>
                  ) : (
                    filteredTemplates.slice(0, 80).map((t) => {
                      const isSel = String(t.id) === String(selectedTemplateId);
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => setSelectedTemplateId(String(t.id))}
                          style={{
                            width: '100%',
                            textAlign: 'left',
                            padding: '7px 10px',
                            border: 'none',
                            borderBottom: '1px solid #F1F5F9',
                            background: isSel ? '#EFF6FF' : 'transparent',
                            cursor: 'pointer',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: '8px',
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <div style={{ fontSize: '12px', fontWeight: isSel ? 700 : 600, color: isSel ? '#1D4ED8' : '#0F172A', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                              {t.name}
                            </div>
                            <div style={{ fontSize: '10.5px', color: '#64748B' }}>
                              {t.carrier_name || 'Custom'} • {String(t.specialty_line || '').replace(/_/g, ' ')}
                            </div>
                          </div>
                          <span style={{ fontSize: '10.5px', fontWeight: 600, color: '#475569', background: '#F1F5F9', padding: '2px 6px', borderRadius: '999px', whiteSpace: 'nowrap' }}>
                            {t.field_count} fields
                          </span>
                        </button>
                      );
                    })
                  )}
                  {filteredTemplates.length > 80 && (
                    <div style={{ padding: '6px 10px', fontSize: '11px', color: '#64748B', background: '#F8FAFC', textAlign: 'center' }}>
                      Showing first 80 of {filteredTemplates.length} forms — type above to narrow results.
                    </div>
                  )}
                </div>

                <button
                  type="button"
                  disabled={creating || !selectedTemplateId}
                  onClick={handleOpenFromTemplate}
                  className="btn btn-primary btn-sm"
                  style={{ alignSelf: 'flex-start', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                >
                  <FileText size={14} />
                  <span>{creating ? 'Loading PDF...' : 'Open Selected Carrier Form on This Deal'}</span>
                </button>
              </>
            )}
          </div>

          {/* Option 2: Upload New Fillable Carrier PDF */}
          <form onSubmit={handleUploadNewForm} style={{ padding: '14px', borderRadius: '10px', background: '#F8FAFC', border: '1px dashed #93C5FD' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12.5px', fontWeight: 700, color: '#0F172A', marginBottom: '8px' }}>
              <Upload size={15} color="#2563EB" />
              <span>2. Upload Fillable Carrier PDF</span>
            </div>

            <input
              type="file"
              accept=".pdf,application/pdf"
              onChange={(e) => {
                const file = e.target.files?.[0] || null;
                setBlankPdf(file);
                if (file && !templateName) {
                  setTemplateName(file.name.replace(/\.pdf$/i, '').replace(/[_-]+/g, ' '));
                }
              }}
              style={{ fontSize: '12px', width: '100%', marginBottom: '8px' }}
            />

            {blankPdf && (
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px', marginBottom: '8px' }}>
                <input
                  type="text"
                  className="form-input"
                  style={{ fontSize: '12px', padding: '5px 8px' }}
                  value={carrierName}
                  onChange={(e) => setCarrierName(e.target.value)}
                  placeholder="Carrier (e.g. SPG Canada)"
                />
                <input
                  type="text"
                  className="form-input"
                  style={{ fontSize: '12px', padding: '5px 8px' }}
                  value={templateName}
                  onChange={(e) => setTemplateName(e.target.value)}
                  placeholder="Form name"
                />
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px', color: '#334155', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={saveAsTemplate}
                  onChange={(e) => setSaveAsTemplate(e.target.checked)}
                  style={{ accentColor: '#2563EB' }}
                />
                <span>Save to Carrier Form Library</span>
              </label>

              <button
                type="submit"
                disabled={creating || !blankPdf}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
              >
                <FileText size={14} />
                <span>{creating ? 'Loading...' : 'Open in PDF Editor'}</span>
              </button>
            </div>
          </form>
        </div>

        {/* Option 3: Generate Proposed Summary of Coverage & Instructions to Bind from ANY Quote PDF */}
        <form
          onSubmit={handleGenerateProposalFromQuote}
          style={{
            marginTop: '14px',
            padding: '14px 16px',
            borderRadius: '10px',
            background: '#EFF6FF',
            border: '1px solid #BFDBFE',
            display: 'flex',
            flexDirection: 'column',
            gap: '10px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12.5px', fontWeight: 800, color: '#0F172A' }}>
              <Sparkles size={15} color="#2563EB" />
              <span>3. Generate Proposed Summary of Coverage &amp; Instructions to Bind (from Any Carrier Quote)</span>
            </div>
            <span style={{ fontSize: '11px', fontWeight: 600, color: '#1D4ED8' }}>
              Ocean Falls Executive Template • Auto-Adapts to Any Carrier Quote
            </span>
          </div>

          {pdfVaultArtifacts.length === 0 ? (
            <div style={{ fontSize: '12px', color: '#475569' }}>
              No PDF quotes in this deal&apos;s Evidence Vault yet. Forward a carrier quote email or upload a quote PDF in Tab 2 first.
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 2fr) minmax(130px, 0.7fr) minmax(200px, 1.5fr) auto', gap: '8px', alignItems: 'end' }}>
              <div>
                <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px', color: '#1E3A8A' }}>
                  Source Quote PDF (from Evidence Vault)
                </label>
                <select
                  className="form-select"
                  value={selectedQuoteArtifactId}
                  onChange={(e) => setSelectedQuoteArtifactId(e.target.value)}
                  style={{ fontSize: '12px', padding: '6px 8px', background: '#FFFFFF' }}
                >
                  {pdfVaultArtifacts.map((art) => (
                    <option key={art.id} value={String(art.id)}>
                      art_{art.id} — {art.metadata_json?.original_filename || `PDF #${art.id}`}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px', color: '#1E3A8A' }}>
                  Brokerage Fee ($)
                </label>
                <input
                  type="text"
                  className="form-input"
                  value={proposalBrokerageFee}
                  onChange={(e) => setProposalBrokerageFee(e.target.value)}
                  placeholder="Optional (e.g. 580)"
                  style={{ fontSize: '12px', padding: '6px 8px', background: '#FFFFFF' }}
                />
              </div>

              <div>
                <label className="form-label" style={{ fontSize: '11px', marginBottom: '3px', color: '#1E3A8A' }}>
                  Optional Proposal Instructions
                </label>
                <input
                  type="text"
                  className="form-input"
                  value={proposalCustomNotes}
                  onChange={(e) => setProposalCustomNotes(e.target.value)}
                  placeholder="e.g. Highlight $198k Equipment ACV & Cyber option"
                  style={{ fontSize: '12px', padding: '6px 8px', background: '#FFFFFF' }}
                />
              </div>

              <button
                type="submit"
                disabled={generatingProposal || !selectedQuoteArtifactId}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '7px 14px', whiteSpace: 'nowrap' }}
              >
                <Sparkles size={14} />
                <span>
                  {generatingProposal
                    ? `Extracting & Building PDF${proposalElapsedSec > 0 ? ` (${proposalElapsedSec}s)` : ''}...`
                    : 'Generate Proposal PDF'}
                </span>
              </button>
            </div>
          )}

          {pdfVaultArtifacts.length > 0 && (
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '11.5px', color: '#1E3A8A', cursor: 'pointer', alignSelf: 'flex-start' }}>
              <input
                type="checkbox"
                checked={proposalReviewOnly}
                onChange={(e) => setProposalReviewOnly(e.target.checked)}
                style={{ accentColor: '#2563EB' }}
              />
              <span>
                <strong>Draft for Review Only</strong> (omit &ldquo;Instructions to Bind&rdquo; signature page until client confirms Cyber &amp; final values)
              </span>
            </label>
          )}

          {generatingProposal && (() => {
            const stages = [
              { id: 'preprocessing', label: '1. Scan Cover Note' },
              { id: 'extracting', label: '2. AI Extraction' },
              { id: 'validating', label: '3. E&O Validation' },
              { id: 'rendering', label: '4. Render PDF' },
              { id: 'auditing', label: '5. Auditing PDF vs. Cover Note' },
            ];
            if (proposalProgress.stage === 'repairing') {
              stages.push({ id: 'repairing', label: '6. Auto-Repairing Flagged Items' });
            }
            const stageIdx = Math.max(0, stages.findIndex((s) => s.id === proposalProgress.stage));
            // Smoothly creep bar during long AI reasoning so user sees continuous motion
            const smoothPct =
              proposalProgress.stage === 'extracting'
                ? Math.min(68, Math.max(proposalProgress.progress || 32, 32 + Math.round(proposalElapsedSec * 0.5)))
                : proposalProgress.stage === 'auditing'
                ? Math.min(92, Math.max(proposalProgress.progress || 82, 82 + Math.round(Math.max(0, proposalElapsedSec - 30) * 0.25)))
                : Math.min(100, Math.max(8, proposalProgress.progress || 10));
            const mins = Math.floor(proposalElapsedSec / 60);
            const secs = String(proposalElapsedSec % 60).padStart(2, '0');
            return (
              <div
                style={{
                  marginTop: '6px',
                  padding: '12px 14px',
                  borderRadius: '10px',
                  background: '#FFFFFF',
                  border: '1px solid #93C5FD',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                  <div style={{ fontSize: '12px', fontWeight: 700, color: '#1E3A8A' }}>
                    {proposalProgress.stageLabel || 'Analyzing carrier quote & building Proposed Summary of Coverage...'}
                  </div>
                  <div style={{ fontSize: '11.5px', fontWeight: 700, color: '#2563EB', fontFamily: 'var(--font-mono)' }}>
                    {smoothPct}% · {mins}:{secs}
                  </div>
                </div>
                <div style={{ width: '100%', height: '8px', borderRadius: '999px', background: '#DBEAFE', overflow: 'hidden' }}>
                  <div
                    style={{
                      width: `${smoothPct}%`,
                      height: '100%',
                      borderRadius: '999px',
                      background: 'linear-gradient(90deg, #2563EB, #3B82F6)',
                      transition: 'width 0.6s ease',
                    }}
                  />
                </div>
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                  {stages.map((st, idx) => {
                    const isDone = idx < stageIdx || proposalProgress.stage === 'completed';
                    const isActive = idx === stageIdx && proposalProgress.stage !== 'completed';
                    return (
                      <span
                        key={st.id}
                        style={{
                          fontSize: '11px',
                          fontWeight: isActive || isDone ? 700 : 500,
                          padding: '3px 8px',
                          borderRadius: '999px',
                          background: isDone ? '#DCFCE7' : isActive ? '#EFF6FF' : '#F1F5F9',
                          color: isDone ? '#166534' : isActive ? '#1D4ED8' : '#64748B',
                          border: `1px solid ${isDone ? '#86EFAC' : isActive ? '#93C5FD' : '#E2E8F0'}`,
                        }}
                      >
                        {isDone ? '✓ ' : isActive ? '● ' : ''}{st.label}
                      </span>
                    );
                  })}
                </div>
              </div>
            );
          })()}
        </form>
      </div>

      {/* Active Direct In-PDF Editor */}
      {selectedReq && selectedReq.status !== 'voided' && (
        <div className="glass-panel" style={{ padding: '20px 24px', borderColor: '#93C5FD' }}>
          {/* Action Header */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px', marginBottom: '14px', paddingBottom: '12px', borderBottom: '1px solid #E2E8F0' }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                <h4 style={{ fontSize: '16px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
                  {selectedReq.title}
                </h4>
                <span className="badge badge-blue" style={{ fontSize: '11px' }}>
                  {selectedReq.blank_pdf_filename}
                </span>
              </div>
              <p style={{ fontSize: '12px', color: '#64748B', margin: '3px 0 0 0' }}>
                Type directly inside the PDF boxes below. Clicking <strong>Save PDF &amp; Sync to DB</strong> saves every value to your client database for future renewals and prepares the completed PDF for SignuDoc.
              </p>
            </div>

            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
              <button
                type="button"
                disabled={saving}
                onClick={handleCopyClientLink}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                title="Save your PDF edits and copy the zero-login link so the client can edit & sign directly on the PDF"
              >
                {copiedKey === `top_link_${selectedReq.id}` ? <Check size={14} /> : <Copy size={14} />}
                <span>{copiedKey === `top_link_${selectedReq.id}` ? 'Client Link Copied!' : 'Copy Client Link'}</span>
              </button>

              <div style={{ display: 'inline-flex', alignItems: 'center', borderRadius: '8px', overflow: 'hidden', border: '1px solid #93C5FD', background: '#FFFFFF' }}>
                <a
                  href={getMailtoHref(selectedReq)}
                  target={isExternalWebmail(emailProvider) ? '_blank' : undefined}
                  rel={isExternalWebmail(emailProvider) ? 'noreferrer' : undefined}
                  className="btn btn-secondary btn-sm"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none', border: 'none', borderRadius: 0, color: '#1D4ED8' }}
                  title="Open pre-filled email with the client's direct PDF signing link"
                >
                  <Mail size={13} />
                  <span>Email Client</span>
                </a>
                <select
                  aria-label="Email client preference"
                  value={emailProvider}
                  onChange={(e) => {
                    const next = e.target.value;
                    setEmailProvider(next);
                    setPreferredEmailClient(next);
                  }}
                  style={{
                    fontSize: '11px',
                    fontWeight: 600,
                    color: '#1E40AF',
                    background: '#EFF6FF',
                    border: 'none',
                    borderLeft: '1px solid #BFDBFE',
                    padding: '6px 6px',
                    cursor: 'pointer',
                    outline: 'none',
                  }}
                  title="Choose how Email Client opens (Gmail Web, Outlook Web, or default Mail App)"
                >
                  {EMAIL_CLIENT_OPTIONS.map((opt) => (
                    <option key={opt.id} value={opt.id}>{opt.shortLabel}</option>
                  ))}
                </select>
              </div>

              <a
                href={getSignUrl(selectedReq)}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', textDecoration: 'none' }}
                title="Preview exactly what the client sees"
              >
                <ExternalLink size={13} />
                <span>Client View</span>
              </a>

              <button
                type="button"
                disabled={saving}
                onClick={() => handleSavePdfAndSyncDb({ saveToVault: true })}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
              >
                <Save size={14} />
                <span>{saving ? 'Saving...' : 'Save to DB'}</span>
              </button>

              <button
                type="button"
                disabled={saving}
                onClick={() => handleSavePdfAndSyncDb({ saveToVault: true, downloadMode: 'signudoc' })}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                title="Download completed PDF with values filled and signature box ready for SignuDoc"
              >
                <Download size={14} />
                <span>For SignuDoc</span>
              </button>

              <button
                type="button"
                disabled={sendingSignuDoc || saving}
                onClick={handleSendToSignuDoc}
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', background: '#0F172A', color: '#FFFFFF', borderColor: '#0F172A' }}
                title="Push completed PDF directly to your connected SignuDoc instance via API"
              >
                <Send size={13} />
                <span>{sendingSignuDoc ? 'Sending...' : 'Send to SignuDoc'}</span>
              </button>
            </div>
          </div>

          {/* Signer Contact Row & Editor View Toggle */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', flexWrap: 'wrap', gap: '12px', marginBottom: '14px' }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '10px', flex: 1, minWidth: '300px' }}>
              <div>
                <label className="form-label" style={{ fontSize: '11px' }}>Signer Name</label>
                <input
                  type="text"
                  className="form-input"
                  style={{ fontSize: '12px', padding: '5px 8px' }}
                  value={editMeta.signer_name}
                  onChange={(e) => setEditMeta((p) => ({ ...p, signer_name: e.target.value }))}
                  placeholder="Applicant full name"
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: '11px' }}>Position / Title</label>
                <input
                  type="text"
                  className="form-input"
                  style={{ fontSize: '12px', padding: '5px 8px' }}
                  value={editMeta.signer_position}
                  onChange={(e) => setEditMeta((p) => ({ ...p, signer_position: e.target.value }))}
                  placeholder="e.g. Medical Director"
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: '11px' }}>Signer Email (for SignuDoc)</label>
                <input
                  type="email"
                  className="form-input"
                  style={{ fontSize: '12px', padding: '5px 8px' }}
                  value={editMeta.signer_email}
                  onChange={(e) => setEditMeta((p) => ({ ...p, signer_email: e.target.value }))}
                  placeholder="client@company.ca"
                />
              </div>
            </div>

            <div style={{ display: 'flex', gap: '6px' }}>
              <button
                type="button"
                onClick={() => setEditorMode('pdf')}
                className={`btn btn-sm ${editorMode === 'pdf' ? 'btn-primary' : 'btn-secondary'}`}
                style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                <FileText size={13} /> Fill Directly on PDF
              </button>
              <button
                type="button"
                onClick={() => setEditorMode('list')}
                className={`btn btn-sm ${editorMode === 'list' ? 'btn-primary' : 'btn-secondary'}`}
                style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
              >
                <List size={13} /> Saved DB Values ({selectedReq.fields?.length || 0})
              </button>
            </div>
          </div>

          {/* Interactive Agent 2 Side-by-Side E&O Audit Card (Broker-Only) */}
          {selectedReq.proposal_audit && (() => {
            const audit = selectedReq.proposal_audit;
            const auditStatus = String(audit.audit_status || 'verified_clean').toLowerCase();
            const autoFixed = Array.isArray(audit.auto_fixed_issues) ? audit.auto_fixed_issues : [];
            const remainingAll = Array.isArray(audit.remaining_issues) ? audit.remaining_issues : [];
            const openItems = remainingAll.filter((i) => (i.resolution_status || 'open') === 'open');
            const dismissedItems = remainingAll.filter((i) => i.resolution_status === 'dismissed');
            const manuallyFixedItems = remainingAll.filter((i) => i.resolution_status === 'fixed');
            const allFixedHistory = [...autoFixed, ...manuallyFixedItems];
            const isError = auditStatus === 'error';
            const allCleared = !isError && openItems.length === 0;

            const theme = isError
              ? {
                  bg: '#FFFBEB',
                  border: '#FCD34D',
                  badgeBg: '#D97706',
                  text: '#92400E',
                  title: 'E&O Audit — AI Check Unavailable (Review Manually)',
                }
              : openItems.length > 0
              ? {
                  bg: '#FEF2F2',
                  border: '#FCA5A5',
                  badgeBg: '#DC2626',
                  text: '#991B1B',
                  title: `E&O Audit — ${openItems.length} Item${openItems.length === 1 ? '' : 's'} to Review`,
                }
              : allFixedHistory.length > 0 && dismissedItems.length === 0
              ? {
                  bg: '#EFF6FF',
                  border: '#93C5FD',
                  badgeBg: '#0284C7',
                  text: '#0C4A6E',
                  title: `E&O Audited — Auto-Fixed ${allFixedHistory.length} Issue${allFixedHistory.length === 1 ? '' : 's'}`,
                }
              : dismissedItems.length > 0 || manuallyFixedItems.length > 0
              ? {
                  bg: '#F0FDF4',
                  border: '#86EFAC',
                  badgeBg: '#16A34A',
                  text: '#166534',
                  title: 'E&O Audited — All Items Cleared',
                }
              : {
                  bg: '#F0FDF4',
                  border: '#86EFAC',
                  badgeBg: '#16A34A',
                  text: '#166534',
                  title: 'E&O Audited — Verified Clean',
                };

            return (
              <div
                style={{
                  marginBottom: '12px',
                  padding: '10px 14px',
                  borderRadius: '10px',
                  background: theme.bg,
                  border: `1px solid ${theme.border}`,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                    <span
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '5px',
                        fontSize: '11.5px',
                        fontWeight: 800,
                        color: '#FFFFFF',
                        background: theme.badgeBg,
                        padding: '3px 9px',
                        borderRadius: '999px',
                      }}
                    >
                      {allCleared ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />}
                      <span>{theme.title}</span>
                    </span>
                    {audit.summary && (
                      <span style={{ fontSize: '12px', color: theme.text, fontWeight: 600 }}>
                        {allCleared && dismissedItems.length > 0
                          ? `All findings reviewed (${allFixedHistory.length} fixed, ${dismissedItems.length} dismissed).`
                          : audit.summary}
                      </span>
                    )}
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
                    {audit.page_count > 0 && (
                      <span style={{ fontSize: '11px', color: '#64748B', fontWeight: 600 }}>
                        {audit.page_count} page{audit.page_count === 1 ? '' : 's'} · {audit.engine || 'Agent 2'}
                      </span>
                    )}
                    {allFixedHistory.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowAuditDetails((p) => !p)}
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '11px', padding: '3px 9px' }}
                      >
                        {showAuditDetails ? 'Hide Fix History' : `Fixed (${allFixedHistory.length})`}
                      </button>
                    )}
                    {dismissedItems.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowDismissedAudit((p) => !p)}
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '11px', padding: '3px 9px' }}
                      >
                        {showDismissedAudit ? `Hide Dismissed (${dismissedItems.length})` : `Dismissed (${dismissedItems.length})`}
                      </button>
                    )}
                  </div>
                </div>

                {/* Interactive Action Toolbar when Open Items Exist */}
                {openItems.length > 0 && (
                  <div
                    style={{
                      marginTop: '8px',
                      paddingTop: '8px',
                      borderTop: `1px dashed ${theme.border}`,
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '8px',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                      <span style={{ fontSize: '11.5px', color: '#7F1D1D', fontWeight: 600 }}>
                        Check items to auto-patch with AI, or click <strong>Ignore</strong> to dismiss acceptable quirks.
                      </span>
                      <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          disabled={applyingAuditAction || selectedAuditIds.length === 0}
                          onClick={handleApplySelectedAuditFixes}
                          className="btn btn-primary btn-sm"
                          style={{ fontSize: '11.5px', padding: '4px 10px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                        >
                          <Sparkles size={12} />
                          <span>
                            {applyingAuditAction
                              ? 'Applying...'
                              : `Apply Selected Fixes (${selectedAuditIds.length})`}
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={applyingAuditAction}
                          onClick={() => handleDismissAuditIssues(openItems.map((i) => i.id))}
                          className="btn btn-secondary btn-sm"
                          style={{ fontSize: '11.5px', padding: '4px 10px' }}
                        >
                          Ignore All Remaining
                        </button>
                      </div>
                    </div>

                    {openItems.map((iss, idx) => {
                      const itemId = iss.id || `issue_${idx}`;
                      const checked = selectedAuditIds.includes(itemId);
                      return (
                        <div
                          key={itemId}
                          style={{
                            padding: '8px 10px',
                            borderRadius: '7px',
                            background: '#FFFFFF',
                            border: `1px solid ${checked ? '#2563EB' : '#FCA5A5'}`,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: '5px',
                          }}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '10px' }}>
                            <label style={{ display: 'flex', alignItems: 'flex-start', gap: '8px', cursor: 'pointer', flex: 1, fontSize: '12px', color: '#991B1B', lineHeight: 1.4 }}>
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => handleToggleAuditSelect(itemId)}
                                style={{ marginTop: '3px', accentColor: '#2563EB' }}
                              />
                              <div>
                                <div>
                                  <strong>[{iss.code}] {iss.field_or_section}</strong>
                                </div>
                                {iss.expected_from_cover_note && (
                                  <div><strong>Cover Note:</strong> {iss.expected_from_cover_note}</div>
                                )}
                                {iss.found_in_pdf && (
                                  <div><strong>Found in PDF:</strong> {iss.found_in_pdf}</div>
                                )}
                              </div>
                            </label>
                            <button
                              type="button"
                              disabled={applyingAuditAction}
                              onClick={() => handleDismissAuditIssues([itemId])}
                              className="btn btn-secondary btn-sm"
                              style={{ fontSize: '11px', padding: '3px 9px', flexShrink: 0 }}
                              title="Mark this item as reviewed & acceptable"
                            >
                              Ignore
                            </button>
                          </div>
                          <div style={{ paddingLeft: '22px' }}>
                            <input
                              type="text"
                              className="form-input"
                              style={{ fontSize: '11px', padding: '3px 8px', background: '#F8FAFC' }}
                              value={auditIssueNotes[itemId] || ''}
                              onChange={(e) => setAuditIssueNotes((prev) => ({ ...prev, [itemId]: e.target.value }))}
                              placeholder="Optional broker note (e.g. Confirmed accurate — building skips 4th floor, or guidance for AI fix)..."
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* Fixed history drawer (collapsible) */}
                {showAuditDetails && allFixedHistory.length > 0 && (
                  <div style={{ marginTop: '8px', paddingTop: '8px', borderTop: `1px dashed ${theme.border}`, display: 'flex', flexDirection: 'column', gap: '5px' }}>
                    {allFixedHistory.map((iss, idx) => (
                      <div key={`fix_${iss.id || iss.code}_${idx}`} style={{ fontSize: '11.5px', color: '#0C4A6E', lineHeight: 1.4 }}>
                        <strong>✓ [{iss.code}] {iss.field_or_section}:</strong> {iss.patch_instruction || iss.expected_from_cover_note}
                        {iss.broker_note ? ` — Note: ${iss.broker_note}` : ''}
                      </div>
                    ))}
                  </div>
                )}

                {/* Dismissed items drawer (collapsible with Restore button) */}
                {showDismissedAudit && dismissedItems.length > 0 && (
                  <div style={{ marginTop: '8px', paddingTop: '8px', borderTop: `1px dashed ${theme.border}`, display: 'flex', flexDirection: 'column', gap: '5px' }}>
                    {dismissedItems.map((iss, idx) => (
                      <div
                        key={`dis_${iss.id || iss.code}_${idx}`}
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          gap: '10px',
                          padding: '5px 8px',
                          borderRadius: '6px',
                          background: 'rgba(255,255,255,0.75)',
                          border: '1px solid #CBD5E1',
                          fontSize: '11.5px',
                          color: '#475569',
                        }}
                      >
                        <div>
                          <span style={{ textDecoration: 'line-through', fontWeight: 700 }}>
                            [{iss.code}] {iss.field_or_section}
                          </span>
                          {iss.broker_note && <span style={{ marginLeft: '6px', color: '#334155' }}>— {iss.broker_note}</span>}
                          {iss.resolved_by && <span style={{ marginLeft: '6px', fontSize: '10.5px', color: '#64748B' }}>({iss.resolved_by})</span>}
                        </div>
                        <button
                          type="button"
                          disabled={applyingAuditAction}
                          onClick={() => handleReopenAuditIssue(iss.id)}
                          className="btn btn-secondary btn-sm"
                          style={{ fontSize: '10.5px', padding: '2px 8px', flexShrink: 0 }}
                        >
                          Restore
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })()}

          {/* Quick Editable Proposal Metadata Bar (Instant PDF Regenerate — No LLM Re-Run) */}
          {selectedReq.proposal_metadata && (
            <div
              style={{
                marginBottom: '12px',
                padding: '10px 12px',
                borderRadius: '9px',
                background: '#F8FAFC',
                border: '1px solid #CBD5E1',
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                <span style={{ fontSize: '11.5px', fontWeight: 800, color: '#0F172A' }}>
                  Quick Proposal Header Edit (Instant PDF Re-Render — No AI Re-Run)
                </span>
                <button
                  type="button"
                  disabled={regeneratingPdf}
                  onClick={handleRegenerateProposalPdf}
                  className="btn btn-primary btn-sm"
                  style={{ fontSize: '11.5px', padding: '5px 12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                >
                  <Sparkles size={12} />
                  <span>{regeneratingPdf ? 'Regenerating...' : 'Regenerate PDF'}</span>
                </button>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'minmax(170px, 1.4fr) minmax(110px, 0.9fr) minmax(110px, 0.9fr) minmax(150px, 1.2fr) minmax(130px, 1fr)', gap: '8px', alignItems: 'end' }}>
                <div>
                  <label className="form-label" style={{ fontSize: '10.5px', marginBottom: '2px' }}>Named Insured</label>
                  <input
                    type="text"
                    className="form-input"
                    style={{ fontSize: '12px', padding: '5px 8px', background: '#FFFFFF' }}
                    value={proposalMetaEdit.named_insured}
                    onChange={(e) => setProposalMetaEdit((p) => ({ ...p, named_insured: e.target.value }))}
                  />
                </div>
                <div>
                  <label className="form-label" style={{ fontSize: '10.5px', marginBottom: '2px' }}>Term Start</label>
                  <input
                    type="text"
                    className="form-input"
                    style={{ fontSize: '12px', padding: '5px 8px', background: '#FFFFFF' }}
                    value={proposalMetaEdit.policy_term_start}
                    onChange={(e) => setProposalMetaEdit((p) => ({ ...p, policy_term_start: e.target.value }))}
                    placeholder="Jan 11, 2027"
                  />
                </div>
                <div>
                  <label className="form-label" style={{ fontSize: '10.5px', marginBottom: '2px' }}>Term End</label>
                  <input
                    type="text"
                    className="form-input"
                    style={{ fontSize: '12px', padding: '5px 8px', background: '#FFFFFF' }}
                    value={proposalMetaEdit.policy_term_end}
                    onChange={(e) => setProposalMetaEdit((p) => ({ ...p, policy_term_end: e.target.value }))}
                    placeholder="Jan 11, 2028"
                  />
                </div>
                <div>
                  <label className="form-label" style={{ fontSize: '10.5px', marginBottom: '2px' }}>Insurer / MGA</label>
                  <input
                    type="text"
                    className="form-input"
                    style={{ fontSize: '12px', padding: '5px 8px', background: '#FFFFFF' }}
                    value={proposalMetaEdit.carrier_name}
                    onChange={(e) => setProposalMetaEdit((p) => ({ ...p, carrier_name: e.target.value }))}
                  />
                </div>
                <div>
                  <label className="form-label" style={{ fontSize: '10.5px', marginBottom: '2px' }}>PDF Mode</label>
                  <select
                    className="form-select"
                    style={{ fontSize: '12px', padding: '5px 8px', background: '#FFFFFF' }}
                    value={proposalMetaEdit.mode}
                    onChange={(e) => setProposalMetaEdit((p) => ({ ...p, mode: e.target.value }))}
                  >
                    <option value="review_draft">Review Draft (No Sign Page)</option>
                    <option value="bind_ready">Bind-Ready (With Sign Page)</option>
                  </select>
                </div>
              </div>
            </div>
          )}

          {/* Triage-First Broker E&O Review Flags (Max 5 High Expanded + Collapsed Advisory Accordion) */}
          {Array.isArray(selectedReq.broker_review_flags) && selectedReq.broker_review_flags.length > 0 && (() => {
            const allFlags = selectedReq.broker_review_flags;
            const highAll = allFlags.filter((f) => String(f?.severity || '').toLowerCase() === 'high');
            const visibleHigh = highAll.slice(0, 5);
            const advisoryFlags = [
              ...highAll.slice(5),
              ...allFlags.filter((f) => String(f?.severity || '').toLowerCase() !== 'high'),
            ];

            const renderFlagRow = (flag, idx) => {
              const sev = String(flag?.severity || 'info').toLowerCase();
              const palette =
                sev === 'high'
                  ? { bg: '#FEF2F2', border: '#FCA5A5', badgeBg: '#DC2626', text: '#991B1B', label: 'HIGH' }
                  : sev === 'warning'
                  ? { bg: '#FFFBEB', border: '#FDE68A', badgeBg: '#D97706', text: '#92400E', label: 'WARNING' }
                  : { bg: '#EFF6FF', border: '#BFDBFE', badgeBg: '#2563EB', text: '#1E3A8A', label: 'INFO' };
              return (
                <div
                  key={`${flag?.code || 'flag'}_${idx}`}
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: '8px',
                    padding: '6px 10px',
                    borderRadius: '7px',
                    background: palette.bg,
                    border: `1px solid ${palette.border}`,
                    fontSize: '12px',
                    color: palette.text,
                  }}
                >
                  <span
                    style={{
                      fontSize: '10px',
                      fontWeight: 800,
                      color: '#FFFFFF',
                      background: palette.badgeBg,
                      padding: '2px 6px',
                      borderRadius: '4px',
                      flexShrink: 0,
                      marginTop: '1px',
                    }}
                  >
                    {palette.label}
                  </span>
                  <div style={{ lineHeight: 1.4 }}>
                    {flag?.code && (
                      <strong style={{ marginRight: '6px', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
                        [{flag.code}]
                      </strong>
                    )}
                    <span>{flag?.message || String(flag)}</span>
                  </div>
                </div>
              );
            };

            return (
              <div
                style={{
                  marginBottom: '14px',
                  padding: '10px 14px',
                  borderRadius: '10px',
                  background: visibleHigh.length > 0 ? '#FFFBEB' : '#F8FAFC',
                  border: `1px solid ${visibleHigh.length > 0 ? '#FCD34D' : '#E2E8F0'}`,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: '8px',
                    marginBottom: visibleHigh.length > 0 || showAdvisoryFlags ? '8px' : '0',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '7px', fontSize: '12.5px', fontWeight: 800, color: visibleHigh.length > 0 ? '#92400E' : '#334155' }}>
                    <AlertTriangle size={14} />
                    <span>
                      Broker E&amp;O Triage: {visibleHigh.length} High Priority
                      {advisoryFlags.length > 0 ? ` · ${advisoryFlags.length} Advisory` : ''}
                    </span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <span style={{ fontSize: '11px', fontWeight: 600, color: '#64748B' }}>
                      Broker-only — never printed on client PDF
                    </span>
                    {advisoryFlags.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowAdvisoryFlags((prev) => !prev)}
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '11px', padding: '3px 9px' }}
                      >
                        {showAdvisoryFlags
                          ? `Hide ${advisoryFlags.length} Advisory Checks`
                          : `Show ${advisoryFlags.length} Advisory Checks`}
                      </button>
                    )}
                  </div>
                </div>
                {visibleHigh.length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                    {visibleHigh.map(renderFlagRow)}
                  </div>
                )}
                {showAdvisoryFlags && advisoryFlags.length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '5px', marginTop: visibleHigh.length > 0 ? '8px' : '0', paddingTop: visibleHigh.length > 0 ? '8px' : '0', borderTop: visibleHigh.length > 0 ? '1px dashed #CBD5E1' : 'none' }}>
                    {advisoryFlags.map(renderFlagRow)}
                  </div>
                )}
              </div>
            );
          })()}

          {editorMode === 'pdf' ? (
            <InteractivePdfFormEditor
              key={`${selectedReq.id}_${pdfVersion}`}
              requestId={selectedReq.id}
              fields={selectedReq.fields || []}
              values={fieldValues}
              onChangeValue={handleChangeFieldValue}
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
              {/* Optional Built-In Client Sign Link */}
              <div style={{ padding: '10px 14px', borderRadius: '8px', background: '#EFF6FF', border: '1px solid #BFDBFE', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                <div style={{ fontSize: '12px', color: '#1E3A8A' }}>
                  <strong>Optional Built-In TwinCover Sign Link:</strong>{' '}
                  <code style={{ fontFamily: 'var(--font-mono)' }}>{getSignUrl(selectedReq)}</code>
                </div>
                <div style={{ display: 'flex', gap: '6px' }}>
                  <button
                    type="button"
                    onClick={() => handleCopy(getSignUrl(selectedReq), `link_${selectedReq.id}`)}
                    className="btn btn-secondary btn-sm"
                    style={{ fontSize: '11.5px', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                  >
                    {copiedKey === `link_${selectedReq.id}` ? <Check size={12} /> : <Copy size={12} />}
                    <span>{copiedKey === `link_${selectedReq.id}` ? 'Copied' : 'Copy Link'}</span>
                  </button>
                  <a
                    href={getSignUrl(selectedReq)}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-secondary btn-sm"
                    style={{ fontSize: '11.5px', display: 'inline-flex', alignItems: 'center', gap: '4px', textDecoration: 'none' }}
                  >
                    <ExternalLink size={12} /> Open
                  </a>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '10px' }}>
                {(selectedReq.fields || [])
                  .filter((f) => f.field_type !== 'signature')
                  .map((field) => (
                    <div key={field.name} style={{ padding: '8px 10px', borderRadius: '8px', background: '#F8FAFC', border: '1px solid #E2E8F0' }}>
                      <div style={{ fontSize: '11.5px', fontWeight: 700, color: '#334155', marginBottom: '4px' }}>
                        {field.label}
                      </div>
                      {field.field_type === 'radio' ? (
                        <select
                          className="form-select"
                          style={{ fontSize: '12px', padding: '5px 8px' }}
                          value={fieldValues[field.name] ?? ''}
                          onChange={(e) => handleChangeFieldValue(field.name, e.target.value)}
                        >
                          <option value="">Not selected</option>
                          {(field.options || ['Yes', 'No']).map((opt) => (
                            <option key={opt} value={opt}>{opt}</option>
                          ))}
                        </select>
                      ) : field.field_type === 'checkbox' ? (
                        <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px' }}>
                          <input
                            type="checkbox"
                            checked={Boolean(fieldValues[field.name])}
                            onChange={(e) => handleChangeFieldValue(field.name, e.target.checked)}
                          />
                          <span>{Boolean(fieldValues[field.name]) ? 'Checked' : 'Unchecked'}</span>
                        </label>
                      ) : (
                        <input
                          type="text"
                          className="form-input"
                          style={{ fontSize: '12px', padding: '5px 8px' }}
                          value={fieldValues[field.name] ?? ''}
                          onChange={(e) => handleChangeFieldValue(field.name, e.target.value)}
                        />
                      )}
                    </div>
                  ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Existing Forms / Requests on This Submission */}
      <div className="glass-panel" style={{ padding: '20px 24px' }}>
        <h4 style={{ fontSize: '15px', fontWeight: 700, color: '#0F172A', margin: '0 0 12px 0' }}>
          Carrier Forms on This Deal ({requests.length})
        </h4>

        {loading ? (
          <div style={{ fontSize: '13px', color: '#64748B', padding: '12px 0' }}>Loading forms...</div>
        ) : requests.length === 0 ? (
          <div style={{ fontSize: '13px', color: '#64748B', padding: '12px 0' }}>
            No carrier forms opened on this deal yet. Pick a saved carrier form or upload a fillable PDF above.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {requests.map((req) => (
              <div
                key={req.id}
                style={{
                  padding: '12px 16px',
                  borderRadius: '10px',
                  background: selectedReq?.id === req.id ? '#EFF6FF' : '#F8FAFC',
                  border: `1px solid ${selectedReq?.id === req.id ? '#93C5FD' : '#E2E8F0'}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: '10px',
                }}
              >
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                    <FileText size={15} color="#2563EB" />
                    <span style={{ fontSize: '13.5px', fontWeight: 700, color: '#0F172A' }}>{req.title}</span>
                    {req.status === 'signed' ? (
                      <span className="badge badge-verified" style={{ fontSize: '11px' }}>
                        <CheckCircle2 size={11} /> Signed &amp; Vaulted
                      </span>
                    ) : req.status === 'voided' ? (
                      <span className="badge" style={{ fontSize: '11px', background: '#F1F5F9', color: '#64748B' }}>
                        Archived
                      </span>
                    ) : (
                      <span className="badge badge-pending" style={{ fontSize: '11px' }}>
                        <Clock size={11} /> {req.status}
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: '12px', color: '#64748B', marginTop: '3px' }}>
                    {req.blank_pdf_filename} · {req.signer_name || 'Signer TBD'}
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
                        onClick={() => {
                          syncSelectedRequest(req);
                          setEditorMode('pdf');
                        }}
                        className="btn btn-primary btn-sm"
                        style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                      >
                        <PenTool size={12} /> Open in PDF Editor
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          esignApi.downloadCompletedPdf(
                            req.id,
                            'signudoc',
                            `${req.blank_pdf_filename.replace(/\.pdf$/i, '')}_FOR_SIGNUDOC.pdf`
                          )
                        }
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '12px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
                      >
                        <Download size={12} /> For SignuDoc
                      </button>
                      <button
                        type="button"
                        onClick={() => handleVoid(req.id)}
                        className="btn btn-ghost btn-sm"
                        style={{ fontSize: '12px', color: '#DC2626' }}
                        title="Archive form"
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
