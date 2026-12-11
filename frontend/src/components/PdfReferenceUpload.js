import React, { useEffect, useRef, useState } from 'react';
import api from '../api';
import { useToast } from '../contexts/ToastContext';
import {
  ANALYZE_UPLOAD_TIMEOUT_MS,
  stripDocxMedia,
  FileReadError,
  FILE_READ_MESSAGE,
  describeAnalyzeError,
} from '../utils/docxUpload';
import { SAVED_MESSAGE, ALREADY_SAVED_MESSAGE } from './SaveLinkField';

export const NOT_A_PDF_MESSAGE = 'Choose a PDF file.';
export const NO_PDF_TEXT_MESSAGE = 'Loore could not read a PDF from this file.';
export const TRUNCATED_SAVED_MESSAGE =
  'Saved. The PDF was longer than a reference holds, so only its beginning was saved.';
const SAVE_FAILED_MESSAGE = 'Could not save the PDF. Please try again.';

/** The toast for a refusal that arrives after the part was closed. */
export function pdfNotSavedMessage(reason) {
  if (reason === SAVE_FAILED_MESSAGE) return reason;
  const t = (reason || '').trim();
  return `Could not save the PDF. ${/[.!?]$/.test(t) ? t : `${t}.`}`;
}

const lineStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  color: 'var(--text-secondary)', margin: '10px 0 0 0', lineHeight: 1.6,
};

const buttonStyle = {
  display: 'inline-block',
  padding: '8px 18px', background: 'var(--accent)', border: 'none',
  borderRadius: '6px', color: 'var(--bg-deep)',
  fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 400,
  cursor: 'pointer',
};

const ghostButtonStyle = {
  ...buttonStyle, background: 'none',
  border: '1px solid var(--border)', color: 'var(--text-muted)',
};

// "Choose a PDF": the quieter second way in the Save a reference dialog
// (the link field's filled Save is the first), so outlined, in the
// secondary text colour for contrast on the card.
const chooseButtonStyle = { ...ghostButtonStyle, color: 'var(--text-secondary)' };

/**
 * A PDF someone else wrote, saved as a reference (the PDF part of the
 * References page's Save a reference dialog, SaveReferenceModal; a card
 * under "Add from other sources" until 2026-12-11). The same two requests the Import page used
 * when the person answered "Someone else's" until 2026-12-10: the file is
 * read by POST /import/analyze, then POST /import/confirm with
 * whose_writing "someone_else" keeps it as one reference
 * (_save_pdf_reference), never as the person's entries. Between the two,
 * the person sees what was read and saves it, or cancels.
 *
 * `onSaved(id)` after a new reference; `onAlreadySaved(id)` when the same
 * PDF was saved before. `autoFocus` puts the keyboard focus on "Choose a
 * PDF" when it appears (a link to /references#pdf); once a PDF is read,
 * the focus moves to "Save as a reference".
 */
