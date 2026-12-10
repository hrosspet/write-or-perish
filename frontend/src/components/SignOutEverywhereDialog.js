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

const buttonBaseStyle = {
  fontFamily: "var(--sans)",
  fontSize: "0.9rem",
  fontWeight: 400,
  padding: "10px 16px",
  borderRadius: "6px",
  textAlign: "left",
  background: "var(--bg-deep)",
  border: "1px solid var(--border)",
};

/**
 * Asked before Sign out everywhere (A.153): it ends every sign-in of the
 * account, this browser's too, so it is confirmed first and can be
 * dismissed. onConfirm() asks the server; the page then goes to the
 * sign-in page. `error` is shown when the server refused.
 */
function SignOutEverywhereDialog({ open, busy, error, onConfirm, onClose }) {
  useEffect(() => {
    if (!open) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div onClick={onClose} style={overlayStyle}>
      <div
        onClick={(e) => e.stopPropagation()}
        style={cardStyle}
        role="dialog"
        aria-modal="true"
        aria-labelledby="sign-out-everywhere-title"
      >
        <h2 id="sign-out-everywhere-title" style={titleStyle}>Sign out everywhere?</h2>
        <p style={bodyStyle}>
          Every browser and phone signed in to this account is signed out,
          this one too. To use Loore there again, sign in again.
        </p>
        <p style={bodyStyle}>
          The Chrome clipper's token keeps working. You can revoke it on the
          References page.
        </p>
        {error && (
          <p role="status" style={{ ...bodyStyle, color: "var(--error)" }}>{error}</p>
        )}
        <div style={buttonRowStyle}>
          <button
            onClick={onConfirm}
            disabled={busy}
            style={{
              ...buttonBaseStyle,
              color: "var(--accent)",
              cursor: busy ? "default" : "pointer",
              opacity: busy ? 0.45 : 1,
            }}
          >
            {busy ? "One moment…" : "Sign out everywhere"}
          </button>
          <button
            onClick={onClose}
            style={{ ...buttonBaseStyle, color: "var(--text-secondary)", cursor: "pointer" }}
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

export default SignOutEverywhereDialog;
