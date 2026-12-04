import { apiRequest } from './apiClient';

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api';

export const esignApi = {
  async listRequests(submissionId) {
    return apiRequest(`/esign/submissions/${submissionId}/requests`);
  },

  async createRequest(
    submissionId,
    {
      blankPdf,
      priorPdf = null,
      priorArtifactId = null,
      title = '',
      signerName = '',
      signerEmail = '',
      signerPosition = '',
      brokerNote = '',
      autoSend = false,
    }
  ) {
    const formData = new FormData();
    formData.append('blank_pdf', blankPdf);
    if (priorPdf) formData.append('prior_pdf', priorPdf);
    if (priorArtifactId) formData.append('prior_artifact_id', String(priorArtifactId));
    if (title.trim()) formData.append('title', title.trim());
    if (signerName.trim()) formData.append('signer_name', signerName.trim());
    if (signerEmail.trim()) formData.append('signer_email', signerEmail.trim());
    if (signerPosition.trim()) formData.append('signer_position', signerPosition.trim());
    if (brokerNote.trim()) formData.append('broker_note', brokerNote.trim());
    formData.append('auto_send', autoSend ? 'true' : 'false');

    return apiRequest(`/esign/submissions/${submissionId}/requests`, {
      method: 'POST',
      body: formData,
    });
  },

  async updateRequest(requestId, payload) {
    return apiRequest(`/esign/requests/${requestId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  async voidRequest(requestId) {
    return apiRequest(`/esign/requests/${requestId}/void`, {
      method: 'POST',
    });
  },

  async downloadRequestPdf(requestId, filename = 'Renewal_Application_SIGNED.pdf') {
    const blob = await apiRequest(`/esign/requests/${requestId}/download`, {
      responseType: 'blob',
    });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    document.body.removeChild(a);
  },

  async fetchBrokerPreviewBlob(requestId) {
    return apiRequest(`/esign/requests/${requestId}/preview.pdf`, {
      responseType: 'blob',
    });
  },

  async fetchPublicLivePreviewBlob(token, payload) {
    const resp = await fetch(`${API_BASE_URL}/esign/public/${encodeURIComponent(token)}/preview.pdf`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      throw new Error('Failed to generate live PDF preview.');
    }
    return resp.blob();
  },

  // Public zero-login client endpoints (never send JWT or trigger broker logout)
  async getPublicRequest(token) {
    const resp = await fetch(`${API_BASE_URL}/esign/public/${encodeURIComponent(token)}`);
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || 'Unable to load signing request.');
    }
    return resp.json();
  },

  async submitPublicSignature(token, payload) {
    const resp = await fetch(`${API_BASE_URL}/esign/public/${encodeURIComponent(token)}/submit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to submit signature.');
    }
    return resp.json();
  },

  getPublicPreviewUrl(token) {
    return `${API_BASE_URL}/esign/public/${encodeURIComponent(token)}/preview.pdf`;
  },

  getPublicSignedUrl(token) {
    return `${API_BASE_URL}/esign/public/${encodeURIComponent(token)}/signed.pdf`;
  },
};