function PdfReferenceUpload({ onSaved, onAlreadySaved, autoFocus = false }) {
  // 'uploading' | 'reading' | 'saving' while a request runs
  const [stage, setStage] = useState(null);
  const [percent, setPercent] = useState(null);
  const [analyzed, setAnalyzed] = useState(null);
  const [error, setError] = useState('');
  const { addToast } = useToast();
  const busy = stage !== null;
  const inputRef = useRef(null);
  const chooseRef = useRef(null);
  const saveRef = useRef(null);
  // False once the part is gone (its dialog closed while a save ran).
  const shown = useRef(true);
  useEffect(() => {
    shown.current = true;
    return () => { shown.current = false; };
  }, []);

  useEffect(() => {
    if (autoFocus && chooseRef.current) chooseRef.current.focus();
  }, [autoFocus]);

  useEffect(() => {
    if (analyzed && saveRef.current) saveRef.current.focus();
  }, [analyzed]);

  const pick = async (event) => {
    const picked = event.target.files && event.target.files[0];
    // Reset so picking the same file again after an error fires onChange
    event.target.value = '';
    if (!picked) return;
    setError('');
    setAnalyzed(null);
    if (!/\.pdf$/i.test(picked.name || '')) {
      setError(NOT_A_PDF_MESSAGE);
      return;
    }
    setStage('uploading');
    setPercent(0);
    // An in-memory copy, as the Import page uploads: a file picked from a
    // cloud app on Android can fail when it is read again during upload.
    let file;
    try {
      file = await stripDocxMedia(picked);
    } catch (err) {
      setError(err instanceof FileReadError ? err.message : FILE_READ_MESSAGE);
      setStage(null);
      setPercent(null);
      return;
    }
    const form = new FormData();
    form.append('zip_file', file);
    try {
      const res = await api.post('/import/analyze', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: ANALYZE_UPLOAD_TIMEOUT_MS,
        onUploadProgress: (e) => {
          if (!e.total) return;
          setPercent(Math.min(100, Math.round((e.loaded / e.total) * 100)));
          if (e.loaded >= e.total) setStage('reading');
        },
      });
      const entry = ((res.data && res.data.files) || [])
        .find((f) => f.source_format === 'pdf');
      if (entry) setAnalyzed(entry);
      else setError(NO_PDF_TEXT_MESSAGE);
    } catch (err) {
      setError(describeAnalyzeError(err, picked));
    }
    setStage(null);
    setPercent(null);
  };

  const save = async () => {
    if (!analyzed || busy) return;
    setStage('saving');
    setError('');
    try {
      const res = await api.post('/import/confirm', {
        files: [analyzed],
        import_type: 'separate_nodes',
        date_ordering: 'modified',
        privacy_level: 'private',
        whose_writing: 'someone_else',
      });
      const data = res.data || {};
      setAnalyzed(null);
      if (data.created) {
        addToast(data.truncated ? TRUNCATED_SAVED_MESSAGE : SAVED_MESSAGE,
          data.truncated ? 6000 : 3000);
        if (onSaved) onSaved(data.reference_id);
      } else {
        addToast(ALREADY_SAVED_MESSAGE, 3000);
        if (onAlreadySaved) onAlreadySaved(data.reference_id);
      }
    } catch (err) {
      const reason = (err.response && err.response.data && err.response.data.error)
        || SAVE_FAILED_MESSAGE;
      // Here, or, when the part was closed meanwhile, as a toast: a
      // refusal must not pass for a save that worked.
      if (shown.current) setError(reason);
      else addToast(pdfNotSavedMessage(reason), 6000);
    }
    setStage(null);
  };

  const ref = (analyzed && analyzed.reference) || {};
  const title = ref.title || (analyzed && analyzed.filename_without_ext) || '';

  return (
    <div>
      {analyzed ? (
        <div data-testid="pdf-reference-confirm">
          <p style={{ ...lineStyle, marginTop: 0 }}>
            {`“${title}”`}
            {ref.author ? ` by ${ref.author}` : ''}
            {`, ${analyzed.pages} page${analyzed.pages === 1 ? '' : 's'}`}
            {analyzed.chapters > 0 ? `, ${analyzed.chapters} chapters from its bookmarks` : ''}.
            {ref.truncated
              ? ` This PDF is longer than a reference holds: only the first ${(ref.char_cap || 0).toLocaleString()} characters are saved.`
              : ''}
          </p>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginTop: '12px' }}>
            <button ref={saveRef} type="button" onClick={save} disabled={busy} style={buttonStyle}>
              {stage === 'saving' ? 'Saving…' : 'Save as a reference'}
            </button>
            <button
              type="button"
              onClick={() => { setAnalyzed(null); setError(''); }}
              disabled={busy}
              style={ghostButtonStyle}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        // A button (a label is not reachable with the keyboard) that opens
        // the hidden file input.
        <>
          <button
            ref={chooseRef}
            type="button"
            onClick={() => inputRef.current && inputRef.current.click()}
            disabled={busy}
            style={{ ...chooseButtonStyle, opacity: busy ? 0.6 : 1, cursor: busy ? 'default' : 'pointer' }}
          >
            {stage === 'uploading'
              ? `Uploading…${percent != null ? ` ${percent} %` : ''}`
              : stage === 'reading' ? 'Reading the PDF…' : 'Choose a PDF'}
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            aria-label="Choose a PDF"
            onChange={pick}
            disabled={busy}
            style={{ display: 'none' }}
          />
        </>
      )}
      {error && <p role="alert" style={{ ...lineStyle, color: 'var(--accent)' }}>{error}</p>}
    </div>
  );
}

export default PdfReferenceUpload;
