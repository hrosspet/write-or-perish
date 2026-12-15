import React, { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import PublicTextPage from '../components/PublicTextPage';
import TermsText from '../components/TermsText';

// /terms and /privacy: the terms and privacy text as a public page, for
// anyone, signed in or not, with no navigation bar and no acceptance
// dialog. The text is components/TermsText, the same the sign-in dialog
// shows. /privacy opens the same page at the privacy section (#privacy).
export default function TermsPage() {
  const { pathname } = useLocation();
  const privacy = pathname === '/privacy';

  useEffect(() => {
    const before = document.title;
    document.title = privacy ? 'Privacy — Loore' : 'Terms & Conditions — Loore';
    return () => { document.title = before; };
  }, [privacy]);

  useEffect(() => {
    const target = privacy ? document.getElementById('privacy') : null;
    if (target && target.scrollIntoView) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [privacy]);

  // /privacy has a heading of its own (the Beta walk of 2026-12-12: it was
  // headed "Terms & Conditions"); the text below is the same, opened at
  // its privacy section.
  return (
    <PublicTextPage heading={privacy ? 'Privacy' : 'Terms & Conditions'}>
      <TermsText agreeSentence={false} />
    </PublicTextPage>
  );
}
