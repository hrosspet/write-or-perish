import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api from "../api";
import MarkdownBody from "./MarkdownBody";
import { useIsMobile } from "../hooks/useIsMobile";
import { formatDate } from "../utils/date";
import { atName, possessive } from "../utils/circles";
import { changelogLinkHref } from "../utils/fromChangelog";

/**
 * The dev-update channel surface (#207): shows unread changelog sections,
 * targeted notifications, and pending admin polls when the user opens
 * Loore. Appears only when something is unread; closing it (or "Later")
 * shows the remaining items again next visit, "Got it" dismisses an item
 * for good. Poll answers follow the two-phase opt-in: an LLM draft is
 * requested explicitly, and nothing leaves the account until "Send".
 */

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
  width: "560px",
  maxWidth: "92vw",
  maxHeight: "82vh",
  overflowY: "auto",
};

const headerStyle = {
  fontFamily: "var(--serif)",
  fontSize: "1.65rem",
  fontWeight: 400,
  color: "var(--text-primary)",
  margin: 0,
  marginBottom: "0.25rem",
};

const itemStyle = {
  borderTop: "1px solid var(--border)",
  paddingTop: "1.25rem",
  marginTop: "1.25rem",
};

// The serif title must outweigh the sans body (whose **bolds** render at
// 700) — Cormorant asserts itself through size, not weight.
const itemTitleStyle = {
  fontFamily: "var(--serif)",
  fontSize: "1.4rem",
  fontWeight: 400,
  lineHeight: 1.3,
  color: "var(--text-primary)",
  margin: "0.4rem 0 0",
};

const dateStyle = {
  fontFamily: "var(--sans)",
  fontSize: "0.72rem",
  fontWeight: 300,
  color: "var(--text-muted)",
  letterSpacing: "0.08em",
  textTransform: "uppercase",
};

// Serif line sitting under an eyebrow label (poll questions, issue
// notifications): the eyebrow already gives it structure, so it steps
// down from the bare item title and keeps clear of the modal header.
const eyebrowTitleStyle = {
  ...itemTitleStyle,
  fontSize: "1.25rem",
};

const buttonRowStyle = {
  display: "flex",
  flexWrap: "wrap",
  gap: "10px",
  justifyContent: "flex-end",
  marginTop: "1rem",
};

const ghostButtonStyle = {
  fontFamily: "var(--sans)", fontSize: "0.85rem", fontWeight: 300,
  padding: "8px 16px", borderRadius: "6px", cursor: "pointer",
  background: "none", border: "1px solid var(--border)",
  color: "var(--text-secondary)",
};

const accentButtonStyle = {
  fontFamily: "var(--sans)", fontSize: "0.85rem", fontWeight: 400,
  padding: "8px 16px", borderRadius: "6px", cursor: "pointer",
  background: "var(--accent)", border: "none",
  color: "var(--bg-deep)",
};

const mutedNoteStyle = {
  fontFamily: "var(--sans)", fontSize: "0.78rem", fontWeight: 300,
  color: "var(--text-muted)", lineHeight: 1.5,
};

const textareaStyle = {
  width: "100%", minHeight: "110px", boxSizing: "border-box",
  fontFamily: "var(--sans)", fontSize: "0.9rem", fontWeight: 300,
  lineHeight: 1.6, color: "var(--text-primary)",
  background: "var(--bg-surface)", border: "1px solid var(--border)",
  borderRadius: "8px", padding: "10px 12px", resize: "vertical",
  marginTop: "0.6rem",
};

