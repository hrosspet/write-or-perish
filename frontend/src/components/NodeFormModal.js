import React, { useEffect, useId, useRef, useState } from "react";
import NodeForm from "./NodeForm";
import { PLAYER_OFFSET } from "./PlayerRoom";

// The edit / reply modal shell: overlay, card, close button, Escape. Hosts
// a NodeForm by default, or whatever editor is passed as children (the
// reference page's title + text form, the References page's Save a
// reference), so every edit dialog looks alike. `width` for a narrower
// card than a NodeForm needs. The keyboard focus moves into the dialog
// (to a field that takes it, else the card), Tab stays inside it, and
// when it closes the focus goes back to what opened it (the page's plus,
// a button), if that is still on the page. With `scrollBody`, the title
// and the close button stay in place and only what is under the title
// scrolls (Save a reference, whose "Add from other sources" can be taller
// than a small window); otherwise the whole card scrolls, as before. On a
// phone the card stands above the floating audio player, which would lie
// over its last buttons (PlayerRoom).
const titleStyle = {
  fontFamily: "var(--serif)",
  fontSize: "1.4rem",
  fontWeight: 300,
  color: "var(--text-primary)",
  marginBottom: "20px",
};

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), '
  + 'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function NodeFormModal({ title, onClose, nodeFormProps, children, width = "1170px", scrollBody = false }) {
  const titleId = useId();
  const cardRef = useRef(null);

  // After the content's own effects (a field that focuses itself).
  useEffect(() => {
    const card = cardRef.current;
    if (card && !card.contains(document.activeElement)) card.focus({ preventScroll: true });
  }, []);

  const keepTabInside = (e) => {
    if (e.key !== "Tab" || !cardRef.current) return;
    const inside = [...cardRef.current.querySelectorAll(FOCUSABLE)]
      .filter((el) => el.getClientRects().length > 0);
    if (inside.length === 0) return;
    const first = inside[0];
    const last = inside[inside.length - 1];
    const at = document.activeElement;
    if (e.shiftKey && (at === first || at === cardRef.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && at === last) {
      e.preventDefault();
      first.focus();
    }
  };

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  // Read while rendering, before a field inside takes the focus.
  const [opener] = useState(() => document.activeElement);
  useEffect(() => {
    return () => {
      if (opener && opener !== document.body && opener.isConnected
          && typeof opener.focus === "function") {
        opener.focus({ preventScroll: true });
      }
    };
  }, [opener]);

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        top: 0, left: 0, right: 0, bottom: 0,
        backgroundColor: "rgba(0,0,0,0.7)",
        backdropFilter: "blur(8px)",
        WebkitBackdropFilter: "blur(8px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        paddingBottom: PLAYER_OFFSET,
        zIndex: 1000,
      }}
    >
      <div
        ref={cardRef}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={keepTabInside}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="loore-modal-card"
        style={{
          position: "relative",
          background: "var(--bg-card)",
          border: "1px solid var(--border)",
          padding: "2rem",
          borderRadius: "12px",
          width,
          maxWidth: "90vw",
          maxHeight: `calc(90vh - ${PLAYER_OFFSET})`,
          ...(scrollBody ? {
            display: "flex",
            flexDirection: "column",
            padding: 0,
            overflow: "hidden",
          } : { overflowY: "auto" }),
        }}
      >
        <button
          type="button"
          aria-label="Close"
          className="loore-modal-close"
          style={{
            position: "absolute",
            top: "12px",
            right: "16px",
            fontSize: "24px",
            color: "var(--text-muted)",
            cursor: "pointer",
            background: "none",
            border: "none",
            padding: "4px",
            lineHeight: 1,
          }}
          onClick={onClose}
        >
          &times;
        </button>
        {scrollBody ? (
          <>
            {/* The card's padding, split: around the title above, around
                the scrolling part below. The 4px at the top of the body
                keep a focused field's outline from being cut off. */}
            <div style={{ padding: "2rem 2rem 0", flex: "0 0 auto" }}>
              <h2 id={titleId} style={{ ...titleStyle, marginBottom: "16px" }}>
                {title}
              </h2>
            </div>
            <div
              className="loore-modal-body"
              style={{ overflowY: "auto", minHeight: 0, flex: "1 1 auto", padding: "4px 2rem 2rem" }}
            >
              {children}
            </div>
          </>
        ) : (
          <>
            <h2 id={titleId} style={titleStyle}>
              {title}
            </h2>
            {children || <NodeForm {...nodeFormProps} />}
          </>
        )}
      </div>
    </div>
  );
}

export default NodeFormModal;
