import React from 'react';
import { Shield, ArrowLeft, FileText, AlertTriangle, Scale, Lock, Mail, CheckCircle2 } from 'lucide-react';

const EFFECTIVE_DATE = 'December 1, 2026';

export default function TermsOfService({ onBackHome, onOpenPrivacy }) {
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
            href="/privacy"
            onClick={(e) => handleNavClick(e, onOpenPrivacy)}
            style={{ fontSize: '13.5px', fontWeight: 600, color: '#2563EB', textDecoration: 'none' }}
          >
            View Privacy Policy →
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
              <FileText size={14} />
              <span>TwinCover Legal Agreement</span>
            </div>

            <h1 style={{ fontSize: 'clamp(26px, 4vw, 34px)', fontWeight: 800, color: '#0F172A', letterSpacing: '-0.02em', marginBottom: '8px' }}>
              Terms of Service
            </h1>
            <p style={{ fontSize: '14px', color: '#64748B' }}>
              Effective Date: <strong>{EFFECTIVE_DATE}</strong> • Applies to <strong>TwinCover</strong> (<code>twincover.com</code>)
            </p>
          </header>

          {/* Important Broker Verification Notice */}
          <div style={{
            padding: '18px 20px',
            borderRadius: '12px',
            background: '#FFFBEB',
            border: '1px solid #FDE68A',
            marginBottom: '30px',
            display: 'flex',
            gap: '12px',
            alignItems: 'flex-start',
          }}>
            <AlertTriangle size={19} color="#B45309" style={{ flexShrink: 0, marginTop: '2px' }} />
            <div style={{ fontSize: '13.5px', color: '#92400E', lineHeight: 1.6 }}>
              <strong>Professional Verification Notice:</strong> TwinCover is a software workflow assistant for commercial insurance professionals. AI-extracted policy schedules, quote comparisons, RAG answers, and drafted letters are decision-support aids and <strong>must be independently reviewed and verified by a licensed broker</strong> before binding coverage, advising clients, or submitting materials to underwriters.
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '28px', fontSize: '14.5px', color: '#334155', lineHeight: 1.7 }}>
            {/* Section 1 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Scale size={18} color="#2563EB" />
                <span>1. Acceptance of Terms</span>
              </h2>
              <p>
                By accessing or using TwinCover at <strong>twincover.com</strong> (the &ldquo;Service&rdquo;), including signing in via email/password or Google Sign-In, you agree to be bound by these Terms of Service (&ldquo;Terms&rdquo;) and our{' '}
                <a
                  href="/privacy"
                  onClick={(e) => handleNavClick(e, onOpenPrivacy)}
                  style={{ color: '#2563EB', fontWeight: 600 }}
                >
                  Privacy Policy
                </a>
                . If you are using the Service on behalf of a brokerage, agency, or other organization, you represent that you have authority to bind that organization to these Terms.
              </p>
            </section>

            {/* Section 2 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                2. Description of Service
              </h2>
              <p>
                TwinCover provides commercial insurance workflow tools including document classification, policy schedule extraction, side-by-side broker verification, pre-bind field capture and submission packet generation, quote comparison, renewal letter drafting, and client-scoped document Q&amp;A. Certain features may be offered in active preview or beta form and may evolve over time.
              </p>
            </section>

            {/* Section 3 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                3. Accounts &amp; Authentication
              </h2>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <li>You must provide accurate account information and keep your login credentials confidential.</li>
                <li>If you sign in using Google Sign-In, your authentication is also subject to Google&apos;s applicable account security controls.</li>
                <li>You are responsible for all activity occurring under your account and must notify us promptly at <a href="mailto:support@twincover.com" style={{ color: '#2563EB', fontWeight: 600 }}>support@twincover.com</a> if you suspect unauthorized access.</li>
              </ul>
            </section>

            {/* Section 4 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <CheckCircle2 size={18} color="#2563EB" />
                <span>4. Broker Responsibility &amp; No Legal/Insurance Advice</span>
              </h2>
              <p>
                TwinCover is not an insurance carrier, licensed brokerage, underwriter, or law firm, and does not provide insurance, legal, or compliance advice. Automated extraction, document classification, quote diffing, and AI-generated drafts can contain omissions or errors. You and your brokerage remain solely responsible for verifying all policy terms, coverage limits, sub-limits, deductibles, endorsements, exclusions, and client communications against source carrier documents.
              </p>
            </section>

            {/* Section 5 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                5. Ownership of Customer Data &amp; Intellectual Property
              </h2>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <li>
                  <strong>Your Data:</strong> You and your brokerage retain 100% ownership of all policies, client files, photos, voice recordings, letterheads, and generated outputs (&ldquo;Customer Data&rdquo;) you upload or create using the Service. You grant TwinCover only the limited license necessary to process Customer Data to deliver the Service to you.
                </li>
                <li>
                  <strong>TwinCover Platform:</strong> All software, user interfaces, workflows, trademarks, and underlying technology comprising TwinCover remain the exclusive property of TwinCover and its licensors.
                </li>
              </ul>
            </section>

            {/* Section 6 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                6. Acceptable Use
              </h2>
              <p style={{ marginBottom: '8px' }}>You agree not to:</p>
              <ul style={{ paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                <li>Use the Service for any unlawful purpose or in violation of applicable insurance, privacy, or data protection regulations.</li>
                <li>Upload content you do not have the legal right to process or share.</li>
                <li>Attempt to reverse engineer, disrupt, overload, or bypass authentication or tenant-isolation controls of the Service.</li>
                <li>Use automated scrapers or unauthorized bots against TwinCover&apos;s APIs or web endpoints.</li>
              </ul>
            </section>

            {/* Section 7 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                7. Disclaimer of Warranties
              </h2>
              <p>
                THE SERVICE IS PROVIDED &ldquo;AS IS&rdquo; AND &ldquo;AS AVAILABLE,&rdquo; WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED, INCLUDING IMPLIED WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, ACCURACY, OR NON-INFRINGEMENT. WE DO NOT WARRANT THAT THE SERVICE WILL BE UNINTERRUPTED, ERROR-FREE, OR THAT AI-ASSISTED OUTPUTS WILL BE COMPLETE OR FREE OF INACCURACIES.
              </p>
            </section>

            {/* Section 8 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                8. Limitation of Liability
              </h2>
              <p>
                TO THE MAXIMUM EXTENT PERMITTED BY LAW, TWINCOVER AND ITS AFFILIATES, OFFICERS, AND CONTRIBUTORS SHALL NOT BE LIABLE FOR ANY INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, OR PUNITIVE DAMAGES, OR ANY LOSS OF PROFITS, REVENUE, DATA, OR COVERAGE ERRORS ARISING FROM YOUR USE OF OR INABILITY TO USE THE SERVICE. IN NO EVENT SHALL TWINCOVER&apos;S AGGREGATE LIABILITY EXCEED THE GREATER OF ONE HUNDRED DOLLARS ($100 USD) OR THE AMOUNT YOU PAID TO TWINCOVER IN THE TWELVE (12) MONTHS PRECEDING THE CLAIM.
              </p>
            </section>

            {/* Section 9 */}
            <section>
              <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#0F172A', marginBottom: '10px' }}>
                9. Suspension, Termination &amp; Changes
              </h2>
              <p>
                You may stop using the Service or request account deletion at any time. We may suspend or terminate access if you materially violate these Terms or pose a security risk to the Service. We may update these Terms periodically; continued use of the Service after updated Terms are posted constitutes acceptance of the revised Terms.
              </p>
            </section>

            {/* Section 10 */}
            <section style={{
              padding: '20px',
              borderRadius: '12px',
              background: '#F8FAFC',
              border: '1px solid #E2E8F0',
            }}>
              <h2 style={{ fontSize: '17px', fontWeight: 700, color: '#0F172A', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <Mail size={17} color="#2563EB" />
                <span>10. Contact Us</span>
              </h2>
              <p style={{ marginBottom: '6px' }}>
                Questions regarding these Terms of Service may be directed to:
              </p>
              <p style={{ fontSize: '14px', color: '#0F172A', fontWeight: 600 }}>
                TwinCover Legal &amp; Support •{' '}
                <a href="mailto:support@twincover.com" style={{ color: '#2563EB' }}>
                  support@twincover.com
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
                href="/privacy"
                onClick={(e) => handleNavClick(e, onOpenPrivacy)}
                style={{ color: '#2563EB', fontWeight: 600, textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
              >
                <Lock size={14} />
                <span>Privacy Policy</span>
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
