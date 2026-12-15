import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

// A sign-in link opened in a browser signed in to another account (A.153):
// opening the link does not switch accounts. The server holds that
// sign-in until the person answers here: sign in with the link's address
// instead (this browser's sign-in ends), or stay. The page shows the
// address the link was sent to, which the link itself carries, and
// nothing about the account behind it. The answer is a POST from this
// page (credentials, JSON), as on /invite-mismatch.

const backendUrl = process.env.REACT_APP_BACKEND_URL || "";

const EXPIRED = "This sign-in has expired. Open the link from your email again.";

const textStyle = {
  fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.95rem",
  color: "var(--text-secondary)", lineHeight: 1.7, margin: "0 0 1rem",
};

const buttonStyle = (primary, disabled) => ({
  padding: "10px 18px",
  borderRadius: "6px",
  border: "1px solid var(--accent)",
  background: primary ? "var(--accent)" : "none",
  color: primary ? "var(--bg-primary, #fff)" : "var(--accent)",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.9rem",
  cursor: disabled ? "default" : "pointer",
  opacity: disabled ? 0.5 : 1,
});

async function call(path, method) {
  const res = await fetch(`${backendUrl}${path}`, {
    method,
    headers: method === "POST" ? { "Content-Type": "application/json" } : {},
    credentials: "include",
    body: method === "POST" ? "{}" : undefined,
  });
  let data = {};
  try {
    data = await res.json();
  } catch (e) {
    data = {};
  }
  return { ok: res.ok, data };
}

// Shown inside a frame (another site's page), the buttons could be
// clicked without the person seeing this question: then only a link.
function framed() {
  try {
    return window.top !== window.self;
  } catch (e) {
    return true;
  }
}

export default function SwitchAccountPage() {
  const navigate = useNavigate();
  const [question, setQuestion] = useState(null); // {signed_in_as, email}
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const { ok, data } = await call("/auth/magic-link/switch", "GET");
        if (!active) return;
        if (ok && data.email) setQuestion(data);
        else setError(data.error || EXPIRED);
      } catch (e) {
        if (active) setError("Something went wrong. Please try again.");
      }
      if (active) setLoaded(true);
    })();
    return () => { active = false; };
  }, []);

  const signInInstead = async () => {
    setBusy(true);
    setError(null);
    try {
      const { ok, data } = await call("/auth/magic-link/switch", "POST");
      if (ok && data.redirect) {
        window.location.href = data.redirect;
        return;
      }
      setError(data.error || EXPIRED);
      setQuestion(null);
    } catch (e) {
      setError("Something went wrong. Please try again.");
    }
    setBusy(false);
  };

  const stay = async () => {
    setBusy(true);
    try {
      await call("/auth/magic-link/switch/cancel", "POST");
    } catch (e) {
      // Nothing changes by staying; the waiting sign-in expires anyway.
    }
    navigate("/", { replace: true });
  };

  const title = question?.signed_in_as
    ? `You are signed in as ${question.signed_in_as}`
    : "Sign in with this link?";

  if (!loaded) return null;

  return (
    <div style={{ maxWidth: 600, margin: "0 auto", padding: "4rem 1.5rem" }}>
      <h2 style={{
        fontFamily: "var(--serif)", fontWeight: 300, fontSize: "1.6rem",
        color: "var(--text-primary)", margin: "0 0 0.75rem",
      }}>
        {question ? title : "Sign in"}
      </h2>
      {question && (
        <p style={textStyle}>
          The link you opened signs in with {question.email}.
          {question.signed_in_as
            ? ` Sign in with it instead? You will be signed out of ${question.signed_in_as} in this browser.`
            : " Sign in with it?"}
        </p>
      )}
      {error && (
        <p role="status" style={{ ...textStyle, color: "var(--error, #c0392b)" }}>{error}</p>
      )}
      {question && !framed() && (
        <div style={{ display: "flex", gap: "12px", flexWrap: "wrap", marginTop: "1.5rem" }}>
          <button type="button" onClick={stay} disabled={busy} style={buttonStyle(false, busy)}>
            {question.signed_in_as ? `Stay signed in as ${question.signed_in_as}` : "Cancel"}
          </button>
          <button type="button" onClick={signInInstead} disabled={busy} style={buttonStyle(true, busy)}>
            Sign in with {question.email}
          </button>
        </div>
      )}
      {question && framed() && (
        <p style={textStyle}>
          <a href={window.location.href} target="_top" rel="noopener noreferrer"
             style={{ color: "var(--accent)" }}>Open this page in its own tab</a> to answer.
        </p>
      )}
      {!question && (
        <p style={textStyle}>
          <Link to="/" style={{ color: "var(--accent)" }}>Go to Loore</Link>
        </p>
      )}
    </div>
  );
}
