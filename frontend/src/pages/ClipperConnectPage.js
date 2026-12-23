import React, { useEffect, useRef, useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { here, signInPath } from '../utils/destination';
import {
  CHALLENGE_ATTRIBUTE, CODE_MESSAGE, RESULT_MESSAGE, WAIT_FOR_ANSWER_MS,
  WAIT_FOR_EXTENSION_MS, framed, readChallenge, savedPagesText, tokenNameFor,
} from '../utils/clipperConnect';

// /clipper/connect: the Loore Clipper extension opens this page when the
// person presses Connect to Loore in it (A.175). The extension's script
// puts its challenge on the page; the signed-in person reads what
// connecting does and presses the button; the page asks the server for a
// one-time code and gives it to the extension's script in this page,
// which trades it for the token. The token never reaches this page.

const pageStyle = { maxWidth: 600, margin: '0 auto', padding: '4rem 1.5rem' };

const titleStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.6rem',
  color: 'var(--text-primary)', margin: '0 0 0.75rem',
};

const textStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  color: 'var(--text-secondary)', lineHeight: 1.7, margin: '0 0 1rem',
};

const noteStyle = { ...textStyle, fontSize: '0.85rem', color: 'var(--text-muted)' };

const buttonStyle = (primary, disabled) => ({
  padding: '10px 18px',
  borderRadius: '6px',
  border: '1px solid var(--accent)',
  background: primary ? 'var(--accent)' : 'none',
  color: primary ? 'var(--bg-primary, #fff)' : 'var(--accent)',
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.9rem',
  cursor: disabled ? 'default' : 'pointer',
  opacity: disabled ? 0.5 : 1,
});

const linkStyle = { color: 'var(--accent)' };

const NO_ANSWER = 'The extension did not answer. Open its Options to check '
  + 'the connection, or press Connect to Loore there again.';

function Page({ title, children }) {
  return (
    <div style={pageStyle}>
      <h2 style={titleStyle}>{title}</h2>
      {children}
    </div>
  );
}

