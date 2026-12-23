import React, { useEffect } from 'react';

// Shared look of first letters' controls (the reflection's choice on the
// letter page, Admin -> Cohorts): the app's dialog and button shapes
// (PublicReplyDialog, DeleteConfirmDialog), one column, left-aligned.

const baseButton = {
  minHeight: '46px', padding: '0 20px', borderRadius: '6px',
  fontFamily: 'var(--sans)', fontSize: '0.94rem', cursor: 'pointer',
};

export const quietButton = {
  ...baseButton, fontWeight: 300, background: 'transparent',
  border: '1px solid var(--border-hover)', color: 'var(--text-secondary)',
};

export const plainButton = {
  ...baseButton, fontWeight: 300, background: 'transparent',
  border: '1px solid var(--border-hover)', color: 'var(--text-primary)',
};

export const accentButton = {
  ...baseButton, padding: '0 24px', fontWeight: 400,
  background: 'var(--accent)', border: '1px solid var(--accent)',
  color: 'var(--bg-deep)',
};

export const textStyle = {
  margin: 0, fontSize: '0.98rem', lineHeight: 1.6,
  color: 'var(--text-secondary)', maxWidth: '600px',
};

export const errorStyle = {
  margin: 0, fontSize: '0.9rem', lineHeight: 1.5, color: 'var(--error)',
};

export const rowStyle = {
  display: 'flex', gap: '10px', flexWrap: 'wrap', alignItems: 'center',
};

const sectionStyle = {
  display: 'flex', flexDirection: 'column', gap: '12px',
};

const h2Style = {
  margin: 0, fontFamily: 'var(--serif)', fontWeight: 500,
  fontSize: '1.6rem', lineHeight: 1.2, color: 'var(--text-primary)',
};

export function Section({ title, children, labelledBy }) {
  return (
    <section aria-labelledby={labelledBy} style={sectionStyle}>
      {title && <h2 id={labelledBy} style={h2Style}>{title}</h2>}
      {children}
    </section>
  );
}

const overlayStyle = {
  position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
  backgroundColor: 'rgba(0,0,0,0.7)',
  backdropFilter: 'blur(8px)', WebkitBackdropFilter: 'blur(8px)',
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  zIndex: 1100,
};

const cardStyle = {
  background: 'var(--bg-card)',
  border: '1px solid var(--border-hover)',
  borderRadius: '12px',
  padding: '30px 32px',
  width: '480px', maxWidth: '92vw',
  display: 'flex', flexDirection: 'column', gap: '14px',
};

const titleStyle = {
  margin: 0, fontFamily: 'var(--serif)', fontWeight: 500,
  fontSize: '1.75rem', lineHeight: 1.2, color: 'var(--text-primary)',
};

const bodyStyle = {
  margin: 0, fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '1rem', lineHeight: 1.55, color: 'var(--text-primary)',
};

const noteStyle = {
  margin: 0, fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.875rem', lineHeight: 1.55, color: 'var(--text-secondary)',
};

/** A dialog that asks before an act: Cancel, or `confirmLabel`. */
export function ConfirmDialog({
  open, title, body, note = null, confirmLabel, busy = false, onClose, onConfirm,
}) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div style={overlayStyle} onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="cohort-confirm-title"
        style={cardStyle} onClick={(e) => e.stopPropagation()}>
        <h2 id="cohort-confirm-title" style={titleStyle}>{title}</h2>
        {body && <p style={bodyStyle}>{body}</p>}
        {note && <p style={noteStyle}>{note}</p>}
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '6px', flexWrap: 'wrap' }}>
          <button type="button" style={quietButton} onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" style={accentButton} onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
