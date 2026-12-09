import React, { useState, useEffect } from 'react';
import {
  User,
  Building,
  Mail,
  Save,
  CheckCircle2,
  AlertCircle,
  LogOut,
  Shield,
  Calendar,
  Copy,
  Check,
  UserPlus,
  Inbox,
} from 'lucide-react';
import { authApi } from '../api/authApi';
import { downloadIntakeVCard } from '../api/intakeApi';
import {
  EMAIL_CLIENT_OPTIONS,
  getPreferredEmailClient,
  setPreferredEmailClient,
} from '../utils/emailCompose';

export default function Profile({ onProfileUpdated, onLogout }) {
  const cachedUser = authApi.getCurrentUser();
  const [user, setUser] = useState(cachedUser);
  const [fullName, setFullName] = useState(cachedUser?.full_name || '');
  const [agencyName, setAgencyName] = useState(cachedUser?.agency_name || '');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(null);
  const [copiedIntake, setCopiedIntake] = useState(false);
  const [emailClient, setEmailClient] = useState(() => getPreferredEmailClient());

  const intakeEmail = user?.intake_email || '';

  const handleCopyIntakeEmail = async () => {
    if (!intakeEmail) return;
    try {
      await navigator.clipboard.writeText(intakeEmail);
      setCopiedIntake(true);
      setTimeout(() => setCopiedIntake(false), 2000);
    } catch {
      // Fallback for non-HTTPS contexts
      const el = document.createElement('textarea');
      el.value = intakeEmail;
      document.body.appendChild(el);
      el.select();
      document.execCommand('copy');
      document.body.removeChild(el);
      setCopiedIntake(true);
      setTimeout(() => setCopiedIntake(false), 2000);
    }
  };

  useEffect(() => {
    let active = true;
    const loadProfile = async () => {
      try {
        const freshUser = await authApi.getMe();
        if (!active) return;
        setUser(freshUser);
        setFullName(freshUser.full_name || '');
        setAgencyName(freshUser.agency_name || '');
        if (onProfileUpdated) {
          onProfileUpdated(freshUser);
        }
      } catch (err) {
        if (!active) return;
        setError(err.message || 'Unable to load latest profile details.');
      } finally {
        if (active) setLoading(false);
      }
    };
    loadProfile();
    return () => {
      active = false;
    };
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      const updated = await authApi.updateProfile({
        full_name: fullName.trim(),
        agency_name: agencyName.trim(),
      });
      setUser(updated);
      setFullName(updated.full_name || '');
      setAgencyName(updated.agency_name || '');
      if (onProfileUpdated) {
        onProfileUpdated(updated);
      }
      setSuccess('Broker and brokerage details updated.');
    } catch (err) {
      setError(err.message || 'Failed to update profile.');
    } finally {
      setSaving(false);
    }
  };

  const isDemoAccount = user?.email === 'broker@twincover.com';
  const hasChanges =
    fullName.trim() !== (user?.full_name || '') ||
    agencyName.trim() !== (user?.agency_name || '');

  return (
    <div style={{ maxWidth: '720px', margin: '0 auto', padding: '32px 24px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '24px', gap: '16px', flexWrap: 'wrap' }}>
        <div>
          <h1 style={{ fontSize: '24px', fontWeight: 800, color: '#0F172A', margin: 0 }}>
            Broker & Brokerage Profile
          </h1>
          <p style={{ fontSize: '14px', color: 'var(--text-secondary)', marginTop: '6px' }}>
            View your signed-in account email and update the broker and brokerage details used across the workspace and letter templates.
          </p>
        </div>

        <button
          type="button"
          onClick={onLogout}
          className="btn btn-secondary btn-sm"
          style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
        >
          <LogOut size={14} />
          <span>Sign Out / Switch Account</span>
        </button>
      </div>

      <div className="glass-panel" style={{ padding: '28px' }}>
        {error && (
          <div style={{
            marginBottom: '18px',
            padding: '10px 14px',
            borderRadius: 'var(--radius-md)',
            background: 'var(--status-error-bg)',
            color: 'var(--status-error-text)',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}>
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        {success && (
          <div style={{
            marginBottom: '18px',
            padding: '10px 14px',
            borderRadius: 'var(--radius-md)',
            background: '#ECFDF5',
            color: '#065F46',
            border: '1px solid #A7F3D0',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}>
            <CheckCircle2 size={16} />
            <span>{success}</span>
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="form-group" style={{ marginBottom: '20px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '6px' }}>
              <label className="form-label" style={{ margin: 0 }}>Signed-In Account Email</label>
              {isDemoAccount && (
                <span style={{
                  fontSize: '11px',
                  fontWeight: 700,
                  padding: '2px 8px',
                  borderRadius: '999px',
                  background: '#EFF6FF',
                  color: '#1D4ED8',
                  border: '1px solid #BFDBFE',
                }}>
                  Demo Account
                </span>
              )}
            </div>
            <div style={{ position: 'relative' }}>
              <Mail size={16} style={{ position: 'absolute', left: '12px', top: '12px', color: 'var(--text-muted)' }} />
              <input
                type="email"
                readOnly
                value={user?.email || ''}
                className="form-input"
                style={{ paddingLeft: '38px', background: '#F8FAFC', color: '#475569', cursor: 'default' }}
              />
            </div>
            <div style={{ fontSize: '12px', color: '#64748B', marginTop: '6px' }}>
              {isDemoAccount
                ? 'You are currently signed into the built-in demo broker account. Sign out above to register or sign in with your own email.'
                : 'Your sign-in email cannot be changed here.'}
            </div>
          </div>

          <div className="form-group" style={{ marginBottom: '20px' }}>
            <label className="form-label">Full Name & Title</label>
            <div style={{ position: 'relative' }}>
              <User size={16} style={{ position: 'absolute', left: '12px', top: '12px', color: 'var(--text-muted)' }} />
              <input
                type="text"
                required
                disabled={loading || saving}
                value={fullName}
                onChange={(e) => {
                  setFullName(e.target.value);
                  setSuccess(null);
                }}
                placeholder="e.g. Morgan Mercer, Senior Principal"
                className="form-input"
                style={{ paddingLeft: '38px' }}
              />
            </div>
          </div>

          <div className="form-group" style={{ marginBottom: '24px' }}>
            <label className="form-label">Brokerage / Agency Name</label>
            <div style={{ position: 'relative' }}>
              <Building size={16} style={{ position: 'absolute', left: '12px', top: '12px', color: 'var(--text-muted)' }} />
              <input
                type="text"
                required
                disabled={loading || saving}
                value={agencyName}
                onChange={(e) => {
                  setAgencyName(e.target.value);
                  setSuccess(null);
                }}
                placeholder="e.g. Apex Commercial Brokerage Partners"
                className="form-input"
                style={{ paddingLeft: '38px' }}
              />
            </div>
            <div style={{ fontSize: '12px', color: '#64748B', marginTop: '6px' }}>
              Populates your workspace header and the <code>{'{{agency_name}}'}</code> token in generated letters.
            </div>
          </div>

          <div style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            paddingTop: '16px',
            borderTop: '1px solid #E2E8F0',
            gap: '12px',
            flexWrap: 'wrap',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '14px', fontSize: '12px', color: '#64748B' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                <Shield size={13} />
                Tenant ID #{user?.id ?? '—'}
              </span>
              {user?.created_at && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                  <Calendar size={13} />
                  Created {new Date(user.created_at).toLocaleDateString()}
                </span>
              )}
            </div>

            <button
              type="submit"
              disabled={loading || saving || !hasChanges}
              className="btn btn-primary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}
            >
              <Save size={15} />
              <span>{saving ? 'Saving...' : 'Save Brokerage Details'}</span>
            </button>
          </div>
        </form>
      </div>

      {/* Universal Email Intake Address & vCard Onboarding */}
      <div
        className="glass-panel"
        style={{
          padding: '24px 28px',
          marginTop: '20px',
          background: '#FFFFFF',
          border: '1px solid #E2E8F0',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', marginBottom: '12px', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div
              style={{
                width: '36px',
                height: '36px',
                borderRadius: '10px',
                background: '#EFF6FF',
                border: '1px solid #BFDBFE',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#2563EB',
              }}
            >
              <Inbox size={18} />
            </div>
            <div>
              <h2 style={{ fontSize: '16px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
                Email Intake Address
              </h2>
              <p style={{ fontSize: '12.5px', color: '#64748B', margin: '2px 0 0 0' }}>
                Forward or BCC client &amp; underwriter emails from Gmail, Outlook, or Apple Mail — zero OAuth required.
              </p>
            </div>
          </div>
          <span
            style={{
              fontSize: '11px',
              fontWeight: 700,
              padding: '3px 10px',
              borderRadius: '999px',
              background: '#ECFDF5',
              color: '#047857',
              border: '1px solid #A7F3D0',
            }}
          >
            Zero-OAuth • Always On
          </span>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            flexWrap: 'wrap',
            padding: '12px 14px',
            borderRadius: '10px',
            background: '#F8FAFC',
            border: '1px solid #E2E8F0',
          }}
        >
          <code
            style={{
              fontFamily: 'var(--font-mono)',
              fontSize: '13.5px',
              fontWeight: 700,
              color: '#0F172A',
              wordBreak: 'break-all',
            }}
          >
            {intakeEmail || (loading ? 'Loading intake address...' : 'Not provisioned yet')}
          </code>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
            <button
              type="button"
              onClick={handleCopyIntakeEmail}
              disabled={!intakeEmail}
              className="btn btn-secondary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              {copiedIntake ? <Check size={14} color="#059669" /> : <Copy size={14} />}
              <span>{copiedIntake ? 'Copied' : 'Copy Address'}</span>
            </button>

            <button
              type="button"
              onClick={() => downloadIntakeVCard(intakeEmail)}
              disabled={!intakeEmail}
              className="btn btn-primary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <UserPlus size={14} />
              <span>Save to Contacts (.vcf)</span>
            </button>
          </div>
        </div>

        <p style={{ fontSize: '12px', color: '#64748B', marginTop: '10px', marginBottom: 0, lineHeight: 1.5 }}>
          Save <strong>TwinCover</strong> to your contacts once, then simply type <code>TwinCover</code> in <strong>Forward</strong> or <strong>BCC</strong>. Matched emails and PDFs file straight into the deal&apos;s Immutable Evidence Vault; new prospects land in your <strong>Intake Inbox</strong>.
        </p>
      </div>

      {/* Preferred Email Client Card */}
      <div className="glass-panel" style={{ padding: '22px 24px', marginTop: '20px' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap' }}>
          <div>
            <h2 style={{ fontSize: '16px', fontWeight: 700, color: '#0F172A', margin: 0, display: 'flex', alignItems: 'center', gap: '8px' }}>
              <Mail size={16} color="#2563EB" />
              <span>Preferred Email Compose App</span>
            </h2>
            <p style={{ fontSize: '12.5px', color: '#64748B', margin: '4px 0 0 0' }}>
              Choose how <strong>Email Client</strong> and carrier submission email links open from TwinCover (no Windows <code>mailto:</code> popup required for Gmail Web).
            </p>
          </div>
          <select
            className="form-select"
            value={emailClient}
            onChange={(e) => {
              const next = e.target.value;
              setEmailClient(next);
              setPreferredEmailClient(next);
            }}
            style={{ minWidth: '210px', fontSize: '13px' }}
          >
            {EMAIL_CLIENT_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>{opt.label}</option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
}
