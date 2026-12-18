import React, { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import NodeFormModal from './NodeFormModal';
import SaveLinkField from './SaveLinkField';
import PdfReferenceUpload from './PdfReferenceUpload';
import ExternalImport from './ExternalImport';
import { useUser } from '../contexts/UserContext';

// With the account's External references switch off (Account; the first-
// visit stories, 2026-12-14): a link or a PDF saved here is kept, and
// nothing says that Loore leaves it out of its searches until the switch
// is on. Only where the switch exists (external_content_available).
export const REFERENCES_OFF_BEFORE = 'External references are off. What you '
  + 'save here is kept, and Loore searches and quotes it only after you turn '
  + 'them on in ';
export const REFERENCES_OFF_LINK = 'Account';
export const REFERENCES_OFF_AFTER = '.';

// The name of the disclosure that holds the PDF part and the cards.
export const SOURCES_LABEL = 'Add from other sources';

export function referencesOff(user) {
  return !!(user && user.external_content_available && !user.external_content_enabled);
}

const offLineStyle = {
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.85rem',
  lineHeight: 1.6,
  // Secondary, as the PDF part's line: muted falls under 4.5:1 here.
  color: 'var(--text-secondary)',
  margin: '10px 0 0 0',
};

// The rule and the room above "Add from other sources" (the PDF part's
// until 2026-12-16, when the PDF moved inside it).
const sourcesPartStyle = {
  marginTop: '1.75rem',
  paddingTop: '1.25rem',
  borderTop: '1px solid var(--border)',
};

// The look of the References page's toggle, where the section stood
// until 2026-12-16.
const sourcesToggleStyle = {
  display: 'flex',
  alignItems: 'center',
  gap: '8px',
  background: 'none',
  border: 'none',
  padding: '4px 0',
  cursor: 'pointer',
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.95rem',
  color: 'var(--text-secondary)',
};

const pdfPartStyle = {
  marginTop: '14px',
  marginBottom: '20px',
};

const pdfLineStyle = {
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.85rem',
  lineHeight: 1.6,
  // Secondary, not muted: on the card the muted colour falls under 4.5:1
  // in both themes. The part stays quiet by its place, size and the
  // outlined button.
  color: 'var(--text-secondary)',
  margin: '0 0 12px 0',
};

/**
 * What the References page's plus opens (Peter, 2026-12-11): one dialog
 * for saving references. The link field comes first, with the filled
 * Save; under a rule, "Add from other sources" (Peter, 2026-12-16: "Pls
 * move this menu into the dialog that opens after clicking the plus icon.
 * The dialog should open with the menu collapsed. The choose a pdf should
 * be part of the collapsed menu"). Unfolded, it holds the PDF part (a PDF
 * someone else wrote) and the cards (ExternalImport: Community Archive, X
 * Bookmarks, Chrome clipper), which stood on the page until then.
 *
 * `initialUrl` fills the field (a link shared into the page). `focus` is
 * 'link' (the cursor in the field), 'pdf' ("Choose a PDF", a link to
 * /references#pdf) or 'sources' (the disclosure's button). `sourcesOpen`
 * is how "Add from other sources" starts: folded from the plus, unfolded
 * when a link asks for the PDF part or a card (`scrollTo` names the card).
 * `sources` is the page's useReferenceSources(), so a fetch or sync goes
 * on when the dialog closes. The page closes the dialog when a save
 * answers; a refusal stays in it, under the part it belongs to.
 */
function SaveReferenceModal({
  initialUrl = '',
  focus = 'link',
  sourcesOpen = false,
  scrollTo = null,
  sources,
  onClose,
  onLinkSaved,
  onLinkAlreadySaved,
  onPdfSaved,
  onPdfAlreadySaved,
}) {
  const { user } = useUser() || {};
  const [open, setOpen] = useState(!!sourcesOpen);
  // The PDF part stays mounted once shown, hidden while folded: a PDF
  // being read or saved is not lost by folding the part.
  const [pdfShown, setPdfShown] = useState(!!sourcesOpen);
  // The card a link named is scrolled to once; after the person folds the
  // part, unfolding it again starts at its top.
  const [cardWanted, setCardWanted] = useState(scrollTo);
  const toggleRef = useRef(null);
  const partId = useId();

  useEffect(() => {
    // Without scrolling: a card the link named may be scrolled to.
    if (focus === 'sources' && toggleRef.current) toggleRef.current.focus({ preventScroll: true });
  }, [focus]);

  const toggle = () => {
    setOpen((was) => !was);
    setPdfShown(true);
    setCardWanted(null);
  };

  return (
    <NodeFormModal title="Save a reference" onClose={onClose} width="520px" scrollBody>
      <div className="save-reference" data-testid="save-reference">
        <SaveLinkField
          initialUrl={initialUrl}
          autoFocus={focus === 'link'}
          onSaved={onLinkSaved}
          onAlreadySaved={onLinkAlreadySaved}
        />
        {/* Once, under the link field: it holds for the PDF part below
            too, which is in the same dialog. */}
        {referencesOff(user) && (
          <p style={offLineStyle} data-testid="references-off-line">
            {REFERENCES_OFF_BEFORE}
            <Link to="/account#references" style={{ color: 'var(--accent)' }}>
              {REFERENCES_OFF_LINK}
            </Link>
            {REFERENCES_OFF_AFTER}
          </p>
        )}
        <div style={sourcesPartStyle}>
          <button
            ref={toggleRef}
            type="button"
            aria-expanded={open}
            aria-controls={partId}
            onClick={toggle}
            style={sourcesToggleStyle}
          >
            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"
              style={{ transform: open ? 'rotate(90deg)' : 'none', transition: 'transform 0.15s ease' }}>
              <path d="M4 2 L8 6 L4 10" fill="none" stroke="currentColor" strokeWidth="1.4"
                strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {SOURCES_LABEL}
          </button>
          <div id={partId} hidden={!open} data-testid="save-reference-sources">
            {pdfShown && (
              <div id="save-reference-pdf" data-testid="save-reference-pdf" style={pdfPartStyle}>
                <p style={pdfLineStyle}>
                  Or save a PDF someone else wrote, such as a paper or a book. A
                  PDF you wrote belongs on the{' '}
                  <Link to="/import" style={{ color: 'var(--accent)' }}>Import page</Link>.
                </p>
                <PdfReferenceUpload
                  autoFocus={focus === 'pdf'}
                  onSaved={onPdfSaved}
                  onAlreadySaved={onPdfAlreadySaved}
                />
              </div>
            )}
            {/* The cards' state is the page's: they can come and go. */}
            {open && sources && <ExternalImport sources={sources} scrollTo={cardWanted} />}
          </div>
        </div>
      </div>
    </NodeFormModal>
  );
}

export default SaveReferenceModal;
