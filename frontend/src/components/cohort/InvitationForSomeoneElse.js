import React, { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { forgetCohortOnSignOut } from '../../utils/cohort';

// Someone signed in who is not the person a letter was written for
// (Peter, 2026-12-07): the letter's page sends them to the waiting page at
// once, and this says why, over that page. A click beside it, its Close
// button or Escape closes it and leaves the waiting page. Signing out stays
// offered, for the invited person signed in with another account.
export function someoneElseLine(handle) {
  return `${handle ? `This invitation is for @${handle}.` : 'This invitation is for one person.'} `
    + 'You are on the waiting list for now.';
}

export function someoneElseSignOutLine(handle) {
  return handle ? `If you are @${handle}, sign out and open this link again.` : null;
}

export default function InvitationForSomeoneElse() {
  const { state } = useLocation();
  const from = state && typeof state.invitationFor === 'string' ? state.invitationFor : null;
  const [open, setOpen] = useState(from !== null);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  if (!open) return null;
  const hint = someoneElseSignOutLine(from);
  const backendUrl = process.env.REACT_APP_BACKEND_URL || '';
  return (
    <div className="loore-someone-else" onClick={() => setOpen(false)}>
      <div role="dialog" aria-modal="true" aria-label="This invitation is for someone else"
        className="loore-someone-else-card" onClick={(e) => e.stopPropagation()}>
        <p className="loore-someone-else-line">{someoneElseLine(from)}</p>
        {hint && (
          <p className="loore-someone-else-hint">
            {hint}{' '}
            <a href={`${backendUrl}/auth/logout`} onClick={forgetCohortOnSignOut}>Sign out</a>
          </p>
        )}
        <button type="button" className="loore-someone-else-close" onClick={() => setOpen(false)}>
          Close
        </button>
      </div>
    </div>
  );
}
