import React, { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import { useToast } from '../contexts/ToastContext';
import useSubmitShortcut from '../hooks/useSubmitShortcut';

// What the person reads after a save (the iPhone app says the same).
export const SAVED_MESSAGE = 'Saved';
const TWEET_SOURCES = ['twitter_bookmark', 'twitter_like', 'community_archive'];
const what = (tweet) => (tweet ? 'tweet' : 'page');
export const savedWithoutTextMessage = (tweet = false) =>
  `Saved the link. Loore could not read this ${what(tweet)}; open it to paste the text.`;
export const SAVED_WITHOUT_TEXT_MESSAGE = savedWithoutTextMessage(false);
export const ALREADY_SAVED_MESSAGE = 'Already in your references';
// Saved before, without text, and the text is in now.
export const TEXT_FILLED_MESSAGE = 'Saved. The text is in now.';
export const stillWithoutTextMessage = (tweet = false) =>
  `Already in your references. Loore still could not read this ${what(tweet)}; open it to paste the text.`;

/** The toast for a save's answer, and how long it shows. */
export function saveToast(data) {
  const tweet = TWEET_SOURCES.includes(data.source);
  if (data.created) {
    return data.text_missing
      ? [savedWithoutTextMessage(tweet), 6000] : [SAVED_MESSAGE, 3000];
  }
  if (data.text_missing) return [stillWithoutTextMessage(tweet), 6000];
  if (data.updated) return [TEXT_FILLED_MESSAGE, 3000];
  return [ALREADY_SAVED_MESSAGE, 3000];
}
export const UNREACHABLE_MESSAGE = 'Loore could not be reached. Try again.';
export const X_BOOKMARKS_NOTE =
  'For tweets, bookmarking on X also works: bookmarks come in every night.';

const inputStyle = {
  flex: '1 1 auto',
  minWidth: 0,
  boxSizing: 'border-box',
  background: 'var(--bg-input)',
  border: '1px solid var(--border)',
  borderRadius: '6px',
  color: 'var(--text-primary)',
  fontFamily: 'var(--sans)',
  // 16px: iPhone Safari zooms into a field set any smaller.
  fontSize: '1rem',
  fontWeight: 300,
  padding: '9px 12px',
  // No inline outline: the dialog shows the focus (index.css,
  // .save-reference input:focus-visible).
};

const buttonStyle = {
  flex: '0 0 auto',
  padding: '9px 18px',
  background: 'var(--accent)',
  border: 'none',
  borderRadius: '6px',
  color: 'var(--bg-deep)',
  fontFamily: 'var(--sans)',
  fontSize: '0.9rem',
  fontWeight: 400,
  cursor: 'pointer',
};

const lineStyle = {
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.8rem',
  lineHeight: 1.6,
  margin: '8px 0 0 0',
};

// The parameters a link shared into Loore arrives in (the web app's share
// target in public/manifest.json: `save` holds the link; Android apps often
// send it inside `text` instead).
export const SHARE_PARAMS = ['save', 'text', 'title'];
const LINK_IN_TEXT = /https?:\/\/[^\s<>"']+/i;

/** The link shared into the page's address (`?save=…`), or ''. */
export function linkFromShare(search) {
  const params = new URLSearchParams(search || '');
  for (const name of SHARE_PARAMS) {
    const value = (params.get(name) || '').trim();
    if (/^https?:\/\/\S+$/i.test(value)) return value;
    const found = value.match(LINK_IN_TEXT);
    if (found) return found[0].replace(/[.,;:!?)\]}'"]+$/, '');
    if (name === 'save' && value) return value;
  }
  return '';
}

function sentence(text) {
  const t = (text || '').trim();
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

/** The toast for a refusal that arrives after the field was closed. */
export const linkNotSavedMessage = (reason) => `Could not save the link. ${reason}`;

/**
 * "Paste a link" in the References page's Save a reference dialog
 * (SaveReferenceModal; at the top of the page until 2026-12-11): the
 * server opens the page, takes its title, author, date and readable text,
 * and keeps it as a reference (POST /external/save-link, the clipper's
 * kind of reference). Enter (or Cmd/Ctrl+Enter) saves. A refusal (not a
 * link, a private address, the day's or hour's limit) stays under the
 * field until the link changes; the other outcomes are toasts.
 * `initialUrl` only fills the field (a link shared into the app): nothing
 * is saved until the person presses Save. `autoFocus` puts the cursor in
 * the field when it appears.
 */
function SaveLinkField({ initialUrl = '', onSaved, onAlreadySaved, autoFocus = false }) {
  const [url, setUrl] = useState(initialUrl);
  const [saving, setSaving] = useState(false);
  const [refusal, setRefusal] = useState('');
  const [xConnected, setXConnected] = useState(false);
  const inputRef = useRef(null);
  const { addToast } = useToast();
  // False once the field is gone (its dialog closed while a save ran).
  const shown = useRef(true);
  useEffect(() => {
    shown.current = true;
    return () => { shown.current = false; };
  }, []);

  useEffect(() => {
    if (initialUrl) setUrl(initialUrl);
  }, [initialUrl]);

  useEffect(() => {
    if (autoFocus && inputRef.current) inputRef.current.focus();
  }, [autoFocus]);

  useEffect(() => {
    let live = true;
    api.get('/external/twitter/status')
      .then((res) => {
        const s = res.data || {};
        if (live) setXConnected(!!(s.connected && !s.revoked));
      })
      .catch(() => {});
    return () => { live = false; };
  }, []);

  const canSave = !saving && !!url.trim();

  const save = useCallback(() => {
    if (!canSave) return;
    setSaving(true);
    setRefusal('');
    api.post('/external/save-link', { url: url.trim() })
      .then((res) => {
        const data = res.data || {};
        setUrl('');
        addToast(...saveToast(data));
        if (data.created) {
          if (onSaved) onSaved(data.item, data);
        } else if (onAlreadySaved) {
          onAlreadySaved(data.item, data);
        }
      })
      .catch((err) => {
        const data = err.response && err.response.data;
        const reason = sentence((data && data.error) || UNREACHABLE_MESSAGE);
        // Under the field, or, when the field was closed meanwhile, as a
        // toast: a refusal must not pass for a save that worked.
        if (shown.current) setRefusal(reason);
        else addToast(linkNotSavedMessage(reason), 6000);
      })
      .finally(() => setSaving(false));
  }, [canSave, url, addToast, onSaved, onAlreadySaved]);

  useSubmitShortcut(inputRef, save, canSave);

  return (
    <form
      // The server says what is not a link; the browser's own check would
      // refuse "example.com/a", which the server takes.
      noValidate
      onSubmit={(e) => { e.preventDefault(); save(); }}
      data-testid="save-link"
    >
      <div style={{ display: 'flex', gap: '8px', alignItems: 'stretch' }}>
        <input
          ref={inputRef}
          type="url"
          inputMode="url"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          aria-label="Paste a link"
          placeholder="Paste a link"
          value={url}
          disabled={saving}
          onChange={(e) => { setUrl(e.target.value); setRefusal(''); }}
          style={{ ...inputStyle, opacity: saving ? 0.6 : 1 }}
        />
        <button
          type="submit"
          disabled={!canSave}
          style={{ ...buttonStyle, opacity: canSave || saving ? 1 : 0.5,
            cursor: canSave ? 'pointer' : 'default' }}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
      {refusal && (
        <p role="alert" style={{ ...lineStyle, color: 'var(--accent)' }}>{refusal}</p>
      )}
      {xConnected && (
        <p style={{ ...lineStyle, color: 'var(--text-muted)' }}>{X_BOOKMARKS_NOTE}</p>
      )}
    </form>
  );
}

export default SaveLinkField;
