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
};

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
