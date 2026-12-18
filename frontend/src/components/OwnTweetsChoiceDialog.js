import React, { useEffect } from "react";

/**
 * Asked on References when the Community Archive handle is the person's
 * own X account (A.184; Peter, 2026-12-11: "we need to explain the
 * choice. Importing them as ones entries makes them go into the user
 * profile, etc. While as references it only allows them to be searched and
 * referenced"). Loore can't know which the person wants, so both are
 * shown, neither first by weight. Escape, the backdrop or Cancel saves
 * nothing. onChoose("references") saves as before; onChoose("entries")
 * leads to the Import page's card.
 */

export const OWN_TWEETS_CHOICE_TITLE = "These are your own tweets";
export const OWN_TWEETS_CHOICE_TEXT =
  "As references, Loore can search and quote them, and they stay out of "
  + "your profile. As entries, on the Import page, they also shape your "
  + "profile and intentions.";
export const SAVE_AS_REFERENCES = "Save as references";
export const SAVE_AS_REFERENCES_SUB = "Loore saves them on this page.";
export const IMPORT_AS_ENTRIES = "Import as entries";
export const IMPORT_AS_ENTRIES_SUB = "Opens the Import page, where you confirm the import.";

const overlayStyle = {
  position: "fixed",
  top: 0, left: 0, right: 0, bottom: 0,
  backgroundColor: "rgba(0,0,0,0.7)",
  backdropFilter: "blur(8px)",
  WebkitBackdropFilter: "blur(8px)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  zIndex: 1100,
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
  boxSizing: "border-box",
};

const titleStyle = {
  fontFamily: "var(--serif)",
  fontSize: "1.4rem",
  fontWeight: 400,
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
  margin: "0 0 0.9rem",
};

const buttonRowStyle = { display: "flex", flexDirection: "column", gap: "8px", marginTop: "0.6rem" };

const choiceStyle = {
  fontFamily: "var(--sans)",
  fontSize: "0.9rem",
  fontWeight: 400,
  padding: "10px 16px",
  borderRadius: "6px",
  textAlign: "left",
  background: "var(--bg-deep)",
  border: "1px solid var(--border)",
  color: "var(--text-primary)",
  cursor: "pointer",
};

const subStyle = {
  fontSize: "0.82rem",
  color: "var(--text-muted)",
  fontWeight: 300,
  marginTop: "2px",
};

export default function OwnTweetsChoiceDialog({ open, handle, onChoose, onClose }) {
  // The question opens inside the Save a reference dialog, whose own
  // Escape closes it: this one listens first (capture) and keeps its
  // Escape, so Escape closes the question and leaves that dialog open.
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

  if (!open) return null;
  return (
    <div onClick={onClose} style={overlayStyle}>
      <div
        onClick={(e) => e.stopPropagation()}
        style={cardStyle}
        role="dialog"
        aria-modal="true"
        aria-labelledby="own-tweets-choice-title"
      >
        <h2 id="own-tweets-choice-title" style={titleStyle}>{OWN_TWEETS_CHOICE_TITLE}</h2>
        {handle && <p style={{ ...bodyStyle, color: "var(--text-muted)" }}>@{handle}</p>}
        <p style={bodyStyle}>{OWN_TWEETS_CHOICE_TEXT}</p>
        <div style={buttonRowStyle}>
          <button onClick={() => onChoose("references")} style={choiceStyle}>
            <div style={{ fontWeight: 500 }}>{SAVE_AS_REFERENCES}</div>
            <div style={subStyle}>{SAVE_AS_REFERENCES_SUB}</div>
          </button>
          <button onClick={() => onChoose("entries")} style={choiceStyle}>
            <div style={{ fontWeight: 500 }}>{IMPORT_AS_ENTRIES}</div>
            <div style={subStyle}>{IMPORT_AS_ENTRIES_SUB}</div>
          </button>
          <button
            onClick={onClose}
            style={{ ...choiceStyle, color: "var(--text-secondary)" }}
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
