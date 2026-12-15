import React from 'react';

/**
 * LooreReadLine - what Loore read of a glean's pick of an article
 * (NEWS_GLEAN_V1), above the text on its card and on its reference page.
 * The server sends it as `loore_read` (backend news_glean.loore_read_fields):
 *
 *   mode 'text'         the article's own text, as step 2 sent it:
 *                       "What Loore read · 4,812 characters"
 *   mode 'description'  only the outlet's description, and why, in plain
 *                       words: "What Loore read · the outlet's description
 *                       only: this site does not allow programs to read
 *                       its pages."
 *   mode 'summary'      a World risks item: "Summary by Sentinel", with
 *                       "via Sentinel" linking to its site.
 *
 * The link to the original is the card's or the page's own. Nothing for a
 * reference without `loore_read`.
 */
export const looreReadLabel = (info) => {
  if (!info) return null;
  if (info.mode === 'text') {
    return `What Loore read · ${Number(info.chars || 0).toLocaleString('en-US')} characters`;
  }
  if (info.mode === 'description') {
    return `What Loore read · the outlet's description only${info.reason ? `: ${info.reason}` : ''}.`;
  }
  if (info.mode === 'summary') return 'Summary by Sentinel';
  return null;
};

const LooreReadLine = ({ info, style }) => {
  const label = looreReadLabel(info);
  if (!label) return null;
  return (
    <p data-testid="loore-read" style={{ ...lineStyle, ...style }}>
      {label}
      {info.mode === 'summary' && info.site && (
        <>
          {' · '}
          <a
            href={info.site}
            target="_blank"
            rel="noopener noreferrer"
            style={linkStyle}
            onClick={(e) => e.stopPropagation()}
          >
            via Sentinel
          </a>
        </>
      )}
    </p>
  );
};

const lineStyle = {
  fontFamily: 'var(--sans)',
  fontSize: '0.78rem',
  fontWeight: 300,
  color: 'var(--text-muted)',
  margin: '6px 0 0',
  whiteSpace: 'normal',
};

const linkStyle = {
  color: 'inherit',
  textDecoration: 'underline',
  textDecorationColor: 'var(--border-hover)',
};

export default LooreReadLine;
