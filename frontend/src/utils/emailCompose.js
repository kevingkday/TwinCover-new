const STORAGE_KEY = 'twincover_preferred_email_client';

export const EMAIL_CLIENT_OPTIONS = [
  { id: 'gmail', label: 'Gmail (Web)', shortLabel: 'Gmail' },
  { id: 'outlook_web', label: 'Outlook (Web / M365)', shortLabel: 'Outlook Web' },
  { id: 'mailto', label: 'Default Mail App (mailto)', shortLabel: 'Mail App' },
];

export function getPreferredEmailClient() {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved && EMAIL_CLIENT_OPTIONS.some((o) => o.id === saved)) {
      return saved;
    }
  } catch {
    // ignore storage errors
  }
  return 'gmail';
}

export function setPreferredEmailClient(provider) {
  try {
    window.localStorage.setItem(STORAGE_KEY, provider);
  } catch {
    // ignore storage errors
  }
}

export function isExternalWebmail(provider = getPreferredEmailClient()) {
  return provider === 'gmail' || provider === 'outlook_web';
}

export function buildEmailComposeUrl({
  to = '',
  subject = '',
  body = '',
  bcc = '',
  provider = getPreferredEmailClient(),
} = {}) {
  const cleanTo = (to || '').trim();
  const cleanSubject = subject || '';
  const cleanBody = body || '';
  const cleanBcc = (bcc || '').trim();

  if (provider === 'gmail') {
    const params = new URLSearchParams({ view: 'cm', fs: '1' });
    if (cleanTo) params.set('to', cleanTo);
    if (cleanSubject) params.set('su', cleanSubject);
    if (cleanBody) params.set('body', cleanBody);
    if (cleanBcc) params.set('bcc', cleanBcc);
    return `https://mail.google.com/mail/?${params.toString()}`;
  }

  if (provider === 'outlook_web') {
    const params = new URLSearchParams();
    if (cleanTo) params.set('to', cleanTo);
    if (cleanSubject) params.set('subject', cleanSubject);
    if (cleanBody) params.set('body', cleanBody);
    if (cleanBcc) params.set('bcc', cleanBcc);
    return `https://outlook.office.com/mail/deeplink/compose?${params.toString()}`;
  }

  // Fallback: standard OS mailto handler
  const parts = [];
  if (cleanSubject) parts.push(`subject=${encodeURIComponent(cleanSubject)}`);
  if (cleanBody) parts.push(`body=${encodeURIComponent(cleanBody)}`);
  if (cleanBcc) parts.push(`bcc=${encodeURIComponent(cleanBcc)}`);
  const qs = parts.length ? `?${parts.join('&')}` : '';
  return `mailto:${encodeURIComponent(cleanTo)}${qs}`;
}