function ChangelogItem({ section, onDone }) {
  const mark = (action) => {
    api.post(`/updates/changelog/${section.id}/${action}`).catch(() => {});
    onDone();
  };
  // Every link in the body opens in a new tab, links to Loore's own pages
  // too (2026-12-22). Following one is not acknowledging: nothing
  // is recorded, and the section stays open here, unread. The new tab
  // shows the page without this window over it (utils/fromChangelog).
  return (
    <div style={itemStyle}>
      {section.date && <div style={dateStyle}>{section.date}</div>}
      <h3 style={itemTitleStyle}>{section.title}</h3>
      <MarkdownBody flowText newTabHref={changelogLinkHref} style={{
        fontSize: "0.9rem",
        color: "var(--text-secondary)",
        marginTop: "0.9rem",
      }}>
        {section.body}
      </MarkdownBody>
      <div style={buttonRowStyle}>
        <button style={ghostButtonStyle} onClick={() => mark("skip")}>
          Later
        </button>
        <button style={accentButtonStyle} onClick={() => mark("read")}>
          Got it
        </button>
      </div>
    </div>
  );
}

// Issue-close notifications carry the verdict in `type`; the modal shows
// it as a small eyebrow (same register as the poll's "A question from
// the developer") over the user's own issue title in serif — the modal
// header keeps the typographic high ground. Unknown types render as
// before: bare title, no eyebrow.
const NOTIFICATION_EYEBROWS = {
  fix_ready: "Your issue has been fixed",
  issue_declined: "Your issue — closed without a fix",
  x_disconnected: "Action needed",
  fix_ready_to_try: "What you asked for is ready to try",
  fix_live: "What you asked for is live",
  fix_in_next_app: "What you asked for is done",
  fix_declined: "What you asked for is not being built",
};
// What the person asked for (docs/FIX-COPIES.md) is told once: shown is
// read, whichever way the window closes. The page What you asked for keeps
// it. Only the first of them asks for anything, so only it has "Not now".
const TOLD_ONCE = {
  fix_ready_to_try: "Not now", fix_live: "Got it", fix_in_next_app: "Got it", fix_declined: "Got it",
};

// What another person waits for an answer to, or has answered
// (INTRODUCTIONS_V1): the page is the whole of it, so going there is the
// main button and reads the notice. It stays on the page of Introductions.
const LOOK_FIRST = ["introduction_request", "introduction_made"];

// What the item is announcing, stamped: "v7 · Aug 9, 2026", in the same
// wording the profile page uses. An unread notification survives every
// exit except "Got it", so it can outlive the event by weeks — the stamp
// is what tells the reader they're looking at something they've seen.
function metaLine(meta) {
  if (!meta || !meta.version) return null;
  const when = formatDate(meta.created_at);
  return when ? `v${meta.version} · ${when}` : `v${meta.version}`;
}

