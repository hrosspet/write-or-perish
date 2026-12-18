import React, { useEffect, useRef, useState } from 'react';
import { useUser } from '../contexts/UserContext';
import OwnTweetsChoiceDialog from './OwnTweetsChoiceDialog';
import { Link, useNavigate } from 'react-router-dom';
import { formatDay } from '../utils/date';

// A handle as typed or stored, for comparing: no "@", no case.
const sameHandle = (a, b) => !!a && !!b
  && a.trim().replace(/^@/, '').toLowerCase() === b.trim().replace(/^@/, '').toLowerCase();

/**
 * The cards under "Add from other sources" (#155 / Download substrate):
 * what someone else wrote, saved as references: Community Archive tweets,
 * X bookmarks, and web clips from the Chrome clipper (#232). References
 * are searchable next to the person's own entries and never enter the
 * profile. Until 2026-12-10 they stood on the Import page, which now takes
 * the person's own writing only; until 2026-12-16 "Add from other
 * sources" was a section of the References page. Since then it is in the
 * Save a reference dialog of the page's plus (SaveReferenceModal), with
 * the PDF part above these cards (Peter, 2026-12-16).
 *
 * `sources` is the page's useReferenceSources(): the cards' state lives
 * with the page, so closing the dialog stops no fetch or sync. The token
 * just created is shown by the page (NewTokenDialog), above the dialog.
 * `scrollTo` ('x-bookmarks' or 'clipper') is the card a link asked for:
 * the dialog scrolls to it when the cards appear.
 */

const cardStyle = {
  background: 'var(--bg-card)',
  border: '1px solid var(--border)',
  borderRadius: '10px',
  padding: '20px 24px',
  marginBottom: '16px',
};

const titleStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.2rem',
  color: 'var(--text-primary)', margin: '0 0 6px 0',
};

const helpStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  color: 'var(--text-muted)', margin: '0 0 14px 0', lineHeight: 1.6,
};

// The clipper's install steps, in a closed "For developers" disclosure
// (Peter, 2026-12-13): they load the extension from a folder of the
// repository, which most people never do.
const developerSummaryStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  color: 'var(--text-muted)', cursor: 'pointer', margin: '0 0 8px 0',
};

// The step that connects an installed clipper to Loore: after the Chrome
// Web Store link when the clipper is in the store, else after the
// developer install steps.
const CLIPPER_CONNECT_STEP = 'Then click the extension’s button and press '
  + 'Connect to Loore: Loore opens, you press Connect, and the extension '
  + 'gets its own token. Or create a token below and paste it in the '
  + 'extension’s Options under Advanced. A token can add references and '
  + 'replace one saved before with a fuller copy; it cannot read your '
  + 'entries or the text of your references.';

const inputStyle = {
  background: 'var(--bg-input)', border: '1px solid var(--border)',
  borderRadius: '6px', color: 'var(--text-primary)',
  fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 300,
  padding: '8px 12px',
};

const buttonStyle = {
  padding: '8px 18px', background: 'var(--accent)', border: 'none',
  borderRadius: '6px', color: 'var(--bg-deep)',
  fontFamily: 'var(--sans)', fontSize: '0.85rem', fontWeight: 400,
  cursor: 'pointer',
};

const ghostButtonStyle = {
  ...buttonStyle, background: 'none',
  border: '1px solid var(--border)', color: 'var(--text-muted)',
};

const codeStyle = {
  fontFamily: 'var(--mono, ui-monospace, monospace)', fontSize: '0.8rem',
  color: 'var(--text-secondary)', background: 'var(--bg-input)',
  padding: '1px 5px', borderRadius: '4px',
};

