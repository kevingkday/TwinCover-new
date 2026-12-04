import React, { useState, useEffect, useRef } from 'react';
import * as pdfjsLib from 'pdfjs-dist';
import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import { ZoomIn, ZoomOut, RotateCcw, RefreshCw, AlertCircle, PenTool } from 'lucide-react';
import { esignApi } from '../api/esignApi';

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

class PdfEditorErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(err) {
    return { hasError: true, message: err?.message || 'Unable to render PDF editor.' };
  }

  componentDidCatch(err) {
    console.error('InteractivePdfFormEditor crashed:', err);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          style={{
            padding: '20px',
            background: '#FEF2F2',
            border: '1px solid #FECACA',
            borderRadius: '10px',
            color: '#991B1B',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}
        >
          <AlertCircle size={16} />
          <span>
            Interactive PDF viewer error: {this.state.message}. Switch to <strong>Saved DB Values</strong> above to edit fields safely.
          </span>
        </div>
      );
    }
    return this.props.children;
  }
}

function pdfRectToViewportBox(rect, viewport) {
  if (!viewport?.transform || !Array.isArray(rect) || rect.length !== 4) return null;
  const [x1, y1, x2, y2] = rect.map(Number);
  if ([x1, y1, x2, y2].some((n) => Number.isNaN(n))) return null;
  const m = viewport.transform;
  const vx1 = x1 * m[0] + y1 * m[2] + m[4];
  const vy1 = x1 * m[1] + y1 * m[3] + m[5];
  const vx2 = x2 * m[0] + y2 * m[2] + m[4];
  const vy2 = x2 * m[1] + y2 * m[3] + m[5];
  return {
    left: Math.min(vx1, vx2),
    top: Math.min(vy1, vy2),
    width: Math.abs(vx2 - vx1),
    height: Math.abs(vy2 - vy1),
  };
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  scale,
  fields,
  values,
  onChangeValue,
  mode = 'broker',
  signaturePreviewUrl = null,
  typedSignaturePreview = '',
  onClickSignatureBox = null,
}) {
  const canvasRef = useRef(null);
  const [viewportInfo, setViewportInfo] = useState(null);

  useEffect(() => {
    let cancelled = false;
    let renderTask = null;

    const renderPage = async () => {
      try {
        const page = await pdfDoc.getPage(pageNumber);
        if (cancelled) return;
        const viewport = page.getViewport({ scale });
        const dpr = window.devicePixelRatio || 1;
        const canvas = canvasRef.current;
        if (!canvas) return;

        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${viewport.width}px`;
        canvas.style.height = `${viewport.height}px`;

        const ctx = canvas.getContext('2d');
        ctx.setTransform(1, 0, 0, 1, 0, 0);

        renderTask = page.render({
          canvasContext: ctx,
          viewport,
          transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null,
          annotationMode: pdfjsLib.AnnotationMode?.DISABLE ?? 0,
        });
        await renderTask.promise;
        if (!cancelled) {
          setViewportInfo({ viewport, width: viewport.width, height: viewport.height });
        }
      } catch (err) {
        if (err?.name !== 'RenderingCancelledException') {
          console.error(`Failed to render PDF page ${pageNumber}:`, err);
        }
      }
    };

    renderPage();
    return () => {
      cancelled = true;
      try {
        renderTask?.cancel();
      } catch {}
    };
  }, [pdfDoc, pageNumber, scale]);

  const toBoxStyle = (rect) => pdfRectToViewportBox(rect, viewportInfo?.viewport);

  const pageFields = (fields || []).filter((f) => Number(f.page || 1) === pageNumber);

  return (
    <div
      style={{
        position: 'relative',
        margin: '0 auto 20px auto',
        width: viewportInfo ? `${viewportInfo.width}px` : 'auto',
        height: viewportInfo ? `${viewportInfo.height}px` : 'auto',
        boxShadow: '0 6px 24px rgba(15, 23, 42, 0.12)',
        border: '1px solid #CBD5E1',
        borderRadius: '4px',
        background: '#FFFFFF',
      }}
    >
      <canvas ref={canvasRef} style={{ display: 'block' }} />

      {/* 1:1 Interactive AcroForm Inputs Directly Inside the PDF Boxes */}
      {viewportInfo &&
        pageFields.map((field) => {
          const val = values[field.name] ?? field.value ?? '';
          const tooltip = field.source_hint
            ? `${field.label} (${field.source_hint})`
            : field.label;

          // Merged Yes / No radio checkbox pair — render clickable square on EACH box!
          if (field.field_type === 'radio' && field.widget_rects && typeof field.widget_rects === 'object') {
            return Object.entries(field.widget_rects).map(([optLabel, info]) => {
              if (!info || Number(info.page || 1) !== pageNumber) return null;
              const box = toBoxStyle(info.rect);
              if (!box) return null;
              const isSelected = String(val || '').toLowerCase() === optLabel.toLowerCase();
              return (
                <button
                  key={`${field.name}_${optLabel}`}
                  type="button"
                  title={`${field.label} — Select "${optLabel}"`}
                  onClick={() => onChangeValue(field.name, isSelected ? '' : optLabel)}
                  style={{
                    position: 'absolute',
                    left: `${box.left}px`,
                    top: `${box.top}px`,
                    width: `${Math.max(14, box.width)}px`,
                    height: `${Math.max(14, box.height)}px`,
                    padding: 0,
                    margin: 0,
                    background: isSelected ? 'rgba(37, 99, 235, 0.14)' : 'rgba(239, 246, 255, 0.65)',
                    border: isSelected ? '1.5px solid #2563EB' : '1px solid rgba(37, 99, 235, 0.45)',
                    borderRadius: '2px',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: `${Math.max(11, Math.min(16, box.height * 0.85))}px`,
                    fontWeight: 800,
                    color: '#0F172A',
                    lineHeight: 1,
                  }}
                >
                  {isSelected ? '✓' : ''}
                </button>
              );
            });
          }

          const box = toBoxStyle(field.rect);
          if (!box) return null;

          // Signature box — interactive for client signing, placeholder for broker
          if (field.field_type === 'signature') {
            if (mode === 'client') {
              const hasSig = Boolean(signaturePreviewUrl || (typedSignaturePreview && typedSignaturePreview.trim()));
              return (
                <button
                  key={field.name}
                  type="button"
                  onClick={() => onClickSignatureBox?.()}
                  title={hasSig ? 'Click to update your signature' : 'Click here to sign'}
                  style={{
                    position: 'absolute',
                    left: `${box.left}px`,
                    top: `${box.top}px`,
                    width: `${box.width}px`,
                    height: `${box.height}px`,
                    padding: '2px 6px',
                    background: hasSig ? 'rgba(255, 255, 255, 0.96)' : 'rgba(219, 234, 254, 0.9)',
                    border: hasSig ? '1.5px solid #059669' : '2px dashed #2563EB',
                    borderRadius: '4px',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: '6px',
                    color: '#1D4ED8',
                    fontSize: `${Math.max(10.5, Math.min(13, box.height * 0.42))}px`,
                    fontWeight: 800,
                    overflow: 'hidden',
                  }}
                >
                  {signaturePreviewUrl ? (
                    <img
                      src={signaturePreviewUrl}
                      alt="Your signature"
                      style={{ maxWidth: '100%', maxHeight: '100%', objectFit: 'contain' }}
                    />
                  ) : typedSignaturePreview && typedSignaturePreview.trim() ? (
                    <span
                      style={{
                        fontFamily: 'Georgia, "Times New Roman", serif',
                        fontStyle: 'italic',
                        fontSize: `${Math.max(14, Math.min(24, box.height * 0.68))}px`,
                        color: '#0F172A',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {typedSignaturePreview}
                    </span>
                  ) : (
                    <>
                      <PenTool size={13} />
                      <span>Click Here to Sign</span>
                    </>
                  )}
                </button>
              );
            }

            return (
              <div
                key={field.name}
                title="Signature area (client signs here)"
                style={{
                  position: 'absolute',
                  left: `${box.left}px`,
                  top: `${box.top}px`,
                  width: `${box.width}px`,
                  height: `${box.height}px`,
                  background: 'rgba(239, 246, 255, 0.55)',
                  border: '1.5px dashed #2563EB',
                  borderRadius: '4px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: '5px',
                  color: '#1D4ED8',
                  fontSize: `${Math.max(10, Math.min(12.5, box.height * 0.38))}px`,
                  fontWeight: 700,
                  pointerEvents: 'none',
                }}
              >
                <PenTool size={12} />
                <span>Client Signature Box</span>
              </div>
            );
          }

          // Single checkbox
          if (field.field_type === 'checkbox') {
            const checked = Boolean(val);
            return (
              <button
                key={field.name}
                type="button"
                title={tooltip}
                onClick={() => onChangeValue(field.name, !checked)}
                style={{
                  position: 'absolute',
                  left: `${box.left}px`,
                  top: `${box.top}px`,
                  width: `${Math.max(14, box.width)}px`,
                  height: `${Math.max(14, box.height)}px`,
                  padding: 0,
                  background: checked ? 'rgba(37, 99, 235, 0.14)' : 'rgba(239, 246, 255, 0.65)',
                  border: checked ? '1.5px solid #2563EB' : '1px solid rgba(37, 99, 235, 0.45)',
                  borderRadius: '2px',
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  fontSize: `${Math.max(11, Math.min(16, box.height * 0.85))}px`,
                  fontWeight: 800,
                  color: '#0F172A',
                  lineHeight: 1,
                }}
              >
                {checked ? '✓' : ''}
              </button>
            );
          }

          // Multi-line textarea box
          if (field.field_type === 'textarea' || box.height > 36) {
            return (
              <textarea
                key={field.name}
                title={tooltip}
                value={val}
                onChange={(e) => onChangeValue(field.name, e.target.value)}
                style={{
                  position: 'absolute',
                  left: `${box.left}px`,
                  top: `${box.top}px`,
                  width: `${box.width}px`,
                  height: `${box.height}px`,
                  padding: '2px 5px',
                  fontSize: `${Math.max(10, Math.min(13, scale * 9.5))}px`,
                  fontFamily: 'Helvetica, Arial, sans-serif',
                  color: '#0F172A',
                  background: val ? 'rgba(255, 255, 255, 0.92)' : 'rgba(239, 246, 255, 0.72)',
                  border: '1px solid rgba(37, 99, 235, 0.35)',
                  borderRadius: '2px',
                  resize: 'none',
                  outline: 'none',
                  boxSizing: 'border-box',
                }}
              />
            );
          }

          // Standard text / numeric / date input directly inside the PDF cell
          return (
            <input
              key={field.name}
              type="text"
              title={tooltip}
              value={val}
              onChange={(e) => onChangeValue(field.name, e.target.value)}
              style={{
                position: 'absolute',
                left: `${box.left}px`,
                top: `${box.top}px`,
                width: `${box.width}px`,
                height: `${box.height}px`,
                padding: '0 5px',
                fontSize: `${Math.max(10, Math.min(14, box.height * 0.62))}px`,
                fontFamily: 'Helvetica, Arial, sans-serif',
                fontWeight: 500,
                color: '#0F172A',
                background: val ? 'rgba(255, 255, 255, 0.95)' : 'rgba(239, 246, 255, 0.75)',
                border: '1px solid rgba(37, 99, 235, 0.35)',
                borderRadius: '2px',
                outline: 'none',
                boxSizing: 'border-box',
              }}
            />
          );
        })}
    </div>
  );
}

function InteractivePdfFormEditorInner({
  requestId = null,
  publicToken = null,
  mode = 'broker',
  fields,
  values,
  onChangeValue,
  signaturePreviewUrl = null,
  typedSignaturePreview = '',
  onClickSignatureBox = null,
}) {
  const [pdfDoc, setPdfDoc] = useState(null);
  const [numPages, setNumPages] = useState(0);
  const [scale, setScale] = useState(1.0);
  const [fitScale, setFitScale] = useState(1.0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const containerRef = useRef(null);

  useEffect(() => {
    let active = true;
    let loadedDoc = null;

    const loadPdf = async () => {
      setLoading(true);
      setError(null);
      try {
        const buf = publicToken
          ? await esignApi.fetchPublicBlankPdfArrayBuffer(publicToken)
          : await esignApi.fetchBlankPdfArrayBuffer(requestId);
        if (!active) return;
        const loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(buf) });
        loadedDoc = await loadingTask.promise;
        if (!active) {
          loadedDoc.destroy();
          return;
        }
        // Compute auto-fit scale from Page 1's actual width (portrait or landscape) so it never scrolls left/right
        const firstPage = await loadedDoc.getPage(1);
        if (!active) {
          loadedDoc.destroy();
          return;
        }
        const baseWidth = firstPage.getViewport({ scale: 1 }).width || 612;
        const availW = Math.max(
          320,
          (containerRef.current?.clientWidth || Math.min(window.innerWidth - 64, 1080)) - 36
        );
        const computedFit = Number(Math.min(1.35, Math.max(0.55, availW / baseWidth)).toFixed(2));
        setFitScale(computedFit);
        setScale(computedFit);
        setPdfDoc(loadedDoc);
        setNumPages(loadedDoc.numPages);
      } catch (err) {
        if (!active) return;
        setError(err.message || 'Unable to load carrier PDF into editor.');
      } finally {
        if (active) setLoading(false);
      }
    };

    if (publicToken || requestId) {
      loadPdf();
    }
    return () => {
      active = false;
      try {
        loadedDoc?.destroy();
      } catch {}
    };
  }, [requestId, publicToken]);

  if (loading) {
    return (
      <div
        ref={containerRef}
        style={{ padding: '48px 20px', textAlign: 'center', color: '#475569', background: '#F1F5F9', borderRadius: '10px', border: '1px solid #E2E8F0' }}
      >
        <RefreshCw size={24} className="animate-spin" color="#2563EB" />
        <div style={{ marginTop: '10px', fontSize: '13.5px', fontWeight: 600 }}>
          Loading interactive carrier PDF...
        </div>
      </div>
    );
  }

  if (error || !pdfDoc) {
    return (
      <div style={{ padding: '24px', background: '#FEF2F2', border: '1px solid #FECACA', borderRadius: '10px', color: '#991B1B', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '8px' }}>
        <AlertCircle size={16} />
        <span>{error || 'Unable to render interactive PDF.'}</span>
      </div>
    );
  }

  return (
    <div ref={containerRef} style={{ background: '#F1F5F9', border: '1px solid #CBD5E1', borderRadius: '12px', overflow: 'hidden' }}>
      {/* Interactive PDF Toolbar */}
      <div
        style={{
          padding: '10px 14px',
          background: '#FFFFFF',
          borderBottom: '1px solid #E2E8F0',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '8px',
        }}
      >
        <div style={{ fontSize: '12px', color: '#475569' }}>
          {mode === 'client' ? (
            <>
              <strong style={{ color: '#0F172A' }}>Review &amp; Edit Directly on the Form:</strong> Click any shaded box to update figures or check Yes/No, then click <strong>Click Here to Sign</strong> at the bottom.
            </>
          ) : (
            <>
              <strong style={{ color: '#0F172A' }}>Direct PDF Form Editing:</strong> Click any shaded box on the carrier PDF below to type or check Yes/No. Hover any box to see its field label.
            </>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <button
            type="button"
            onClick={() => setScale((s) => Math.max(0.85, Number((s - 0.15).toFixed(2))))}
            className="btn btn-secondary btn-sm"
            style={{ padding: '4px 8px' }}
            title="Zoom Out"
          >
            <ZoomOut size={14} />
          </button>
          <span style={{ fontSize: '12px', fontWeight: 700, color: '#0F172A', minWidth: '46px', textAlign: 'center' }}>
            {Math.round(scale * 100)}%
          </span>
          <button
            type="button"
            onClick={() => setScale((s) => Math.min(2.2, Number((s + 0.15).toFixed(2))))}
            className="btn btn-secondary btn-sm"
            style={{ padding: '4px 8px' }}
            title="Zoom In"
          >
            <ZoomIn size={14} />
          </button>
          <button
            type="button"
            onClick={() => setScale(fitScale)}
            className="btn btn-ghost btn-sm"
            style={{ padding: '4px 8px' }}
            title="Fit to Width"
          >
            <RotateCcw size={13} />
          </button>
        </div>
      </div>

      {/* Scrollable Rendered PDF Pages */}
      <div style={{ padding: '20px 16px', overflowX: 'auto', maxHeight: mode === 'client' ? 'none' : '880px', overflowY: mode === 'client' ? 'visible' : 'auto' }}>
        {Array.from({ length: numPages }, (_, i) => (
          <PdfPageCanvas
            key={i + 1}
            pdfDoc={pdfDoc}
            pageNumber={i + 1}
            scale={scale}
            fields={fields}
            values={values}
            onChangeValue={onChangeValue}
            mode={mode}
            signaturePreviewUrl={signaturePreviewUrl}
            typedSignaturePreview={typedSignaturePreview}
            onClickSignatureBox={onClickSignatureBox}
          />
        ))}
      </div>
    </div>
  );
}

export default function InteractivePdfFormEditor(props) {
  return (
    <PdfEditorErrorBoundary>
      <InteractivePdfFormEditorInner {...props} />
    </PdfEditorErrorBoundary>
  );
}
