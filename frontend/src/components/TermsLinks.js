import React from 'react';

// "Loore's Terms and Privacy", with Terms and Privacy linking to the public
// pages (/terms, /privacy) in a new tab, so the page the person is on keeps
// its place (the letter, a reading place kept through the sign-in). Used on
// a letter's page, where no acceptance dialog stands before the letter
// (the first-visit stories, 2026-12-14): under Sign in with X, and, with
// `lead`, under the reflection's cards while the terms are due.

export const TERMS_LINKS_TEXT = "Loore's Terms and Privacy";
export const AGREE_ON_START_LEAD = 'By starting your reflection you agree to ';

const linkStyle = {
  color: 'inherit',
  textDecoration: 'underline',
  textUnderlineOffset: '2px',
};

function NewTabLink({ href, children }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" style={linkStyle}
      aria-label={`${children} (opens in a new tab)`}>
      {children}
    </a>
  );
}

/**
 * One small line: `lead`, then "Loore's Terms and Privacy", then `end`.
 * `className` and `style` are the caller's (a muted note).
 */
export default function TermsLinks({
  lead = '', end = '', className, style, testId = 'terms-links',
}) {
  return (
    <p className={className} style={style} data-testid={testId}>
      {lead}Loore&apos;s <NewTabLink href="/terms">Terms</NewTabLink>
      {' and '}
      <NewTabLink href="/privacy">Privacy</NewTabLink>{end}
    </p>
  );
}
