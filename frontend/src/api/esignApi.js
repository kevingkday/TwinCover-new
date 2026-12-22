import { apiRequest } from './apiClient';

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api';

export const esignApi = {
  // Reusable Carrier Form Library
  async listTemplates() {
    return apiRequest('/esign/templates');
  },

  async uploadTemplate({ pdfFile, name = '', carrierName = '', specialtyLine = 'general_commercial' }) {
    const formData = new FormData();
    formData.append('pdf_file', pdfFile);
    if (name.trim()) formData.append('name', name.trim());
    if (carrierName.trim()) formData.append('carrier_name', carrierName.trim());
    formData.append('specialty_line', specialtyLine || 'general_commercial');
    return apiRequest('/esign/templates', {
      method: 'POST',
      body: formData,
    });
  },

  async deleteTemplate(templateId) {
    return apiRequest(`/esign/templates/${templateId}`, {
      method: 'DELETE',
    });
  },

  async listRequests(submissionId) {
    return apiRequest(`/esign/submissions/${submissionId}/requests`);
  },

  async createRequest(
    submissionId,
    {
      blankPdf = null,
      templateId = null,
      saveAsTemplate = false,
      templateName = '',
      carrierName = '',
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
    if (blankPdf) formData.append('blank_pdf', blankPdf);
    if (templateId) formData.append('template_id', String(templateId));
    if (saveAsTemplate) formData.append('save_as_template', 'true');
    if (templateName.trim()) formData.append('template_name', templateName.trim());
    if (carrierName.trim()) formData.append('carrier_name', carrierName.trim());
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

  async generateProposalFromQuote(submissionId, payload, { onProgress } = {}) {
    // Use async background job + polling so 100+ page quotes with GPT-6.3 Astra
    // never hit Cloudflare's 100-second HTTP proxy timeout (524 / Failed to fetch).
    let job;
    try {
      job = await apiRequest(`/esign/submissions/${submissionId}/generate-proposal-async`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
    } catch (err) {
      // Backwards-compatible fallback if an older backend hasn't restarted yet
      if (String(err?.message || '').toLowerCase().includes('not found')) {
        return apiRequest(`/esign/submissions/${submissionId}/generate-proposal`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
      }
      throw err;
    }

    const startedAt = Date.now();
    const maxWaitMs = 5 * 60 * 1000; // 5 minutes ceiling
    if (onProgress) {
      onProgress({
        elapsedSec: 0,
        stage: job.stage || 'preprocessing',
        progress: job.progress || 8,
        stageLabel: job.stage_label || 'Loading carrier quote PDF from Evidence Vault...',
      });
    }

    while (Date.now() - startedAt < maxWaitMs) {
      await new Promise((r) => setTimeout(r, 2000));
      const elapsedSec = Math.round((Date.now() - startedAt) / 1000);
      const statusRes = await apiRequest(`/esign/proposal-jobs/${encodeURIComponent(job.job_id)}`);
      if (onProgress) {
        onProgress({
          elapsedSec,
          stage: statusRes.stage || 'extracting',
          progress: statusRes.progress ?? 35,
          stageLabel: statusRes.stage_label || 'Analyzing carrier quote...',
        });
      }
      if (statusRes.status === 'completed' && statusRes.request) {
        return statusRes.request;
      }
      if (statusRes.status === 'failed') {
        throw new Error(statusRes.error || 'Proposal generation failed.');
      }
    }
    throw new Error('Proposal generation timed out after 5 minutes. Check Carrier Forms on This Deal below.');
  },

  async regenerateProposalPdf(requestId, payload) {
    return apiRequest(`/esign/requests/${requestId}/regenerate-proposal`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async applyAuditActions(requestId, payload) {
    return apiRequest(`/esign/requests/${requestId}/audit-actions`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async fetchBlankPdfArrayBuffer(requestId) {
    const blob = await apiRequest(`/esign/requests/${requestId}/blank.pdf`, {
      responseType: 'blob',
    });
    return blob.arrayBuffer();
  },

  async saveCompletedPdf(requestId, payload) {
    return apiRequest(`/esign/requests/${requestId}/save-pdf`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async downloadCompletedPdf(requestId, mode = 'signudoc', filename = 'Application_FOR_SIGNUDOC.pdf') {
    const blob = await apiRequest(`/esign/requests/${requestId}/completed.pdf?mode=${encodeURIComponent(mode)}`, {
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

  async sendToSignuDoc(requestId) {
    return apiRequest(`/esign/requests/${requestId}/send-signudoc`, {
      method: 'POST',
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

  async fetchPublicBlankPdfArrayBuffer(token) {
    const resp = await fetch(
      `${API_BASE_URL}/esign/public/${encodeURIComponent(token)}/blank.pdf?_t=${Date.now()}`,
      { cache: 'no-store' }
    );
    if (!resp.ok) {
      throw new Error('Failed to load official carrier PDF.');
    }
    return resp.arrayBuffer();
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
