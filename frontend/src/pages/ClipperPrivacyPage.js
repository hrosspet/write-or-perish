import React, { useEffect } from 'react';
import PublicTextPage from '../components/PublicTextPage';
import { termsSectionTitleStyle, termsTextStyle } from '../components/TermsText';
import clipperPrivacy, { CONTACT_EMAIL } from '../legal/clipperPrivacy';

// The contact address and addresses on loore.org, inside a block of text.
// A full stop or comma after an address is the sentence's, not the link's.
const LINKABLE = new RegExp(
  `(${CONTACT_EMAIL.replace(/[.]/g, '\\.')}|https://loore\\.org/[^\\s,;)]*[^\\s,;.)])`);

const linkStyle = { color: 'var(--accent)' };

function Linked({ text }) {
  return text.split(LINKABLE).map((part, i) => {
    if (part === CONTACT_EMAIL) {
      return <a key={i} href={`mailto:${CONTACT_EMAIL}`} style={linkStyle}>{part}</a>;
    }
    if (part.startsWith('https://loore.org/')) {
      return <a key={i} href={part} style={linkStyle}>{part}</a>;
    }
    return part;
  });
}

function Block({ block }) {
  if (Array.isArray(block)) {
    return (
      <ul style={{ paddingLeft: '1.2rem' }}>
        {block.map((item) => (
          <li key={item} style={termsTextStyle}><Linked text={item} /></li>
        ))}
      </ul>
    );
  }
  return <p style={termsTextStyle}><Linked text={block} /></p>;
}

// /clipper-privacy: public, for anyone, signed in or not, in the frame and
// type of the public terms page. The words are legal/clipperPrivacy.
export default function ClipperPrivacyPage() {
  useEffect(() => {
    const before = document.title;
    document.title = clipperPrivacy.documentTitle;
    window.scrollTo(0, 0);
    return () => { document.title = before; };
  }, []);

  return (
    <PublicTextPage heading={clipperPrivacy.heading}>
      {clipperPrivacy.intro.map((block, i) => <Block key={`intro-${i}`} block={block} />)}
      {clipperPrivacy.sections.map((section, s) => (
        <section key={section.heading || `section-${s}`}>
          {section.heading && (
            <h2 style={{ ...termsSectionTitleStyle, fontSize: '1rem' }}>
              <strong>{section.heading}</strong>
            </h2>
          )}
          {section.body.map((block, b) => <Block key={b} block={block} />)}
        </section>
      ))}
    </PublicTextPage>
  );
}
