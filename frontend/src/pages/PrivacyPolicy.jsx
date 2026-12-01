import React from 'react';
import { Shield, ArrowLeft, Lock, Database, KeyRound, Mail, FileText, Globe } from 'lucide-react';

const EFFECTIVE_DATE = 'December 1, 2026';

export default function PrivacyPolicy({ onBackHome, onOpenTerms }) {
  const handleNavClick = (e, handler) => {
    if (handler) {
      e.preventDefault();
      handler();
    }
  };

  return (
    <div style={{ minHeight: '100vh', background: '#F8FAFC', color: '#0F172A', padding: '40px 20px 72px' }}>
      <div style={{ maxWidth: '860px', margin: '0 auto' }}>
        {/* Top Back Navigation */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '24px', flexWrap: 'wrap', gap: '12px' }}>
          <a
            href="/"
            onClick={(e) => handleNavClick(e, onBackHome)}
            className="btn btn-secondary btn-sm"
            style={{ textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
          >
            <ArrowLeft size={15} />
            <span>Back to TwinCover</span>
          </a>

          <a
            href="/terms"
            onClick={(e) => handleNavClick(e, onOpenTerms)}
            style={{ fontSize: '13.5px', fontWeight: 600, color: '#2563EB', textDecoration: 'none' }}
          >
            View Terms of Service →
          </a>
        </div>

        {/* Main Document Card */}
        <article className="pro-card" style={{ padding: '40px clamp(20px, 4vw, 48px)', borderRadius: '18px', background: '#FFFFFF' }}>
          {/* Header */}
          <header style={{ borderBottom: '1px solid #E2E8F0', paddingBottom: '24px', marginBottom: '28px' }}>
            <div style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '8px',
              padding: '5px 12px',
              borderRadius: '999px',
              background: '#EFF6FF',
              border: '1px solid #BFDBFE',
              color: '#1D4ED8',
              fontSize: '12px',
              fontWeight: 700,
              marginBottom: '14px',
            }}>
              <Shield size={14} />
              <span>TwinCover Legal &amp; Data Sovereignty</span>
            </div>

            <h1 style={{ fontSize: 'clamp(26px, 4vw, 34px)', fontWeight: 800, color: '#0F172A', letterSpacing: '-0.02em', marginBottom: '8px' }}>
              Privacy Policy
            </h1>
            <p style={{ fontSize: '14px', color: '#64748B' }}>
              Effective Date: <strong>{EFFECTIVE_DATE}</strong> • Applies to <strong>TwinCover</strong> (<code>twincover.com</code>)
            </p>
          </header>

          {/* Summary Callout */}
          <div style={{
            padding: '18px 20px',
            borderRadius: '12px',
            background: '#F0FDF4',
            border: '1px solid #BBF7D0',
            marginBottom: '30px',
            display: 'flex',
            gap: '12px',
            alignItems: 'flex-start',
          }}>
            <Lock size={19} color="#047857" style={{ flexShrink: 0, marginTop: '2px' }} />
            <div style={{ fontSize: '13.5px', color: '#065F46', lineHeight: 1.6 }}>
              <strong>Privacy-First Summary:</strong> TwinCover uses Google Sign-In solely to verify your identity (email address and display name). We never request access to your Gmail, Google Drive, Calendar, or Contacts, we never sell your data, and commercial insurance documents are processed on your brokerage&apos;s designated sovereign node—never sent to external AI training clouds.
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '28px', fontSize: '14.5px', color: '#334155', lineHeight: 1.7 }}>
            {/* Section 1 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Globe size={18} color="#2563EB" />
                <span>1. Who We Are</span>
              </h2>
              <p>
                TwinCover (&ldquo;TwinCover,&rdquo; &ldquo;we,&rdquo; &ldquo;us,&rdquo; or &ldquo;our&rdquo;) provides a commercial insurance policy verification, renewal letter drafting, and pre-bind producer copilot platform at <strong>twincover.com</strong> (the &ldquo;Service&rdquo;). This Privacy Policy explains how we collect, use, store, and protect information when you visit our website or sign in to a TwinCover broker workspace.
              </p>
            </section>

            {/* Section 2 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <KeyRound size={18} color="#2563EB" />
                <span>2. Information We Collect</span>
              </h2>
              <p style={{ marginBottom: '10px' }}>
                We collect only the minimum information required to authenticate your account and operate your workspace:
              </p>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <li>
                  <strong>Account &amp; Profile Information:</strong> When you register directly or sign in with Google, we collect your email address, full name, and the brokerage or agency name you provide.
                </li>
                <li>
                  <strong>Google Sign-In (OAuth / Google Identity Services) Data:</strong> If you choose &ldquo;Sign in with Google,&rdquo; Google provides TwinCover with a signed ID token containing your verified email address, email verification status, and profile name. We do <strong>not</strong> request or receive access to your Google Drive, Gmail, Calendar, Contacts, or any other Google Workspace data.
                </li>
                <li>
                  <strong>Brokerage &amp; Client Workspace Data:</strong> Commercial insurance documents (policies, binders, certificates of insurance, endorsements, quotes), field site photos, voice memos, client records, and letter templates that you upload or create within your workspace.
                </li>
                <li>
                  <strong>Technical &amp; Session Data:</strong> Standard authentication session tokens (JWT stored locally in your browser to keep you signed in) and basic server security/error logs needed to maintain Service reliability.
                </li>
              </ul>
            </section>

            {/* Section 3 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                3. How We Use Your Information
              </h2>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <li>Authenticate your identity and provide tenant-isolated access to your brokerage workspace.</li>
                <li>Display your name and agency details on generated renewal letters, submission packets, and audit trails.</li>
                <li>Process uploaded documents, photos, and audio memos to extract coverage schedules, perform quote comparisons, and answer client-scoped policy questions.</li>
                <li>Maintain security, prevent unauthorized access, and troubleshoot technical issues.</li>
              </ul>
              <p style={{ marginTop: '10px' }}>
                We do <strong>not</strong> sell, rent, or trade your personal information or brokerage data, and we do <strong>not</strong> use your data for third-party advertising or external foundation-model AI training.
              </p>
            </section>

            {/* Section 4 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                4. Google API Services User Data Policy
              </h2>
              <p>
                TwinCover&apos;s use and transfer of information received from Google APIs adheres to the{' '}
                <a
                  href="https://developers.google.com/terms/api-data-user-data-policy"
                  target="_blank"
                  rel="noopener noreferrer"
                  style={{ color: '#2563EB', fontWeight: 600 }}
                >
                  Google API Services User Data Policy
                </a>
                , including the Limited Use requirements. Google account information is used strictly for user authentication and account profile initialization inside TwinCover and is never shared with third-party data brokers, advertisers, or external AI models.
              </p>
            </section>

            {/* Section 5 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Database size={18} color="#2563EB" />
                <span>5. Data Storage, Sovereign Processing &amp; Security</span>
              </h2>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <li>
                  <strong>Authentication Database:</strong> User account records (email, name, agency name, and salted PBKDF2-SHA256 password hashes) are stored in Cloudflare D1 with encrypted-in-transit HTTPS connections and signed 24-hour JWT bearer tokens.
                </li>
                <li>
                  <strong>Sovereign Document &amp; AI Processing:</strong> Policy PDFs, field evidence, extracted schedules, and client-scoped ChromaDB vector indexes are processed on your brokerage&apos;s configured TwinCover sovereign node (local LLM and transcription services) with strict per-client isolation.
                </li>
                <li>
                  <strong>Offline Browser Storage:</strong> For mobile and field-capture resilience, TwinCover may temporarily cache captured media and on-device models locally in your browser&apos;s IndexedDB or Origin Private File System (OPFS) until synced or cleared by you.
                </li>
              </ul>
            </section>

            {/* Section 6 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                6. Data Sharing &amp; Subprocessors
              </h2>
              <p>
                We share information only with infrastructure providers strictly necessary to deliver the Service:
              </p>
              <ul style={{ paddingLeft: '20px', marginTop: '8px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                <li><strong>Cloudflare, Inc.</strong> — Web hosting (Cloudflare Pages), edge authentication functions, and D1 database storage.</li>
                <li><strong>Google LLC</strong> — Identity verification solely when you choose to authenticate via Google Sign-In.</li>
              </ul>
              <p style={{ marginTop: '10px' }}>
                We may also disclose information if required by applicable law, subpoena, or court order, or to protect the rights, safety, and security of TwinCover and its users.
              </p>
            </section>

            {/* Section 7 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                7. Data Retention, Deletion &amp; Your Rights
              </h2>
              <p>
                We retain your account information for as long as your account remains active or as needed to provide the Service. You may:
              </p>
              <ul style={{ paddingLeft: '20px', marginTop: '8px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                <li>Update your name and brokerage/agency profile directly inside the TwinCover Profile page at any time.</li>
                <li>
                  Revoke TwinCover&apos;s Google Sign-In connection at any time via your{' '}
                  <a
                    href="https://myaccount.google.com/permissions"
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ color: '#2563EB', fontWeight: 600 }}
                  >
                    Google Account Permissions
                  </a>{' '}
                  page.
                </li>
                <li>
                  Request access to, export of, or permanent deletion of your account and associated personal data by emailing{' '}
                  <a href="mailto:privacy@twincover.com" style={{ color: '#2563EB', fontWeight: 600 }}>
                    privacy@twincover.com
                  </a>
                  . We fulfill verified deletion requests within 30 days.
                </li>
              </ul>
            </section>

            {/* Section 8 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                8. Changes to This Privacy Policy
              </h2>
              <p>
                We may update this Privacy Policy from time to time to reflect improvements to the Service or changes in applicable law. When we make material updates, we will revise the &ldquo;Effective Date&rdquo; at the top of this page.
              </p>
            </section>

            {/* Section 9 */}
            <section style={{
              padding: '20px',
              borderRadius: '12px',
              background: '#F8FAFC',
              border: '1px solid #E2E8F0',
            }}>
              <h2 style={{ fontSize: '17px', fontWeight: 700, color: '#0F172A', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Mail size={17} color="#2563EB" />
                <span>9. Contact Us</span>
              </h2>
              <p style={{ marginBottom: '6px' }}>
                If you have questions about this Privacy Policy, Google Sign-In data handling, or a data deletion request, please contact us:
              </p>
              <p style={{ fontSize: '14px', color: '#0F172A', fontWeight: 600 }}>
                TwinCover Privacy Team •{' '}
                <a href="mailto:privacy@twincover.com" style={{ color: '#2563EB' }}>
                  privacy@twincover.com
                </a>
              </p>
            </section>
          </div>

          {/* Bottom Cross-Links */}
          <footer style={{
            marginTop: '36px',
            paddingTop: '20px',
            borderTop: '1px solid #E2E8F0',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '12px',
            fontSize: '13px',
            color: '#64748B',
          }}>
            <span>© {new Date().getFullYear()} TwinCover. All rights reserved.</span>
            <div style={{ display: 'flex', gap: '16px' }}>
              <a
                href="/terms"
                onClick={(e) => handleNavClick(e, onOpenTerms)}
                style={{ color: '#2563EB', fontWeight: 600, textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
              >
                <FileText size={14} />
                <span>Terms of Service</span>
              </a>
              <a
                href="/"
                onClick={(e) => handleNavClick(e, onBackHome)}
                style={{ color: '#475569', fontWeight: 600, textDecoration: 'none' }}
              >
                Home
              </a>
            </div>
          </footer>
        </article>
      </div>
    </div>
  );
}
