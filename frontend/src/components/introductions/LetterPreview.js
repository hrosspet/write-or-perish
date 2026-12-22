import React, { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import useEscapeKey from '../../hooks/useEscapeKey';
import { OWN } from '../../utils/introductions';
import Letter from './Letter';

/** The other person's page over the window, as they will see it. */
export default function LetterPreview({ letter, onClose }) {
  const closeRef = useRef(null);
  const rootRef = useRef(null);
  useEscapeKey(onClose);
  useEffect(() => {
    if (closeRef.current) closeRef.current.focus();
    const before = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = before; };
  }, []);
  // Tab stays in the preview.
  const onKeyDown = (e) => {
    if (e.key !== 'Tab') return;
    const all = [...rootRef.current.querySelectorAll('a[href], button')];
    const first = all[0];
    const last = all[all.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  return createPortal(
    <div className="intro intro-preview" role="dialog" aria-modal="true" aria-labelledby="intro-preview-title"
      ref={rootRef} onKeyDown={onKeyDown}>
      <div className="intro-preview-bar">
        <button type="button" className="intro-btn" ref={closeRef} onClick={onClose}>{OWN.close}</button>
      </div>
      <Letter letter={{ ...letter, own: true }} titleId="intro-preview-title" />
    </div>,
    document.body,
  );
}
