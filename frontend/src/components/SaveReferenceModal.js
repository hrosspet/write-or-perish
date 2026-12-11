import React from 'react';
import { Link } from 'react-router-dom';
import NodeFormModal from './NodeFormModal';
import SaveLinkField from './SaveLinkField';
import PdfReferenceUpload from './PdfReferenceUpload';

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
  return (
    <NodeFormModal title="Save a reference" onClose={onClose} width="520px">
      <div className="save-reference" data-testid="save-reference">
        <SaveLinkField
          initialUrl={initialUrl}
          autoFocus={focus !== 'pdf'}
          onSaved={onLinkSaved}
          onAlreadySaved={onLinkAlreadySaved}
        />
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
