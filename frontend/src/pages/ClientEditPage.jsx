import React, { useState, useEffect } from 'react';
import {
  ArrowLeft,
  Building2,
  Save,
  CheckCircle2,
  AlertCircle,
  User,
  Mail,
  Phone,
  MapPin,
  Globe,
  FileText,
  Briefcase,
  RefreshCw,
  ArrowRight,
  Clock,
} from 'lucide-react';
import { clientsApi } from '../api/clientsApi';
import { policiesApi } from '../api/policiesApi';
import { submissionsApi } from '../api/submissionsApi';

export default function ClientEditPage({ clientId, onBack, onOpenWorkspace }) {
  const [client, setClient] = useState(null);
  const [policies, setPolicies] = useState([]);
  const [submissions, setSubmissions] = useState([]);
  const [form, setForm] = useState({
    name: '',
    account_number: '',
    primary_contact: '',
    email: '',
    phone: '',
    address: '',
    website: '',
    status: 'active',
    notes: '',
  });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(null);

  useEffect(() => {
    let active = true;
    const loadAll = async () => {
      setLoading(true);
      setError(null);
      setSuccess(null);
      try {
        const [clientData, pols, subs] = await Promise.all([
          clientsApi.getClient(clientId),
          policiesApi.getClientPolicies(clientId).catch(() => []),
          submissionsApi.listSubmissions({ clientId }).catch(() => []),
        ]);
        if (!active) return;
        setClient(clientData);
        setPolicies(pols || []);
        setSubmissions(subs || []);
        setForm({
          name: clientData.name || '',
          account_number: clientData.account_number || '',
          primary_contact: clientData.primary_contact || '',
          email: clientData.email || '',
          phone: clientData.phone || '',
          address: clientData.address || '',
          website: clientData.website || '',
          status: clientData.status || 'active',
          notes: clientData.notes || '',
        });
      } catch (err) {
        if (!active) return;
        setError(err.message || 'Unable to load client record.');
      } finally {
        if (active) setLoading(false);
      }
    };
    if (clientId) {
      loadAll();
    }
    return () => {
      active = false;
    };
  }, [clientId]);

  const handleChange = (field, value) => {
    setForm((prev) => ({ ...prev, [field]: value }));
    setSuccess(null);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) {
      setError('Company / Named Insured is required.');
      return;
    }
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      const updated = await clientsApi.updateClient(clientId, {
        name: form.name.trim(),
        account_number: form.account_number.trim() || undefined,
        primary_contact: form.primary_contact.trim() || null,
        email: form.email.trim() || null,
        phone: form.phone.trim() || null,
        address: form.address.trim() || null,
        website: form.website.trim() || null,
        status: form.status || 'active',
        notes: form.notes.trim() || null,
      });
      setClient(updated);
      setForm({
        name: updated.name || '',
        account_number: updated.account_number || '',
        primary_contact: updated.primary_contact || '',
        email: updated.email || '',
        phone: updated.phone || '',
        address: updated.address || '',
        website: updated.website || '',
        status: updated.status || 'active',
        notes: updated.notes || '',
      });
      setSuccess('Client record saved successfully.');
    } catch (err) {
      setError(err.message || 'Failed to save client details.');
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div style={{ padding: '64px 24px', textAlign: 'center', color: 'var(--text-muted)' }}>
        <RefreshCw size={28} className="animate-spin" color="#2563EB" />
        <div style={{ marginTop: '12px', fontSize: '14px' }}>Loading commercial client profile...</div>
      </div>
    );
  }

  if (!client) {
    return (
      <div style={{ maxWidth: '720px', margin: '48px auto', padding: '24px', textAlign: 'center' }}>
        <div style={{ fontSize: '16px', fontWeight: 700, color: '#0F172A' }}>Client record not found</div>
        <button type="button" onClick={onBack} className="btn btn-secondary" style={{ marginTop: '14px' }}>
          <ArrowLeft size={15} /> Return
        </button>
      </div>
    );
  }

  return (
    <div style={{ maxWidth: '1320px', margin: '0 auto', width: '100%', padding: '28px 28px 56px' }}>
      {/* Page Header */}
      <div
        className="glass-panel"
        style={{
          padding: '20px 24px',
          marginBottom: '22px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '16px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '14px' }}>
          <button
            type="button"
            onClick={onBack}
            className="btn btn-secondary btn-sm"
            style={{ padding: '8px 12px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
          >
            <ArrowLeft size={15} />
            <span>Back</span>
          </button>

          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
              <Building2 size={20} color="#2563EB" />
              <h1 style={{ fontSize: '22px', fontWeight: 800, color: '#0F172A', margin: 0, letterSpacing: '-0.02em' }}>
                {client.name}
              </h1>
              <span className="badge badge-blue" style={{ fontFamily: 'var(--font-mono)' }}>
                {client.account_number}
              </span>
              <span className="badge badge-verified">
                {client.status}
              </span>
            </div>
            <p style={{ fontSize: '13px', color: '#64748B', margin: '4px 0 0 0' }}>
              Edit commercial client profile, contact &amp; risk address details, and review linked policies &amp; applications.
            </p>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          {onOpenWorkspace && (
            <button
              type="button"
              onClick={() => onOpenWorkspace(client.id)}
              className="btn btn-secondary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <span>Open Policy Workspace</span>
              <ArrowRight size={15} />
            </button>
          )}
          <button
            type="submit"
            form="standalone-client-edit-form"
            disabled={saving}
            className="btn btn-primary"
            style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}
          >
            <Save size={15} />
            <span>{saving ? 'Saving...' : 'Save Client Details'}</span>
          </button>
        </div>
      </div>

      {error && (
        <div
          style={{
            marginBottom: '18px',
            padding: '12px 16px',
            borderRadius: '10px',
            background: '#FEF2F2',
            border: '1px solid #FECACA',
            color: '#991B1B',
            fontSize: '13.5px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}
        >
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {success && (
        <div
          style={{
            marginBottom: '18px',
            padding: '12px 16px',
            borderRadius: '10px',
            background: '#ECFDF5',
            border: '1px solid #A7F3D0',
            color: '#065F46',
            fontSize: '13.5px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}
        >
          <CheckCircle2 size={16} />
          <span>{success}</span>
        </div>
      )}

      {/* Spacious Two-Column Layout */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'minmax(0, 1.5fr) minmax(300px, 1fr)',
          gap: '22px',
          alignItems: 'start',
        }}
      >
        {/* Left: Structured Client Profile Sections */}
        <form id="standalone-client-edit-form" onSubmit={handleSave} style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          {/* Section 1: Company & Insured Identity */}
          <div className="glass-panel" style={{ padding: '24px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '16px', paddingBottom: '12px', borderBottom: '1px solid #E2E8F0' }}>
              <Building2 size={17} color="#2563EB" />
              <h2 style={{ fontSize: '15.5px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                Company &amp; Named Insured
              </h2>
            </div>

            <div className="form-group">
              <label className="form-label">Company / Named Insured *</label>
              <input
                type="text"
                required
                className="form-input"
                value={form.name}
                onChange={(e) => handleChange('name', e.target.value)}
                placeholder="e.g. MarjanDaVinci Laser & Cosmetics Inc."
              />
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '14px' }}>
              <div className="form-group">
                <label className="form-label">Account #</label>
                <input
                  type="text"
                  className="form-input mono"
                  value={form.account_number}
                  onChange={(e) => handleChange('account_number', e.target.value)}
                  placeholder="e.g. MDL-40219"
                />
              </div>

              <div className="form-group">
                <label className="form-label">Account Status</label>
                <select
                  className="form-select"
                  value={form.status}
                  onChange={(e) => handleChange('status', e.target.value)}
                >
                  <option value="active">Active</option>
                  <option value="prospect">Prospect</option>
                  <option value="renewal">Renewal</option>
                  <option value="inactive">Inactive</option>
                </select>
              </div>
            </div>

            <div className="form-group">
              <label className="form-label">Mailing / Primary Risk Address</label>
              <div style={{ position: 'relative' }}>
                <MapPin size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: '#94A3B8' }} />
                <input
                  type="text"
                  className="form-input"
                  style={{ paddingLeft: '36px' }}
                  value={form.address}
                  onChange={(e) => handleChange('address', e.target.value)}
                  placeholder="e.g. 1200 West Georgia St, Suite 400, Vancouver, BC V6E 4R2"
                />
              </div>
            </div>

            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Company Website</label>
              <div style={{ position: 'relative' }}>
                <Globe size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: '#94A3B8' }} />
                <input
                  type="text"
                  className="form-input"
                  style={{ paddingLeft: '36px' }}
                  value={form.website}
                  onChange={(e) => handleChange('website', e.target.value)}
                  placeholder="https://example.ca"
                />
              </div>
            </div>
          </div>

          {/* Section 2: Primary Contact */}
          <div className="glass-panel" style={{ padding: '24px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '16px', paddingBottom: '12px', borderBottom: '1px solid #E2E8F0' }}>
              <User size={17} color="#2563EB" />
              <h2 style={{ fontSize: '15.5px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                Primary Contact Information
              </h2>
            </div>

            <div className="form-group">
              <label className="form-label">Primary Contact Name &amp; Title</label>
              <div style={{ position: 'relative' }}>
                <User size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: '#94A3B8' }} />
                <input
                  type="text"
                  className="form-input"
                  style={{ paddingLeft: '36px' }}
                  value={form.primary_contact}
                  onChange={(e) => handleChange('primary_contact', e.target.value)}
                  placeholder="e.g. Jane Doe, Director of Operations"
                />
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '14px' }}>
              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Contact Email</label>
                <div style={{ position: 'relative' }}>
                  <Mail size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: '#94A3B8' }} />
                  <input
                    type="email"
                    className="form-input"
                    style={{ paddingLeft: '36px' }}
                    value={form.email}
                    onChange={(e) => handleChange('email', e.target.value)}
                    placeholder="contact@insuredcompany.ca"
                  />
                </div>
              </div>

              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Phone Number</label>
                <div style={{ position: 'relative' }}>
                  <Phone size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: '#94A3B8' }} />
                  <input
                    type="text"
                    className="form-input"
                    style={{ paddingLeft: '36px' }}
                    value={form.phone}
                    onChange={(e) => handleChange('phone', e.target.value)}
                    placeholder="(604) 555-0140"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Section 3: Underwriting & Account Notes */}
          <div className="glass-panel" style={{ padding: '24px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '16px', paddingBottom: '12px', borderBottom: '1px solid #E2E8F0' }}>
              <FileText size={17} color="#2563EB" />
              <h2 style={{ fontSize: '15.5px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                Account &amp; Underwriting Notes
              </h2>
            </div>

            <div className="form-group" style={{ marginBottom: '16px' }}>
              <textarea
                rows={5}
                className="form-textarea"
                value={form.notes}
                onChange={(e) => handleChange('notes', e.target.value)}
                placeholder="Operations summary, secondary locations, renewal dates, broker notes, special underwriting considerations..."
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
              <button type="button" onClick={onBack} className="btn btn-secondary">
                Cancel / Back
              </button>
              <button
                type="submit"
                disabled={saving}
                className="btn btn-primary"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}
              >
                <Save size={15} />
                <span>{saving ? 'Saving...' : 'Save Client Details'}</span>
              </button>
            </div>
          </div>
        </form>

        {/* Right: Linked Policies & Applications Overview */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          {/* Linked Pre-Bind Applications & Submissions */}
          <div className="glass-panel" style={{ padding: '22px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px', paddingBottom: '10px', borderBottom: '1px solid #E2E8F0' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Briefcase size={16} color="#2563EB" />
                <h3 style={{ fontSize: '15px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                  Applications &amp; Submissions ({submissions.length})
                </h3>
              </div>
            </div>

            {submissions.length === 0 ? (
              <div style={{ fontSize: '13px', color: '#64748B', padding: '12px 0' }}>
                No applications or pre-bind submissions linked to this client yet.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {submissions.map((sub) => (
                  <div
                    key={sub.id}
                    style={{
                      padding: '12px',
                      borderRadius: '10px',
                      background: '#F8FAFC',
                      border: '1px solid #E2E8F0',
                    }}
                  >
                    <div style={{ fontSize: '13.5px', fontWeight: 700, color: '#0F172A' }}>
                      {sub.title}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginTop: '6px', flexWrap: 'wrap' }}>
                      <span className="badge badge-blue" style={{ fontSize: '10.5px' }}>
                        {sub.specialty_line}
                      </span>
                      <span className={sub.verified_at ? 'badge badge-verified' : 'badge badge-pending'} style={{ fontSize: '10.5px' }}>
                        {sub.status}
                      </span>
                      <span style={{ fontSize: '11.5px', color: '#64748B' }}>
                        {sub.artifact_count || 0} artifact{(sub.artifact_count || 0) === 1 ? '' : 's'}
                      </span>
                    </div>
                    {sub.deal_intake_email && (
                      <div style={{ fontSize: '11px', fontFamily: 'var(--font-mono)', color: '#64748B', marginTop: '6px', wordBreak: 'break-all' }}>
                        {sub.deal_intake_email}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Linked Ingested Policies */}
          <div className="glass-panel" style={{ padding: '22px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px', paddingBottom: '10px', borderBottom: '1px solid #E2E8F0' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <FileText size={16} color="#2563EB" />
                <h3 style={{ fontSize: '15px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                  Ingested Policies ({policies.length})
                </h3>
              </div>
              {onOpenWorkspace && (
                <button
                  type="button"
                  onClick={() => onOpenWorkspace(client.id)}
                  className="btn btn-ghost btn-sm"
                  style={{ fontSize: '12px', color: '#2563EB' }}
                >
                  Manage
                </button>
              )}
            </div>

            {policies.length === 0 ? (
              <div style={{ fontSize: '13px', color: '#64748B', padding: '12px 0' }}>
                No policy schedules uploaded yet. Open the Policy Workspace to upload PDFs.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {policies.map((pol) => (
                  <div
                    key={pol.id}
                    style={{
                      padding: '12px',
                      borderRadius: '10px',
                      background: '#F8FAFC',
                      border: '1px solid #E2E8F0',
                    }}
                  >
                    <div style={{ fontSize: '13px', fontWeight: 700, color: '#0F172A', wordBreak: 'break-word' }}>
                      {pol.filename}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '6px', flexWrap: 'wrap' }}>
                      {pol.extracted_fields?.verified ? (
                        <span className="badge badge-verified" style={{ fontSize: '10.5px' }}>
                          <CheckCircle2 size={11} /> Verified
                        </span>
                      ) : (
                        <span className="badge badge-pending" style={{ fontSize: '10.5px' }}>
                          <Clock size={11} /> {pol.status}
                        </span>
                      )}
                      {pol.extracted_fields?.policy_number && (
                        <span style={{ fontSize: '11.5px', fontFamily: 'var(--font-mono)', color: '#475569' }}>
                          #{pol.extracted_fields.policy_number}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
