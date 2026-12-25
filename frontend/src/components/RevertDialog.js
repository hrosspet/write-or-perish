import React, { useEffect } from "react";
import { formatDate } from "../utils/date";

const overlayStyle = {
  position: "fixed",
  top: 0, left: 0, right: 0, bottom: 0,
  backgroundColor: "rgba(0,0,0,0.7)",
  backdropFilter: "blur(8px)",
  WebkitBackdropFilter: "blur(8px)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  // Above the version history (1101), where it is asked.
  zIndex: 1200,
};

const cardStyle = {
  background: "var(--bg-card)",
  border: "1px solid var(--border)",
  borderRadius: "12px",
  padding: "2rem",
  width: "440px",
  maxWidth: "90vw",
  maxHeight: "90vh",
  overflowY: "auto",
};

const titleStyle = {
  fontFamily: "var(--serif)",
  fontSize: "1.4rem",
  fontWeight: 400,
  // The serif's old figures make "v1" read as "vi".
  fontVariantNumeric: "lining-nums",
  color: "var(--text-primary)",
  margin: 0,
  marginBottom: "1rem",
};

const bodyStyle = {
  fontFamily: "var(--sans)",
  fontSize: "0.92rem",
  fontWeight: 300,
  color: "var(--text-secondary)",
  lineHeight: 1.6,
  marginBottom: "1.5rem",
};

const buttonRowStyle = {
  display: "flex",
  flexDirection: "column",
  gap: "8px",
};

const buttonBaseStyle = {
  fontFamily: "var(--sans)",
  fontSize: "0.9rem",
  fontWeight: 400,
  padding: "10px 16px",
  borderRadius: "6px",
  cursor: "pointer",
  textAlign: "left",
  background: "var(--bg-deep)",
  border: "1px solid var(--border)",
  transition: "border-color 0.15s ease, background 0.15s ease",
};

/**
 * Asked before "Revert to this version" replaces a text (#893).
 *
 *   documentName: what is replaced, in the person's words ("todo list"),
 *   historyTitle: what the history is called on the page,
 *   version: the chosen one, as the history lists it. Its number and date
 *     are in the question: the list behind it is covered. Loore's default
 *     text has no date (#128).
 */
function RevertDialog({
  open, documentName, historyTitle, version, onClose, onConfirm,
}) {
  // The page behind may have an open edit that its own Escape would discard:
  // the question listens first (capture) and keeps its Escape.
  useEffect(() => {
    if (!open) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown, true);
    return () => window.removeEventListener("keydown", handleKeyDown, true);
  }, [open, onClose]);

  if (!open || !version) return null;

  const which = version.created_at
    ? `v${version.version_number} from ${formatDate(version.created_at)}`
    : "Loore's default text";

  return (
    <div onClick={onClose} style={overlayStyle}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="revert-dialog-title"
        onClick={(e) => e.stopPropagation()}
        style={cardStyle}
      >
        <h2 id="revert-dialog-title" style={titleStyle}>
          Revert to {which}?
        </h2>
        <div style={bodyStyle}>
          It replaces your current {documentName}. The current text stays in
          the {historyTitle}.
        </div>
        <div style={buttonRowStyle}>
          <button
            onClick={onConfirm}
            style={{ ...buttonBaseStyle, color: "var(--accent)" }}
          >
            Revert
          </button>
          <button
            autoFocus
            onClick={onClose}
            style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

export default RevertDialog;