function NotificationItem({ notification, onDone, onCloseModal }) {
  const navigate = useNavigate();
  const eyebrow = NOTIFICATION_EYEBROWS[notification.type];
  const stamp = metaLine(notification.meta);
  const lookReads = LOOK_FIRST.includes(notification.type);
  // The notice of an errand's end only says that something is waiting
  // behind the link: there too looking is the main button, in its last
  // place. It stays unread until the session or the errand was opened.
  const lookFirst = (lookReads || notification.type === "errand") && !!notification.link;
  const putAway = TOLD_ONCE[notification.type];
  const { id } = notification;
  useEffect(() => {
    if (putAway) api.post(`/updates/notifications/${id}/read`).catch(() => {});
  }, [putAway, id]);
  const mark = (action) => {
    api.post(`/updates/notifications/${notification.id}/${action}`)
      .catch(() => {});
    onDone();
  };
  // Looking is not acknowledging: taking a look records a skip (stays
  // unread) — "Got it" is the explicit dismiss. External URLs (a GitHub
  // issue, a staging instance) open in a new tab and the modal stays
  // open with the item, so the user returns to it and decides. In-app
  // routes must close the WHOLE modal first — navigating under a
  // still-open overlay looks like the click did nothing; the unread
  // item comes back next visit.
  const takeALook = () => {
    api.post(`/updates/notifications/${notification.id}/${lookReads ? "read" : "skip"}`)
      .catch(() => {});
    if (/^https?:\/\//.test(notification.link)) {
      window.open(notification.link, "_blank", "noopener,noreferrer");
    } else {
      onCloseModal();
      navigate(notification.link);
    }
  };
  return (
    <div style={itemStyle}>
      {eyebrow && <div style={dateStyle}>{eyebrow}</div>}
      {stamp && <div style={dateStyle}>{stamp}</div>}
      <h3 style={eyebrow ? eyebrowTitleStyle : itemTitleStyle}>
        {notification.title}
      </h3>
      {notification.body && (
        <p style={{
          fontFamily: "var(--sans)", fontSize: "0.9rem", fontWeight: 300,
          color: "var(--text-secondary)", lineHeight: 1.6,
          margin: "0.9rem 0 0",
        }}>
          {notification.body}
        </p>
      )}
      {putAway ? (
        <div style={buttonRowStyle}>
          <button style={ghostButtonStyle} onClick={onDone}>{putAway}</button>
          {notification.link && (
            <button
              style={accentButtonStyle}
              onClick={() => { onCloseModal(); navigate(notification.link); }}
            >
              Take a look
            </button>
          )}
        </div>
      ) : (
      <div style={buttonRowStyle}>
        <button style={ghostButtonStyle} onClick={() => mark("skip")}>
          Later
        </button>
        {notification.link && !lookFirst && (
          <button style={ghostButtonStyle} onClick={takeALook}>
            Take a look
          </button>
        )}
        <button style={lookFirst ? ghostButtonStyle : accentButtonStyle} onClick={() => mark("read")}>
          Got it
        </button>
        {lookFirst && (
          <button style={accentButtonStyle} onClick={takeALook}>
            Take a look
          </button>
        )}
      </div>
      )}
    </div>
  );
}

// A note about a shared entry (Circles): "<name> shared an entry with
// you." with its two actions. "Read it" opens the entry and settles the
// note; "Don't show <name>'s entries" stops both the notes and the
// entries from that person (the server settles their waiting notes),
// and the sender is never told. Closing the modal leaves the note for
// the next visit, like every other item.
function CircleShareItem({ notification, onDone, onDoneFrom, onCloseModal }) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const name = notification.actor_username;
  const readIt = () => {
    api.post(`/updates/notifications/${notification.id}/read`)
      .catch(() => {});
    onCloseModal();
    navigate(notification.link);
  };
  const hide = () => {
    setBusy(true);
    api.post('/circles/mutes', { username: name })
      .catch(() => {})
      .finally(() => onDoneFrom(name));
  };
  return (
    <div style={itemStyle}>
      <h3 style={itemTitleStyle}>{notification.title}</h3>
      <p style={{
        fontFamily: "var(--sans)", fontSize: "1rem", fontWeight: 300,
        color: "var(--text-primary)", lineHeight: 1.55,
        margin: "0.9rem 0 0",
      }}>
        {notification.body}
      </p>
      <p style={{ ...mutedNoteStyle, fontSize: "0.875rem", margin: "0.6rem 0 0",
                  color: "var(--text-secondary)" }}>
        {atName(name)} is not told what you choose.
      </p>
      <div style={buttonRowStyle}>
        <button style={ghostButtonStyle} onClick={hide} disabled={busy}>
          Don't show {possessive(name)} entries
        </button>
        <button style={accentButtonStyle} onClick={readIt} disabled={busy}>
          Read it
        </button>
      </div>
    </div>
  );
}

// Human wording for what the draft may read — must match the backend
// Poll.DATA_SOURCES semantics (informed consent, shown before opt-in 1).
const DATA_SOURCE_LABELS = {
  derived: "your profile, recent summary and intentions",
  recent_window: "your recent writing (as much as fits its context window)",
};