export default function ClipperConnectPage() {
  const { user, loading, setUser } = useUser();
  const location = useLocation();
  const navigate = useNavigate();
  const [challenge, setChallenge] = useState(() => readChallenge());
  const [waited, setWaited] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [connectedAs, setConnectedAs] = useState(null);
  // The challenge whose code went to the extension, until it answers.
  const sentFor = useRef(null);
  const answerTimer = useRef(null);

  // The extension's script sets the challenge once the page has loaded
  // (again after a reload); nothing else does.
  useEffect(() => {
    const update = () => setChallenge(readChallenge());
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement,
      { attributes: true, attributeFilter: [CHALLENGE_ATTRIBUTE] });
    update();
    const timer = setTimeout(() => setWaited(true), WAIT_FOR_EXTENSION_MS);
    return () => {
      observer.disconnect();
      clearTimeout(timer);
    };
  }, []);

  // The extension's answer, posted by its script to this window.
  useEffect(() => {
    const onMessage = (event) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      const d = event.data;
      if (!d || d.type !== RESULT_MESSAGE || !sentFor.current
          || d.challenge !== sentFor.current) return;
      sentFor.current = null;
      clearTimeout(answerTimer.current);
      setBusy(false);
      if (d.ok) {
        setConnectedAs(d.username || '');
      } else {
        setError(d.message || 'The extension could not connect. Please try again.');
      }
    };
    window.addEventListener('message', onMessage);
    return () => {
      window.removeEventListener('message', onMessage);
      clearTimeout(answerTimer.current);
    };
  }, []);

  if (framed()) {
    return (
      <Page title="Connect the Loore Clipper">
        <p style={textStyle}>
          <a href={window.location.href} target="_top" rel="noopener noreferrer"
             style={linkStyle}>Open this page in its own tab</a> to connect.
        </p>
      </Page>
    );
  }

  if (loading) return null;

  if (!user) {
    return (
      <Page title="Connect the Loore Clipper">
        <p style={textStyle}>
          Sign in to Loore to connect the clipper. You come back here
          afterwards to finish.
        </p>
        <Link to={signInPath(here(location))} style={{ ...buttonStyle(true, false), textDecoration: 'none', display: 'inline-block' }}>
          Sign in
        </Link>
      </Page>
    );
  }

  // As on every page of the app (ProtectedRoute).
  if (!user.approved) return <Navigate to="/beta-thank-you" replace />;

  if (connectedAs !== null) {
    return (
      <Page title="The Loore Clipper is connected">
        <p style={textStyle}>
          It now saves to your account{connectedAs ? ` (${connectedAs})` : ''}.
          Press Alt+Shift+L on a page to save it and close its tab, or
          Alt+Shift+K to save it and keep the tab open.
        </p>
        <p style={noteStyle}>
          You can close this tab. The clipper’s token is listed on
          the <Link to="/references#clipper" style={linkStyle}>References page</Link>, where
          you can revoke it.
        </p>
      </Page>
    );
  }

  if (!challenge) {
    return (
      <Page title="Connect the Loore Clipper">
        {waited ? (
          <>
            <p style={textStyle}>
              This page connects the Loore Clipper browser extension to your
              account. Start from the extension: click its button in
              Chrome’s toolbar and press Connect to Loore.
            </p>
            <p style={noteStyle}>
              Not installed yet? See Chrome clipper on
              the <Link to="/references#clipper" style={linkStyle}>References page</Link>.
            </p>
          </>
        ) : (
          <p style={noteStyle}>Waiting for the Loore Clipper…</p>
        )}
      </Page>
    );
  }

  const turnOn = !user.external_content_enabled;

  const connect = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.post('/external/clipper/connect', {
        challenge, turn_on_external_references: turnOn,
      });
      if (turnOn) {
        setUser((prev) => (prev ? { ...prev, external_content_enabled: true } : prev));
      }
      sentFor.current = challenge;
      answerTimer.current = setTimeout(() => {
        if (!sentFor.current) return;
        sentFor.current = null;
        setBusy(false);
        setError(NO_ANSWER);
      }, WAIT_FOR_ANSWER_MS);
      // To this window only: the extension's script listens here.
      window.postMessage({ type: CODE_MESSAGE, code: res.data.code, challenge },
        window.location.origin);
    } catch (e) {
      setBusy(false);
      setError((e.response && e.response.data && e.response.data.error)
        || 'Could not connect. Please try again.');
    }
  };

  return (
    <Page title="Connect the Loore Clipper">
      <p style={textStyle}>
        Connect the Loore Clipper extension in this browser to your Loore
        account, <strong style={{ fontWeight: 400, color: 'var(--text-primary)' }}>{user.username}</strong>?
      </p>
      <p style={textStyle}>
        Connected, it can save the pages you choose to your references while
        External references are on in your account, and replace a page saved
        before with a fuller copy. It cannot read your
        entries or your saved pages. It gets a token of its own, listed on
        the References page as “{tokenNameFor()}”, where you can revoke it at
        any time.
      </p>
      <p style={textStyle}>{savedPagesText(user)}</p>
      {turnOn && (
        <p style={textStyle}>
          Connecting also turns on External references in your account,
          which are off now: Loore can then search your saved pages, tweets
          and bookmarks in conversations and quote them.
        </p>
      )}
      <p style={noteStyle}>
        If you did not just press Connect to Loore in the extension, close
        this page.
      </p>
      {error && (
        <p role="status" style={{ ...textStyle, color: 'var(--error, #c0392b)' }}>{error}</p>
      )}
      <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginTop: '1.5rem' }}>
        <button type="button" onClick={() => navigate('/')} disabled={busy}
                style={buttonStyle(false, busy)}>
          Cancel
        </button>
        <button type="button" onClick={connect} disabled={busy} style={buttonStyle(true, busy)}>
          {busy ? 'Connecting…' : (turnOn ? 'Turn on External references and connect' : 'Connect')}
        </button>
      </div>
    </Page>
  );
}
