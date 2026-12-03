import React, { useEffect, useState } from 'react';
import api from '../api';
import LooreTooltip from './LooreTooltip';
import { useToast } from '../contexts/ToastContext';

export const SAVE_LABEL = 'Save to references';
export const SAVED_LABEL = 'Saved to references — click to remove';

// A bookmark in the stroke of the card's other glyphs (Feather's, 1.6):
// an outline while the pick is not saved, filled once it is.
const BookmarkGlyph = ({ filled, size }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill={filled ? 'currentColor' : 'none'}
    stroke="currentColor"
    strokeWidth="1.6"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
  </svg>
);

/**
 * PickSaveBookmark - the bookmark on a glean's pick card, for the pick's
 * owner only (the caller decides). One click saves the pick to the
 * references in place (POST /external/items/<id>/save): a tweet as a
 * bookmark, an article as a saved page, its marks and the pick's record
 * kept. The filled bookmark takes it back out (DELETE), to the pick it
 * was. The icon shows the state the server confirmed; a click while one
 * is saving is ignored. `onChange(saved)` tells the card.
 */
const PickSaveBookmark = ({ itemId, saved = false, size = 16, onChange }) => {
  const { addToast } = useToast();
  const [isSaved, setIsSaved] = useState(!!saved);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setIsSaved(!!saved); }, [saved]);

  const toggle = (e) => {
    e.stopPropagation();
    if (busy) return;
    setBusy(true);
    const req = isSaved
      ? api.delete(`/external/items/${itemId}/save`)
      : api.post(`/external/items/${itemId}/save`);
    Promise.resolve(req)
      .then((res) => {
        const now = !!(res && res.data && res.data.saved);
        setIsSaved(now);
        if (onChange) onChange(now);
      })
      .catch((err) => {
        addToast((err && err.response && err.response.data && err.response.data.error)
          || 'Could not update your references.', 4000);
      })
      .finally(() => setBusy(false));
  };

  const label = isSaved ? SAVED_LABEL : SAVE_LABEL;
  return (
    <LooreTooltip text={label} describe={false}>
      <button
        type="button"
        className="ref-feedback-glyph pick-save"
        data-selected={isSaved ? 'true' : 'false'}
        aria-label={label}
        aria-pressed={isSaved}
        onClick={toggle}
        disabled={busy}
        style={{ '--ref-feedback-icon': `${size}px` }}
      >
        <BookmarkGlyph filled={isSaved} size={size} />
      </button>
    </LooreTooltip>
  );
};

export default PickSaveBookmark;
