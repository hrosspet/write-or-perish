import React from 'react';
import { Link } from 'react-router-dom';
import NodeFormModal from './NodeFormModal';
import SaveLinkField from './SaveLinkField';
import PdfReferenceUpload from './PdfReferenceUpload';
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

const pdfPartStyle = {
  marginTop: '1.75rem',
  paddingTop: '1.25rem',
  borderTop: '1px solid var(--border)',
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
 * for saving one reference. The link field comes first, with the filled
 * Save; under a rule, the quieter second way, a PDF someone else wrote
 * (until 2026-12-11 the field stood at the top of the page and the PDF
 * was a card under "Add from other sources").
 *
 * `initialUrl` fills the field (a link shared into the page); `focus` is
 * 'link' (the cursor in the field) or 'pdf' (a link to /references#pdf:
 * the focus on "Choose a PDF"). The page closes the dialog when a save
 * answers; a refusal stays in it, under the part it belongs to.
 */
function SaveReferenceModal({
  initialUrl = '',
  focus = 'link',
  onClose,
  onLinkSaved,
  onLinkAlreadySaved,
  onPdfSaved,
  onPdfAlreadySaved,
}) {
  const { user } = useUser() || {};
  return (
    <NodeFormModal title="Save a reference" onClose={onClose} width="520px">
      <div className="save-reference" data-testid="save-reference">
        <SaveLinkField
          initialUrl={initialUrl}
          autoFocus={focus !== 'pdf'}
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
      </div>
    </NodeFormModal>
  );
}

export default SaveReferenceModal;
