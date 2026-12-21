import { apiRequest } from './apiClient';

export const intakeApi = {
  async getInbox() {
    return apiRequest('/intake/inbox');
  },

  async assignEmail(emailId, submissionId) {
    return apiRequest(`/intake/${emailId}/assign`, {
      method: 'POST',
      body: JSON.stringify({ submission_id: Number(submissionId) }),
    });
  },

  async createSubmissionFromEmail(emailId, payload = {}) {
    return apiRequest(`/intake/${emailId}/create-submission`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async archiveEmail(emailId) {
    return apiRequest(`/intake/${emailId}/archive`, {
      method: 'POST',
    });
  },

  async draftReplyForEmail(emailId, payload = {}) {
    return apiRequest(`/intake/${emailId}/draft-reply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async draftReplyForArtifact(artifactId, payload = {}) {
    return apiRequest(`/intake/artifacts/${artifactId}/draft-reply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async fetchEmailAttachmentBlob(emailId, attachmentIndex) {
    return apiRequest(`/intake/${emailId}/attachments/${attachmentIndex}`, {
      responseType: 'blob',
    });
  },
};

export function buildGmailComposeUrl({ to = '', cc = '', subject = '', body = '' }) {
  const params = new URLSearchParams();
  params.set('view', 'cm');
  params.set('fs', '1');
  if (to) params.set('to', to);
  if (cc) params.set('cc', cc);
  if (subject) params.set('su', subject);
  if (body) params.set('body', body);
  return `https://mail.google.com/mail/?${params.toString()}`;
}

export function buildMailtoUrl({ to = '', cc = '', subject = '', body = '' }) {
  const parts = [];
  if (cc) parts.push(`cc=${encodeURIComponent(cc)}`);
  if (subject) parts.push(`subject=${encodeURIComponent(subject)}`);
  if (body) parts.push(`body=${encodeURIComponent(body)}`);
  const query = parts.length ? `?${parts.join('&')}` : '';
  return `mailto:${encodeURIComponent(to || '')}${query}`;
}

export function downloadIntakeVCard(intakeEmail) {
  if (!intakeEmail) return;
  const vcard = [
    'BEGIN:VCARD',
    'VERSION:3.0',
    'FN:TwinCover',
    'N:;TwinCover;;;',
    'ORG:TwinCover',
    `EMAIL;TYPE=INTERNET,WORK:${intakeEmail}`,
    'NOTE:Forward or BCC client & underwriter emails here to file into TwinCover',
    'END:VCARD',
    '',
  ].join('\r\n');

  const blob = new Blob([vcard], { type: 'text/vcard;charset=utf-8' });
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'TwinCover-Intake.vcf';
  document.body.appendChild(a);
  a.click();
  window.URL.revokeObjectURL(url);
  document.body.removeChild(a);
}
