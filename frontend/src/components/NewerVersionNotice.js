import React from 'react';
import { useToast } from '../contexts/ToastContext';
import { formatDateTime } from '../utils/date';
import { stricterThan } from '../utils/recordingSettings';

const buttonStyle = {
  padding: '6px 14px',
  background: 'none',
  border: '1px solid var(--border)',
  borderRadius: '6px',
  color: 'var(--text-secondary)',
  fontFamily: 'var(--sans)',
  fontSize: '0.8rem',
  fontWeight: 400,
  cursor: 'pointer',
};

const noteStyle = {
  margin: '0 0 10px',
  fontFamily: 'var(--sans)',
  fontSize: '0.85rem',
  fontWeight: 300,
  color: 'var(--text-primary)',
  lineHeight: 1.5,
};

function useCopy() {
  const { addToast } = useToast();
  return async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      addToast('Copied your text');
    } catch (err) {
      addToast("Couldn't copy; select the text and copy it instead");
    }
  };
}

/**
 * An edit form's Save was refused: the text changed since the form was
 * opened (#799). Says what to do and copies the form's text; the form keeps
 * the text and stays open.
 */
export function NewerVersionNotice({ message, text }) {
  const copy = useCopy();
  return (
    <div role="alert" style={{
      border: '1px solid var(--accent-dim)', borderRadius: '8px',
      padding: '14px 16px', margin: '12px 0', background: 'var(--bg-card)',
    }}>
      <p style={noteStyle}>{message}</p>
      <button type="button" onClick={() => copy(text)} style={buttonStyle}>
        Copy my text
      </button>
    </div>
  );
}

/**
 * What was sent is saved, and the form stays open because its text or a
 * setting was changed since (#1014). *entryId*: the entry, opened beside the
 * form so that nothing in it is left.
 */
export function SavedMeanwhileNotice({ entryId, edit }) {
  return (
    <p role="status" style={{ ...noteStyle, margin: '10px 0' }}>
      {edit ? 'What you sent is saved. Send saves this change too.' : (
        <>
          What you sent is saved as{' '}
          <a href={`/node/${entryId}`} target="_blank" rel="noreferrer"
            style={{ color: 'var(--accent)' }}>an entry</a>
          . Send saves this text as a new one.
        </>
      )}
    </p>
  );
}

/** The place's draft could not be asked for; the form goes on asking. */
export function DraftNotCheckedNotice() {
  return (
    <p role="status" style={{ ...noteStyle, margin: '10px 0' }}>
      Loore couldn't check for an earlier draft here. It tries again by itself,
      and you can write meanwhile.
    </p>
  );
}

// What the box says of an older draft. An edit written on an older version of
// the entry (#761, #799) is told apart: the form shows the entry as it is now,
// or what the person typed since.
const olderDraftText = (draft, edit, formShowsNewerText) => {
  const from = draft.updated_at ? ` from ${formatDateTime(draft.updated_at)}` : '';
  if (!edit) return `An older draft${from}, not sent. Copy what you need into the form.`;
  if (!draft.older_than_entry) {
    return `Another unsaved edit${from}. Copy what you need into the form.`;
  }
  return `Your unsaved edit${from}. The entry changed after it, so the form shows ${
    formShowsNewerText ? 'what you typed since.' : 'the entry as it is now.'
  } Copy what you need into it.`;
};

const SETTINGS = {
  private: 'Private', circles: 'Circles', none: 'AI usage None', chat: 'AI usage Chat',
};
// What was chosen for the draft, where that is stricter than what the form
// shows: a copied text gets the form's settings. A recording's text has what
// the recording has.
const olderDraftSettings = ({ privacy_level, ai_usage, recorded }, formSettings) => {
  const stricter = Object.values(stricterThan(formSettings, recorded || {
    ...(privacy_level && { privacy_level }), ...(ai_usage && { ai_usage }),
  })).map((value) => SETTINGS[value]);
  return stricter.length ? ` It was set to ${stricter.join(' and ')}.` : '';
};

/**
 * A draft that is not the form's text: shown below the box, to copy from or
 * discard. It is never loaded into the box, so Send can't put it over what
 * is there.
 */
export function OlderDraftBox({ draft, edit, formShowsNewerText, formSettings, onDiscard }) {
  const copy = useCopy();
  return (
    <div style={{ marginTop: '12px' }} data-testid="older-draft">
      <p style={{ ...noteStyle, color: 'var(--text-muted)', fontSize: '0.8rem' }}>
        {olderDraftText(draft, edit, formShowsNewerText)}
        {olderDraftSettings(draft, formSettings)}
      </p>
      <textarea
        readOnly
        value={draft.content}
        aria-label={edit ? 'Your unsaved edit' : 'Older draft'}
        style={{
          width: '100%', minHeight: '120px', background: 'var(--bg-surface)',
          border: '1px dashed var(--border)', borderRadius: '8px',
          color: 'var(--text-secondary)', fontFamily: 'var(--sans)',
          fontSize: '0.85rem', fontWeight: 300, padding: '12px 14px',
          lineHeight: 1.6, resize: 'vertical', boxSizing: 'border-box',
        }}
      />
      <div style={{ marginTop: '8px', display: 'flex', gap: '8px' }}>
        <button type="button" onClick={() => copy(draft.content)} style={buttonStyle}>Copy</button>
        <button type="button" onClick={onDiscard} style={buttonStyle}>Discard</button>
      </div>
    </div>
  );
}