// Floating "Copied" label above the chrome://extensions address. Native
// title tooltips can't be shown on demand, so this is a small custom one.
const copiedTipStyle = {
  position: 'absolute', left: '50%', bottom: 'calc(100% + 6px)',
  transform: 'translateX(-50%)',
  background: 'var(--bg-deep)', border: '1px solid var(--border)',
  borderRadius: '4px', padding: '3px 8px', whiteSpace: 'nowrap',
  fontFamily: 'var(--sans)', fontSize: '0.75rem', fontWeight: 400,
  color: 'var(--text-primary)', pointerEvents: 'none', zIndex: 2,
};

// A card a link names is scrolled to the top of the dialog's scrolling
// part, with this much room above it (72px on the page, for the bar).
const CARD_SCROLL_MARGIN = '12px';

const tokenRowStyle = {
  display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap',
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  color: 'var(--text-muted)', padding: '8px 0',
  borderTop: '1px solid var(--border)',
};

export default function ExternalImport({ sources, scrollTo = null }) {
  const { user } = useUser();
  // The clipper's Chrome Web Store page, "" while it is not in the store
  // (CLIPPER_WEB_STORE_URL, sent in the user payload).
  const storeUrl = (user && user.clipper_web_store_url) || '';
  const {
    caUsername, setCaUsername, caStatus, xStatus, xSyncMsg, syncing,
    importing, importMsg, busy, tokens, tokenMsg, newToken, show,
    fetchCA: saveCA, importBookmarksFile, syncX, createToken, revokeToken,
  } = sources;
  const navigate = useNavigate();
  // The person's own X handle typed into the Community Archive card
  // (A.184): ask whether references or entries before saving anything.
  const [ownChoiceOpen, setOwnChoiceOpen] = useState(false);

  // "Fetch tweets": the person's own X account (user.own_tweets_handle,
  // the one Loore knows is theirs) gets the choice first; any other
  // handle is saved as references at once, as before.
  const fetchCA = () => {
    if (!caUsername.trim()) return;
    if (sameHandle(caUsername, user && user.own_tweets_handle)) {
      setOwnChoiceOpen(true);
      return;
    }
    saveCA();
  };

  const chooseOwnTweets = (choice) => {
    setOwnChoiceOpen(false);
    if (choice === 'entries') {
      navigate('/import#own-tweets');
      return;
    }
    saveCA();
  };
  const [addressCopied, setAddressCopied] = useState(false);
  const fileRef = useRef(null);

  // The token just created is shown above the dialog (NewTokenDialog, by
  // the page). Create token is disabled while it is made, so the browser
  // has moved the focus away from it: when the token closes, the focus
  // comes back here, inside the dialog.
  const createRef = useRef(null);
  const tokenWasShown = useRef(false);
  useEffect(() => {
    if (newToken) {
      tokenWasShown.current = true;
    } else if (tokenWasShown.current) {
      tokenWasShown.current = false;
      if (createRef.current) createRef.current.focus({ preventScroll: true });
    }
  }, [newToken]);

  // Each time the cards appear: the X status and the tokens load, and
  // the page knows the cards are on screen (no toasts for their lines).
  // `show` is the same function for the page's lifetime.
  useEffect(() => show(), [show]);

  // A link to a card (the "X disconnected" notice, X's connect coming
  // back, the clipper's pages) opens the dialog with the cards and names
  // the card. The X card only takes its final height once the status has
  // loaded, so scroll again when the first status is in, and then never
  // again while the cards are shown: the polls of a fetch or sync replace
  // xStatus every few seconds, and the person may have scrolled meanwhile.
  const scrolled = useRef(false);
  const statusIn = xStatus !== null;
  useEffect(() => {
    if (!scrollTo || scrolled.current) return;
    const el = document.getElementById(scrollTo);
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'start' });
    if (statusIn) scrolled.current = true;
  }, [scrollTo, statusIn]);

  // Chrome refuses to open chrome:// pages from a web page (link or
  // window.open), so the address is copy-to-paste instead of a link.
  const copyExtensionsAddress = async () => {
    try {
      await navigator.clipboard.writeText('chrome://extensions');
      setAddressCopied(true);
      setTimeout(() => setAddressCopied(false), 1500);
    } catch (e) {
      setAddressCopied(false);
    }
  };

  return (
    <div>
      <div style={cardStyle}>
        <h3 style={titleStyle}>Community Archive</h3>
        <p style={helpStyle}>
          Save someone's tweets from the open Community Archive, which holds
          the tweets of every account that donated its archive. They are
          saved as references. To bring in your own tweets as your writing,
          use the{' '}
          <Link to="/import" style={{ color: 'var(--accent)' }}>Import page</Link>.
        </p>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <input
            value={caUsername}
            onChange={(e) => setCaUsername(e.target.value)}
            placeholder="@username"
            style={{ ...inputStyle, flex: '1 1 180px' }}
          />
          <button onClick={fetchCA} disabled={busy} style={buttonStyle}>
            Fetch tweets
          </button>
        </div>
        {caStatus && <p style={{ ...helpStyle, margin: '10px 0 0 0' }}>{caStatus}</p>}
      </div>

      <div id="x-bookmarks" style={{ ...cardStyle, scrollMarginTop: CARD_SCROLL_MARGIN }}>
        <h3 style={titleStyle}>X Bookmarks</h3>
        {xStatus && xStatus.revoked ? (
          <>
            <p style={helpStyle}>
              X disconnected {xStatus.handle ? `(@${xStatus.handle}) ` : ''}—
              access was revoked or expired. Reconnect to resume nightly
              bookmark sync.
            </p>
            <a href={`${process.env.REACT_APP_BACKEND_URL}/api/external/twitter/connect`}>
              <button style={buttonStyle}>Reconnect X</button>
            </a>
          </>
        ) : xStatus && xStatus.connected ? (
          <>
            <p style={helpStyle}>
              Connected as @{xStatus.handle}
              {xStatus.last_synced_at ? ` · last synced ${formatDay(xStatus.last_synced_at)}` : ''}
            </p>
            <button onClick={syncX} disabled={busy} style={buttonStyle}>
              {syncing ? 'Syncing\u2026' : 'Sync bookmarks'}
            </button>
            {xSyncMsg && (
              <p style={{ ...helpStyle, marginTop: '8px', color: 'var(--text-secondary)' }}>
                {xSyncMsg}
              </p>
            )}
            <p style={{ ...helpStyle, marginTop: '8px' }}>
              New bookmarks sync automatically once a night — the button is
              just for syncing right now.
            </p>
          </>
        ) : xStatus && xStatus.configured ? (
          <>
            <p style={helpStyle}>
              Connect your X account to save your X bookmarks here as
              references. X's API serves roughly the 100 most recent; after
              that, new bookmarks sync in nightly.
            </p>
            <a href={`${process.env.REACT_APP_BACKEND_URL}/api/external/twitter/connect`}>
              <button style={buttonStyle}>Connect X</button>
            </a>
          </>
        ) : (
          <p style={helpStyle}>
            Direct sync isn't configured yet. You can still import a
            bookmarks JSON export:
          </p>
        )}
        {(!(xStatus && xStatus.configured) || (user && user.craft_mode)) && (
          <div style={{ marginTop: '10px' }}>
            {xStatus && xStatus.configured && (
              <p style={helpStyle}>
                Craft: import a bookmarks JSON export (browser-exporter
                format) — covers bookmarks beyond the API's recent window.
              </p>
            )}
            <input
              ref={fileRef}
              type="file"
              accept="application/json"
              style={{ display: 'none' }}
              onChange={(e) => {
                const file = e.target.files[0];
                // Reset, so the same file can be picked again
                e.target.value = '';
                if (file) importBookmarksFile(file);
              }}
            />
            <button
              onClick={() => fileRef.current && fileRef.current.click()}
              disabled={busy}
              style={{
                ...buttonStyle, background: 'none',
                border: '1px solid var(--border)', color: 'var(--text-muted)',
              }}
            >
              {importing ? 'Importing\u2026' : 'Import bookmarks JSON'}
            </button>
            {importMsg && (
              <p style={{ ...helpStyle, marginTop: '8px', color: 'var(--text-secondary)' }}>
                {importMsg}
              </p>
            )}
          </div>
        )}
      </div>

      {/* Rides the Account's "External references" switch (on for new
          accounts while EXTERNAL_REFERENCES_DEFAULT_ON is on): the clipper
          only makes sense once Loore searches references. */}
      {user && user.external_content_enabled && (
      <div id="clipper" style={{ ...cardStyle, scrollMarginTop: CARD_SCROLL_MARGIN }}>
        <h3 style={titleStyle}>Chrome clipper</h3>
        <p style={helpStyle}>
          Save any open tab into your references with one key press. The
          extension reads the page in your browser, sends the text to
          Loore, and closes the tab. Clips are references, not your
          writing: they are searchable and quotable, and never enter your
          profile.
        </p>
        {/* The clipper's Chrome Web Store page (the server's
            CLIPPER_WEB_STORE_URL, Peter, 2026-12-14): set, a link to it
            and the step that connects the clipper to Loore; empty, the
            only install is the developer one below. */}
        {storeUrl ? (
          <>
            <p style={helpStyle} data-testid="clipper-web-store">
              <a href={storeUrl} target="_blank" rel="noopener noreferrer"
                style={{ color: 'var(--accent)' }}>
                Install the clipper from the Chrome Web Store
              </a>
            </p>
            <p style={helpStyle}>{CLIPPER_CONNECT_STEP}</p>
          </>
        ) : (
          <p style={helpStyle} data-testid="clipper-not-in-store">
            The clipper is not in the Chrome Web Store yet.
          </p>
        )}
        <details data-testid="clipper-developer-install">
          <summary style={developerSummaryStyle}>For developers</summary>
          <p style={helpStyle}>
          Install: open{' '}
          <span style={{ position: 'relative', display: 'inline-block' }}>
            <code
              onClick={copyExtensionsAddress}
              title="Click to copy"
              style={{ ...codeStyle, cursor: 'pointer' }}
            >
              chrome://extensions
            </code>
            {addressCopied && (
              <span role="status" style={copiedTipStyle}>Copied</span>
            )}
          </span>
          , turn on Developer mode, choose “Load unpacked” and pick the{' '}
          <code style={codeStyle}>extension/</code> folder of the Loore
          repository.
          </p>
          {!storeUrl && <p style={helpStyle}>{CLIPPER_CONNECT_STEP}</p>}
        </details>
        {tokens.length > 0 && (
          <div style={{ marginBottom: '12px' }}>
            {tokens.map((t) => (
              <div key={t.id} style={tokenRowStyle}>
                <span style={{ color: 'var(--text-primary)' }}>{t.name}</span>
                <code style={codeStyle}>loore_{t.prefix}…</code>
                <span>created {formatDay(t.created_at, '?')}</span>
                <span>
                  {t.last_used_at ? `last used ${formatDay(t.last_used_at)}` : 'never used'}
                </span>
                <button
                  onClick={() => revokeToken(t.id)}
                  disabled={busy}
                  style={{ ...ghostButtonStyle, padding: '4px 10px', marginLeft: 'auto' }}
                >
                  Revoke
                </button>
              </div>
            ))}
          </div>
        )}
        <button ref={createRef} onClick={createToken} disabled={busy} style={buttonStyle}>
          Create token
        </button>
        {tokenMsg && (
          <p style={{ ...helpStyle, marginTop: '8px', color: 'var(--text-secondary)' }}>
            {tokenMsg}
          </p>
        )}
      </div>
      )}
      <OwnTweetsChoiceDialog
        open={ownChoiceOpen}
        handle={user && user.own_tweets_handle}
        onChoose={chooseOwnTweets}
        onClose={() => setOwnChoiceOpen(false)}
      />
    </div>
  );
}
