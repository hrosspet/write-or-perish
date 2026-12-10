import React, { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { isConversationPage } from '../utils/cohort';
import { endsOnText, freePeriodOf } from '../utils/freePeriod';

// The free period ends soon (first letters, #849): from ENDING_NOTICE_DAYS
// before its end (the server's heuristic, 3 days: `ending_soon`), one quiet
// line under the navigation bar with the end date and a link to the
// subscription section. Dismissed, it stays away for that end date in this
// browser. Never over the Text or Voice pages, where the person is in a
// conversation (as the profile banner).

const DISMISS_KEY = 'loore:free-period-notice-dismissed';

export function endingNoticeText(fp) {
  const day = endsOnText(fp);
  return day ? `Your free period ends on ${day}.` : 'Your free period ends soon.';
}

export const NOTICE_LINK = 'Subscription';

function dismissedFor(endsAt) {
  try {
    return window.localStorage.getItem(DISMISS_KEY) === endsAt;
  } catch (e) {
    return false;
  }
}

export default function FreePeriodNotice() {
  const { user } = useUser();
  const { pathname } = useLocation();
  const fp = freePeriodOf(user);
  const endsAt = fp && fp.ends_at;
  const [dismissed, setDismissed] = useState(() => !!endsAt && dismissedFor(endsAt));

  if (!fp || fp.state !== 'running' || !fp.ending_soon) return null;
  if (dismissed || dismissedFor(endsAt)) return null;
  if (isConversationPage(pathname)) return null;

  const dismiss = () => {
    try {
      window.localStorage.setItem(DISMISS_KEY, endsAt);
    } catch (e) {
      // Private mode: it goes for this page only.
    }
    setDismissed(true);
  };

  return (
    <div role="status" style={{
      display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px 16px',
      padding: '8px clamp(12px, 4vw, 24px)', borderBottom: '1px solid var(--border)',
      background: 'var(--bg-surface)', fontFamily: 'var(--sans)', fontWeight: 300,
      fontSize: '0.88rem', color: 'var(--text-secondary)',
    }}>
      <span style={{ flex: '1 1 240px' }}>{endingNoticeText(fp)}</span>
      <Link to="/account#subscription" style={{ color: 'var(--accent)', textDecoration: 'none' }}>
        {NOTICE_LINK}
      </Link>
      <button type="button" onClick={dismiss} aria-label="Dismiss" style={{
        background: 'transparent', border: 'none', color: 'var(--text-muted)',
        fontSize: '1rem', cursor: 'pointer', minHeight: '32px', padding: '0 6px',
      }}>
        ×
      </button>
    </div>
  );
}
