import React, { useState, useEffect } from 'react';
import { Building2, Save, X, AlertCircle } from 'lucide-react';
import { clientsApi } from '../api/clientsApi';

export default function ClientEditModal({ client, isOpen, onClose, onSaved }) {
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
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (client && isOpen) {
      setForm({
        name: client.name || '',
        account_number: client.account_number || '',
        primary_contact: client.primary_contact || '',
        email: client.email || '',
        phone: client.phone || '',
        address: client.address || '',
        website: client.website || '',
        status: client.status || 'active',
        notes: client.notes || '',
      });
      setError(null);
    }
  }, [client, isOpen]);

  if (!isOpen || !client) return null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) {
      setError('Company / Insured name is required.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const updated = await clientsApi.updateClient(client.id, {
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
      if (onSaved) {
        onSaved(updated);
      }
      onClose();
    } catch (err) {
      setError(err.message || 'Failed to update client details.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose} style={{ zIndex: 1200 }}>
      <div
        className="modal-content"
        onClick={(e) => e.stopPropagation()}
        style={{ maxWidth: '620px', width: '95%' }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Building2 size={20} color="#2563EB" />
            <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', margin: 0 }}>
              Edit Commercial Client
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="btn btn-ghost btn-sm"
            style={{ padding: '4px' }}
          >
            <X size={18} />
          </button>
        </div>

        {error && (
          <div
            style={{
              marginBottom: '14px',
              padding: '10px 12px',
              borderRadius: '8px',
              background: '#FEF2F2',
              border: '1px solid #FECACA',
              color: '#991B1B',
              fontSize: '13px',
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
            }}
          >
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="form-group">
            <label className="form-label">Company / Named Insured *</label>
            <input
              type="text"
              required
              className="form-input"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="e.g. MarjanDaVinci Laser & Cosmetics Inc."
            />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
            <div className="form-group">
              <label className="form-label">Account #</label>
              <input
                type="text"
                className="form-input"
                value={form.account_number}
                onChange={(e) => setForm({ ...form, account_number: e.target.value })}
                placeholder="e.g. MDL-40219"
              />
            </div>

            <div className="form-group">
              <label className="form-label">Account Status</label>
              <select
                className="form-select"
                value={form.status}
                onChange={(e) => setForm({ ...form, status: e.target.value })}
              >
                <option value="active">Active</option>
                <option value="prospect">Prospect</option>
                <option value="renewal">Renewal</option>
                <option value="inactive">Inactive</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
            <div className="form-group">
              <label className="form-label">Primary Contact</label>
              <input
                type="text"
                className="form-input"
                value={form.primary_contact}
                onChange={(e) => setForm({ ...form, primary_contact: e.target.value })}
                placeholder="e.g. Jane Doe, Director of Operations"
              />
            </div>

            <div className="form-group">
              <label className="form-label">Contact Email</label>
              <input
                type="email"
                className="form-input"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                placeholder="contact@insuredcompany.ca"
              />
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
            <div className="form-group">
              <label className="form-label">Phone</label>
              <input
                type="text"
                className="form-input"
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
                placeholder="(604) 555-0140"
              />
            </div>

            <div className="form-group">
              <label className="form-label">Website</label>
              <input
                type="text"
                className="form-input"
                value={form.website}
                onChange={(e) => setForm({ ...form, website: e.target.value })}
                placeholder="https://example.ca"
              />
            </div>
          </div>

          <div className="form-group">
            <label className="form-label">Mailing / Risk Address</label>
            <input
              type="text"
              className="form-input"
              value={form.address}
              onChange={(e) => setForm({ ...form, address: e.target.value })}
              placeholder="e.g. 1200 West Georgia St, Suite 400, Vancouver, BC V6E 4R2"
            />
          </div>

          <div className="form-group">
            <label className="form-label">Account &amp; Underwriting Notes</label>
            <textarea
              rows={3}
              className="form-textarea"
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
              placeholder="Operations summary, locations, renewal dates, broker notes..."
            />
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '18px' }}>
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="btn btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="btn btn-primary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <Save size={15} />
              <span>{saving ? 'Saving...' : 'Save Client Details'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
