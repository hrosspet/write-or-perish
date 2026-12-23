import React, { useEffect } from "react";

const overlayStyle = {
  position: "fixed",
  top: 0, left: 0, right: 0, bottom: 0,
  backgroundColor: "rgba(0,0,0,0.7)",
  backdropFilter: "blur(8px)",
  WebkitBackdropFilter: "blur(8px)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  zIndex: 1000,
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
 * Confirmation dialog for soft-deleting nodes.
 *
 * Modes:
 *   - "single", hasChildren=false: single Delete button.
 *   - "single", hasChildren=true: choice between "this only" and
 *     "this + my replies".
 *   - "thread": always-with-descendants, single Delete button. Used
 *     by the Log card kebab.
 *   - "reference": a saved reference (#232) — not a node, nothing
 *     nests under it. Single Delete button.
 *   - "artifact": a custom artifact (#603) with all its versions;
 *     `itemTitle` names it. Single Delete button. Like node deletion,
 *     the copy does not mention the grace period.
 *   - "prompt": follow-up shown when the confirmed delete would leave a
 *     text/voice session with only its system prompt alive. Asks
 *     whether to delete the prompt as well. `listedIn` names where the
 *     session would then be listed by the prompt's text: the Log for a
 *     private session, the public page for a public one (the Log
 *     doesn't list alive public roots). `promptName`: what the page
 *     calls the prompt, "system prompt", or without craft mode, where
 *     it is one line in the thread, "Loore's instructions" or "your
 *     instructions".
 *
 * onConfirm receives { withDescendants: boolean }, or for "prompt"
 * { includePrompt: boolean }.
 */
function DeleteConfirmDialog({
  open,
  mode = "single",
  hasChildren = false,
  listedIn = "your Log",
  itemTitle = "",
  promptName = "system prompt",
  onClose,
  onConfirm,
}) {
  useEffect(() => {
    if (!open) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  let title;
  let body;
  let buttons;

  if (mode === "prompt") {
    const own = promptName !== "system prompt";
    const the = own ? promptName : `the ${promptName}`;
    title = `Delete ${the} too?`;
    // The confirmed delete may be one entry, an AI reply, or a node with
    // all your replies under it; the copy names none of them.
    body = (
      <>
        After this, nothing is left in the session but {own ? promptName : `its ${promptName}`},
        and {listedIn} would list the session by {own ? "their" : "the prompt's"} text.
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ includePrompt: true })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          <div style={{ fontWeight: 500 }}>Also delete {the}</div>
          <div style={{
            fontSize: "0.82rem", color: "var(--text-muted)",
            fontWeight: 300, marginTop: "2px",
          }}>
            The whole session leaves {listedIn}.
          </div>
        </button>
        <button
          onClick={() => onConfirm({ includePrompt: false })}
          style={{ ...buttonBaseStyle, color: "var(--text-primary)" }}
        >
          <div style={{ fontWeight: 500 }}>Keep {the}</div>
          <div style={{
            fontSize: "0.82rem", color: "var(--text-muted)",
            fontWeight: 300, marginTop: "2px",
          }}>
            You can continue the session from {own ? "them" : "it"}.
          </div>
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  } else if (mode === "reference") {
    title = "Delete reference?";
    body = (
      <>
        It leaves your saved references and search. The original stays
        where it is.
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ withDescendants: false })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          Delete
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  } else if (mode === "artifact") {
    title = "Delete artifact?";
    body = (
      <>
        <strong style={{ fontWeight: 400, color: "var(--text-primary)" }}>
          {itemTitle}
        </strong>{" "}
        and its version history will be removed. The AI will no longer
        see it.
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ withDescendants: false })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          Delete
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  } else if (mode === "thread") {
    title = "Delete entire thread?";
    body = (
      <>
        Your content in this thread will be removed. Your nodes remain as
        placeholders so other users' replies stay reachable (they own them).
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ withDescendants: true })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          Delete thread
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  } else if (hasChildren) {
    title = "Delete node?";
    body = (
      <>
        This node has replies. Choose how to handle them:
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ withDescendants: false })}
          style={{ ...buttonBaseStyle, color: "var(--text-primary)" }}
        >
          <div style={{ fontWeight: 500 }}>Delete this node only</div>
          <div style={{
            fontSize: "0.82rem", color: "var(--text-muted)",
            fontWeight: 300, marginTop: "2px",
          }}>
            Replies stay; this node becomes a placeholder.
          </div>
        </button>
        <button
          onClick={() => onConfirm({ withDescendants: true })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          <div style={{ fontWeight: 500 }}>
            Delete this node and all my replies
          </div>
          <div style={{
            fontSize: "0.82rem", color: "var(--text-muted)",
            fontWeight: 300, marginTop: "2px",
          }}>
            Other users' replies are kept (they own them).
          </div>
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  } else {
    title = "Delete node?";
    body = (
      <>
        Content and edit history will be removed.
      </>
    );
    buttons = (
      <>
        <button
          onClick={() => onConfirm({ withDescendants: false })}
          style={{ ...buttonBaseStyle, color: "var(--accent)" }}
        >
          Delete
        </button>
        <button
          onClick={onClose}
          style={{ ...buttonBaseStyle, color: "var(--text-secondary)" }}
        >
          Cancel
        </button>
      </>
    );
  }

  return (
    <div onClick={onClose} style={overlayStyle}>
      <div onClick={(e) => e.stopPropagation()} style={cardStyle}>
        <h2 style={titleStyle}>{title}</h2>
        <div style={bodyStyle}>{body}</div>
        <div style={buttonRowStyle}>{buttons}</div>
      </div>
    </div>
  );
}

export default DeleteConfirmDialog;
