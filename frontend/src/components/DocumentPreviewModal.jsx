import React, { useState, useEffect } from 'react';
import {
  X,
  Download,
  ExternalLink,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  AlertCircle,
} from 'lucide-react';
import { intakeApi } from '../api/intakeApi';
import { submissionsApi } from '../api/submissionsApi';

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function detectPreviewKind(filename = '', contentType = '') {
  const name = String(filename || '').toLowerCase();
  const mime = String(contentType || '').toLowerCase();
  if (mime === 'application/pdf' || name.endsWith('.pdf')) return 'pdf';
  if (mime.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(name)) return 'image';
  if (mime.startsWith('text/') || /\.(txt|csv|md|json|log)$/i.test(name)) return 'text';
  return 'other';
}

export default function DocumentPreviewModal({ target, onClose }) {
  // target = { source: 'artifact' | 'intake_attachment', artifactId?, emailId?, attachmentIndex?, filename, contentType?, size? }
  const [blobUrl, setBlobUrl] = useState(null);
  const [textContent, setTextContent] = useState(null);
  const [detectedMime, setDetectedMime] = useState(target?.contentType || '');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!target) return;
    let active = true;
    let createdUrl = null;

    const loadFile = async () => {
      setLoading(true);
      setError(null);
      setTextContent(null);
      try {
        let blob;
        if (target.artifactId) {
          blob = await submissionsApi.fetchEvidenceArtifactBlob(target.artifactId);
        } else if (target.emailId !== undefined && target.attachmentIndex !== undefined) {
          blob = await intakeApi.fetchEmailAttachmentBlob(target.emailId, target.attachmentIndex);
        } else {
          throw new Error('Missing attachment reference.');
        }
        if (!active) return;

        const effectiveMime = blob.type && blob.type !== 'application/octet-stream'
          ? blob.type
          : (target.contentType || (String(target.filename || '').toLowerCase().endsWith('.pdf') ? 'application/pdf' : ''));
        setDetectedMime(effectiveMime);

        // Ensure PDF blobs carry application/pdf so Chrome's built-in PDF viewer renders cleanly in iframe
        const typedBlob = effectiveMime && blob.type !== effectiveMime
          ? new Blob([blob], { type: effectiveMime })
          : blob;

        const kind = detectPreviewKind(target.filename, effectiveMime);
        if (kind === 'text') {
          const txt = await typedBlob.text();
          if (!active) return;
          setTextContent(txt);
        }
        createdUrl = window.URL.createObjectURL(typedBlob);
        setBlobUrl(createdUrl);
      } catch (err) {
        if (!active) return;
        setError(err.message || 'Unable to load attachment preview.');
      } finally {
        if (active) setLoading(false);
      }
    };

    loadFile();
    return () => {
      active = false;
      if (createdUrl) {
        window.URL.revokeObjectURL(createdUrl);
      }
    };
  }, [target]);

  if (!target) return null;

  const filename = target.filename || 'Attachment';
  const kind = detectPreviewKind(filename, detectedMime || target.contentType);
  const sizeLabel = formatBytes(target.size);

  const handleDownload = () => {
    if (!blobUrl) return;
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1300,
        background: 'rgba(15, 23, 42, 0.55)',
        backdropFilter: 'blur(3px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '20px',
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: '1060px',
          height: kind === 'pdf' ? '88vh' : 'auto',
          maxHeight: '90vh',
          background: '#FFFFFF',
          borderRadius: '14px',
          border: '1px solid #E2E8F0',
          boxShadow: '0 24px 60px rgba(15, 23, 42, 0.28)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: '13px 18px',
            borderBottom: '1px solid #E2E8F0',
            background: '#F8FAFC',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', minWidth: 0 }}>
            <div
              style={{
                width: '30px',
                height: '30px',
                borderRadius: '8px',
                background: '#EFF6FF',
                border: '1px solid #BFDBFE',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#2563EB',
                flexShrink: 0,
              }}
            >
              {kind === 'image' ? <ImageIcon size={15} /> : <FileText size={15} />}
            </div>
            <div style={{ minWidth: 0 }}>
              <div
                style={{
                  fontSize: '14px',
                  fontWeight: 700,
                  color: '#0F172A',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
                title={filename}
              >
                {filename}
              </div>
              <div style={{ fontSize: '11.5px', color: '#64748B' }}>
                {kind === 'pdf' ? 'PDF Document' : kind === 'image' ? 'Image' : kind === 'text' ? 'Text Document' : 'Attachment'}
                {sizeLabel ? ` · ${sizeLabel}` : ''}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
            {blobUrl && (kind === 'pdf' || kind === 'image') && (
              <a
                href={blobUrl}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px', textDecoration: 'none' }}
              >
                <ExternalLink size={13} />
                <span>Open in Tab</span>
              </a>
            )}
            <button
              type="button"
              disabled={!blobUrl}
              onClick={handleDownload}
              className="btn btn-primary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px' }}
            >
              <Download size={13} />
              <span>Download</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="btn btn-ghost btn-sm"
              style={{ padding: '6px' }}
              aria-label="Close preview"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Preview Content */}
        <div style={{ flex: 1, overflow: 'auto', background: '#F1F5F9', display: 'flex', flexDirection: 'column' }}>
          {loading ? (
            <div style={{ padding: '64px 20px', textAlign: 'center', color: '#475569' }}>
              <RefreshCw size={24} className="animate-spin" color="#2563EB" style={{ margin: '0 auto 10px auto' }} />
              <div style={{ fontSize: '13.5px', fontWeight: 600 }}>Loading preview...</div>
            </div>
          ) : error ? (
            <div style={{ padding: '32px 24px', textAlign: 'center', color: '#991B1B' }}>
              <AlertCircle size={26} style={{ margin: '0 auto 8px auto' }} />
              <div style={{ fontSize: '13.5px', fontWeight: 600 }}>{error}</div>
            </div>
          ) : kind === 'pdf' && blobUrl ? (
            <iframe
              title={filename}
              src={blobUrl}
              style={{ width: '100%', flex: 1, minHeight: '72vh', border: 'none', background: '#FFFFFF' }}
            />
          ) : kind === 'image' && blobUrl ? (
            <div style={{ padding: '20px', display: 'flex', justifyContent: 'center', alignItems: 'center', flex: 1 }}>
              <img
                src={blobUrl}
                alt={filename}
                style={{ maxWidth: '100%', maxHeight: '76vh', borderRadius: '8px', boxShadow: '0 8px 24px rgba(15,23,42,0.15)', background: '#FFFFFF' }}
              />
            </div>
          ) : kind === 'text' && textContent !== null ? (
            <pre
              style={{
                margin: 0,
                padding: '18px 20px',
                fontSize: '12.5px',
                lineHeight: 1.55,
                color: '#0F172A',
                background: '#FFFFFF',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                flex: 1,
                fontFamily: 'var(--font-mono)',
              }}
            >
              {textContent}
            </pre>
          ) : (
            <div style={{ padding: '54px 24px', textAlign: 'center', color: '#475569' }}>
              <FileText size={36} color="#64748B" style={{ margin: '0 auto 10px auto' }} />
              <div style={{ fontSize: '14.5px', fontWeight: 700, color: '#0F172A', marginBottom: '6px' }}>
                Inline preview isn&apos;t available for this file type
              </div>
              <p style={{ fontSize: '13px', margin: '0 0 16px 0' }}>
                Click <strong>Download</strong> above to open <strong>{filename}</strong> locally.
              </p>
              <button
                type="button"
                onClick={handleDownload}
                className="btn btn-primary btn-sm"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
              >
                <Download size={14} />
                <span>Download {filename}</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
