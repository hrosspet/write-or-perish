import React, { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { isConversationPage } from '../utils/cohort';
import {
  KEPT_OPEN_TEXT, endingNotOpenText, endsOnText, freePeriodOf,
} from '../utils/freePeriod';
import { paymentsOpen } from '../utils/subscription';

// The free period ends soon (first letters, #849): from ENDING_NOTICE_DAYS
// before its end (the server's heuristic, 3 days: `ending_soon`), one quiet
// line under the navigation bar with the end date and a link to the
// subscription section. Dismissed, it stays away for that end date in this
// browser. Never over the Text or Voice pages, where the person is in a
// conversation (as the profile banner).
//
// Before the payment provider is live (`payments_open` false): the line
// says that subscriptions are not open yet and that Loore stays open, in
// the last three days and after the end (`kept_open`), with no link (there
// is nothing to choose in the subscription section then).

const DISMISS_KEY = 'loore:free-period-notice-dismissed';

export function endingNoticeText(fp) {
  const day = endsOnText(fp);
  return day ? `Your free period ends on ${day}.` : 'Your free period ends soon.';
}

export const NOTICE_LINK = 'Subscription';

// The line for *fp* and the user's payments, or null when none shows.
export function noticeText(fp, open) {
  if (!fp) return null;
  if (fp.state === 'running' && fp.ending_soon) {
    return open ? endingNoticeText(fp) : endingNotOpenText(fp);
  }
  if (fp.state === 'ended' && fp.kept_open && !open) return KEPT_OPEN_TEXT;
  return null;
}

// What a dismissal stores: the end date, and for the line after the end
// its own token, so dismissing the last days' line does not hide it.
function dismissToken(fp) {
  if (!fp || !fp.ends_at) return null;
  return fp.state === 'ended' ? `${fp.ends_at}:ended` : fp.ends_at;
}

function dismissedFor(token) {
  try {
    return window.localStorage.getItem(DISMISS_KEY) === token;
  } catch (e) {
    return false;
  }
}

export default function FreePeriodNotice() {
  const { user } = useUser();
  const { pathname } = useLocation();
  const fp = freePeriodOf(user);
  const token = dismissToken(fp);
  const [dismissed, setDismissed] = useState(() => !!token && dismissedFor(token));
  const open = paymentsOpen(user);
  const text = noticeText(fp, open);

  if (!text) return null;
  if (dismissed || dismissedFor(token)) return null;
  if (isConversationPage(pathname)) return null;

  const dismiss = () => {
    try {
      window.localStorage.setItem(DISMISS_KEY, token);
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
      <span style={{ flex: '1 1 240px' }}>{text}</span>
      {open && (
        <Link to="/account#subscription" style={{ color: 'var(--accent)', textDecoration: 'none' }}>
          {NOTICE_LINK}
        </Link>
      )}
      <button type="button" onClick={dismiss} aria-label="Dismiss" style={{
        background: 'transparent', border: 'none', color: 'var(--text-muted)',
        fontSize: '1rem', cursor: 'pointer', minHeight: '32px', padding: '0 6px',
      }}>
        ×
      </button>
    </div>
  );
}