function PollItem({ poll, onDone }) {
  const [response, setResponse] = useState(poll.response);
  const [text, setText] = useState(poll.response?.content || "");
  const [writing, setWriting] = useState(
    !!(poll.response && poll.response.content));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const pollTimer = useRef(null);

  const drafting = response?.status === "drafting";
  const draftModel = poll.draft_terms?.model || "the AI";
  // The draft in the form names the model that wrote it (the server's
  // generated_by_name); only without one, the model a new draft would use.
  const draftedBy = response?.generated_by_name || draftModel;
  const draftSource =
    DATA_SOURCE_LABELS[poll.draft_terms?.data_source] ||
    DATA_SOURCE_LABELS.derived;

  // While the LLM draft is generating (async batch, minutes), poll for
  // its completion.
  useEffect(() => {
    if (!drafting) return undefined;
    pollTimer.current = setInterval(async () => {
      try {
        const res = await api.get(`/updates/polls/${poll.id}`);
        const r = res.data.response;
        if (r && r.status !== "drafting") {
          setResponse(r);
          if (r.status === "draft") {
            setText(r.content || "");
            setWriting(true);
          } else if (r.status === "draft_failed") {
            setError(
              "Drafting didn't work this time — you can still write " +
              "your own answer.");
            setWriting(true);
          }
        }
      } catch (e) { /* keep polling */ }
    }, 5000);
    return () => clearInterval(pollTimer.current);
  }, [drafting, poll.id]);

  const requestDraft = async () => {
    setError(null);
    setBusy(true);
    try {
      const res = await api.post(`/updates/polls/${poll.id}/draft`);
      setResponse(res.data.response);
    } catch (e) {
      setError(e.response?.data?.error ||
        "Couldn't start the draft — you can still write your own answer.");
      setWriting(true);
    } finally {
      setBusy(false);
    }
  };

  const send = async () => {
    if (!text.trim()) return;
    setError(null);
    setBusy(true);
    try {
      await api.put(`/updates/polls/${poll.id}/response`,
        { content: text });
      await api.post(`/updates/polls/${poll.id}/send`);
      onDone();
    } catch (e) {
      setError(e.response?.data?.error || "Sending failed — try again?");
    } finally {
      setBusy(false);
    }
  };

  const decline = () => {
    api.post(`/updates/polls/${poll.id}/decline`).catch(() => {});
    onDone();
  };

  return (
    <div style={itemStyle}>
      <div style={dateStyle}>A QUESTION FROM THE DEVELOPER</div>
      <h3 style={eyebrowTitleStyle}>{poll.question}</h3>
      <p style={{ ...mutedNoteStyle, margin: "0.9rem 0 0" }}>
        Answering is optional. If you ask for a draft, {draftModel} will
        read {draftSource} to write one for you to edit — and nothing is
        sent until you press Send.
      </p>

      {drafting && (
        <p style={{ ...mutedNoteStyle, margin: "0.75rem 0 0",
          color: "var(--accent)" }}>
          {draftModel} is drafting an answer in the background — this can
          take a few minutes. You can close this and come back later.
        </p>
      )}

      {error && (
        <p style={{ ...mutedNoteStyle, margin: "0.75rem 0 0",
          color: "var(--error)" }}>
          {error}
        </p>
      )}

      {writing && !drafting && (
        <div>
          {response?.generated_by && response?.content === text && (
            <p style={{ ...mutedNoteStyle, margin: "0.6rem 0 0" }}>
              Drafted by {draftedBy} from {draftSource} — please review
              and edit before sending.
            </p>
          )}
          <textarea
            style={textareaStyle}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Your answer…"
          />
        </div>
      )}

      <div style={buttonRowStyle}>
        <button style={ghostButtonStyle} onClick={decline} disabled={busy}>
          No thanks
        </button>
        <button style={ghostButtonStyle} onClick={onDone} disabled={busy}>
          Later
        </button>
        {!writing && !drafting && (
          <>
            <button
              style={ghostButtonStyle}
              onClick={() => setWriting(true)}
              disabled={busy}
            >
              Write my own
            </button>
            <button
              style={accentButtonStyle}
              onClick={requestDraft}
              disabled={busy}
            >
              Draft with AI
            </button>
          </>
        )}
        {writing && !drafting && (
          <button
            style={{
              ...accentButtonStyle,
              opacity: text.trim() && !busy ? 1 : 0.5,
              cursor: text.trim() && !busy ? "pointer" : "default",
            }}
            onClick={send}
            disabled={!text.trim() || busy}
          >
            Send to developer
          </button>
        )}
      </div>
    </div>
  );
}

