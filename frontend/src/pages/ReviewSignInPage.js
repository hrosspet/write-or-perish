import React, { useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { loginStyles } from "../components/LoginPage";

const backendUrl = process.env.REACT_APP_BACKEND_URL || "";

// The review sign-in (backend/utils/review_account.py): a store's reviewer
// signs in to the review account with its username and the code from the
// store's notes. Linked from nowhere. The server answers 404 while
// REVIEW_SIGNIN_ENABLED is off, and the page then goes where an unknown
// address goes.
export const REVIEW_TEXT = {
  heading: "Review sign-in",
  subtitle: "For a store's review of Loore: the username and the code from the review notes.",
  username: "Username",
  code: "Code",
  submit: "Sign in",
  submitting: "Signing in...",
  failed: "Something went wrong. Please try again.",
};

const labelStyle = {
  color: "var(--text-muted)",
  fontSize: "0.7rem",
  fontFamily: "var(--sans)",
  fontWeight: 400,
  textTransform: "uppercase",
  letterSpacing: "0.15em",
  display: "block",
  marginBottom: "8px",
};

const errorStyle = {
  color: "var(--accent)",
  fontSize: "0.85rem",
  margin: "0 0 12px 0",
  fontFamily: "var(--sans)",
  fontWeight: 300,
};

function ReviewSignInPage() {
  // "checking", "open" or "off".
  const [state, setState] = useState("checking");
  const [username, setUsername] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    fetch(`${backendUrl}/auth/review-sign-in`, { credentials: "include" })
      .then((res) => { if (live) setState(res.ok ? "open" : "off"); })
      .catch(() => { if (live) setState("off"); });
    return () => { live = false; };
  }, []);

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const res = await fetch(`${backendUrl}/auth/review-sign-in`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ username, code }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.redirect) {
        // A full load, as after a sign-in link: the app reads the new
        // session from the start, the terms dialog included.
        window.location.href = data.redirect;
        return;
      }
      setError(data.error || REVIEW_TEXT.failed);
    } catch {
      setError(REVIEW_TEXT.failed);
    }
    setBusy(false);
  };

  if (state === "off") {
    return <Navigate to="/" replace />;
  }
  if (state === "checking") {
    return null;
  }

  return (
    <>
      <style>{loginStyles}</style>
      <div className="loore-login">
        <div className="loore-login-grain" />
        <div className="loore-login-wordmark">Loore</div>
        <div className="loore-login-card">
          <h1>{REVIEW_TEXT.heading}</h1>
          <p className="login-subtitle">{REVIEW_TEXT.subtitle}</p>
          <form onSubmit={submit} style={{ textAlign: "left", marginTop: "8px" }}>
            <label htmlFor="review-username" style={labelStyle}>
              {REVIEW_TEXT.username}
            </label>
            <input
              id="review-username"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              className="loore-login-input"
            />
            <label htmlFor="review-code" style={labelStyle}>
              {REVIEW_TEXT.code}
            </label>
            <input
              id="review-code"
              type="password"
              autoComplete="current-password"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              required
              className="loore-login-input"
            />
            {error && <p role="alert" style={errorStyle}>{error}</p>}
            <button
              type="submit"
              disabled={busy}
              className="loore-login-btn loore-login-btn-submit"
            >
              {busy ? REVIEW_TEXT.submitting : REVIEW_TEXT.submit}
            </button>
          </form>
        </div>
      </div>
    </>
  );
}

export default ReviewSignInPage;