// overTerms (A.226): shown before the terms dialog, in its place, so it
// stands over everything the dialog would cover (the navigation bar sits
// above the usual 1000), and its backdrop stays until the dialog takes
// over, also for the moment after the last item is done.
function UpdatesModal({ data, onClose, overTerms = false }) {
  const isMobile = useIsMobile();
  // Real visible height: iOS Safari's `vh` pretends the collapsing
  // toolbars don't exist, so a vh-sized card overflows the screen and
  // swallows its own buttons. innerHeight tracks the actual viewport.
  const [viewHeight, setViewHeight] = useState(
    () => (typeof window !== "undefined" ? window.innerHeight : 800));
  useEffect(() => {
    const onResize = () => setViewHeight(window.innerHeight);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const [changelog, setChangelog] = useState(data.changelog || []);
  const [notifications, setNotifications] = useState(
    data.notifications || []);
  const [polls, setPolls] = useState(data.polls || []);

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  const remaining =
    changelog.length + notifications.length + polls.length;
  useEffect(() => {
    if (remaining === 0) onClose();
  }, [remaining, onClose]);

  const overlay = overTerms ? { ...overlayStyle, zIndex: 10000 } : overlayStyle;
  if (remaining === 0) return overTerms ? <div style={overlay} /> : null;

  const removeFrom = (setter) => (id, key) =>
    setter((items) => items.filter((item) => item[key] !== id));

  // Most users only ever open Loore on a phone: give the card the full
  // (padded) width there, trim the padding, and cap the height BELOW the
  // visible viewport so the dimmed app stays visible above and below —
  // the card must read as an overlay, not a page.
  const responsiveCard = isMobile
    ? {
        ...cardStyle,
        width: "100%",
        maxWidth: "100%",
        padding: "1.4rem 1.15rem",
        maxHeight: `${Math.max(viewHeight - 72, 320)}px`,
      }
    : cardStyle;

  return (
    <div
      style={{
        ...overlay,
        padding: isMobile ? "36px 12px" : "12px",
        boxSizing: "border-box",
      }}
      onClick={onClose}
    >
      <div style={responsiveCard} onClick={(e) => e.stopPropagation()}>
        <h2 style={headerStyle}>While you were away</h2>
        <p style={{ ...mutedNoteStyle, margin: 0 }}>
          What's new in Loore since your last visit.
        </p>

        {notifications.map((n) => (n.type === "circle_share" ? (
          <CircleShareItem
            key={`n-${n.id}`}
            notification={n}
            onDone={() => removeFrom(setNotifications)(n.id, "id")}
            onDoneFrom={(name) => setNotifications((list) => list.filter(
              (x) => !(x.type === "circle_share"
                       && x.actor_username === name)))}
            onCloseModal={onClose}
          />
        ) : (
          <NotificationItem
            key={`n-${n.id}`}
            notification={n}
            onDone={() => removeFrom(setNotifications)(n.id, "id")}
            onCloseModal={onClose}
          />
        )))}

        {polls.map((p) => (
          <PollItem
            key={`p-${p.id}`}
            poll={p}
            onDone={() => removeFrom(setPolls)(p.id, "id")}
          />
        ))}

        {changelog.map((s) => (
          <ChangelogItem
            key={`c-${s.id}`}
            section={s}
            onDone={() => removeFrom(setChangelog)(s.id, "id")}
          />
        ))}
      </div>
    </div>
  );
}

export default UpdatesModal;
