import React, { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import api from "../api";
import { useUser } from "../contexts/UserContext";
import { useTheme } from "../contexts/ThemeContext";
import { useAppDialogOpen } from "../contexts/AppDialogContext";
import {
  EMPTY_NOTICE_BODY, EMPTY_NOTICE_LINK, EMPTY_NOTICE_NOT_NOW, EMPTY_NOTICE_TITLE,
} from "../utils/tweetSeed";
import {
  FOCUSABLE, buttonsStyle, cardStyle, notNowStyle, overlayStyle, startStyle,
  textStyle, titleStyle,
} from "./FreePeriodDialog";

/**
 * "Your Loore is new and empty." (A.202; Peter, 14 December 2026: "We
 * should just inform them that their account is fresh new and invite them
 * to import their ChatGPT / Claude archives, twitter archives, etc.").
 * Home shows it to an account let in with no entries at all (the server's
 * `empty_account_notice`: nothing written, nothing imported, nothing
 * being brought in), once: the server is told when it is shown.
 *
 * A dialog since 17 December 2026 (Peter: "the card's text is good, but it
 * should be a modal, instead"), with the look of the free period's dialog:
 * the card's first sentence as its title, the rest as its text, "Import"
 * (the Import page) and "Not now". Escape and a click beside the card are
 * "Not now". While another dialog of the app is open (the terms, the
 * updates, …: AppDialogContext) it waits, and the server is told only once
 * it is on screen.
 */
// Shown once in this browser too (as the free period's notice keeps its
// dismissal), so a visit before the server's answer is read again does
// not bring it back.
const SEEN_KEY = "loore:empty-notice-seen";

function seenHere(userId) {
  try {
    return window.localStorage.getItem(SEEN_KEY) === String(userId);
  } catch (e) {
    return false;
  }
}

export default function EmptyAccountNotice() {
  const { user, setUser } = useUser();
  const otherDialog = useAppDialogOpen();
  // Not over the Home a person lands on right after starting their free
  // days (utils/freePeriod AFTER_START): that one asks them their first
  // question. The next time they open Home, if they still have no entries.
  const { state } = useLocation();
  const afterStart = !!(state && state.afterStart);
  // Decided when Home opens: the server stops saying so once it is shown.
  // While the user this page holds says the account is empty, it is read
  // again first (null meanwhile): it may be older than an entry written
  // since (an answer to the first question, a reply, a Voice turn), and the
  // server's "no entries" is the one that holds now (review of PR 920). A
  // read that fails keeps what the page had.
  const [open, setOpen] = useState(() => (
    user && user.empty_account_notice && !afterStart && !seenHere(user.id)
      ? null : false));
  const told = useRef(false);
  const shown = open === true && !otherDialog;

  useEffect(() => {
    if (open !== null) return undefined;
    let cancelled = false;
    const id = user && user.id;
    Promise.resolve(api.get("/dashboard", { params: { profile: 0 } }))
      .then((res) => (res && res.data && res.data.user) || null)
      .catch(() => null)
      .then((fresh) => {
        if (cancelled) return;
        const current = fresh || user;
        // Decided first, so the user replaced next does not read it again.
        setOpen(!!(current && current.id === id && current.empty_account_notice
          && !seenHere(id)));
        if (fresh && setUser) setUser(fresh);
      });
    return () => { cancelled = true; };
  }, [open, user, setUser]);

  useEffect(() => {
    if (!shown || told.current) return;
    told.current = true;
    try {
      window.localStorage.setItem(SEEN_KEY, String(user && user.id));
    } catch (e) {
      // No storage here: the server's record still holds it.
    }
    // The user the server answers no longer has the notice, so Home does
    // not show it again; not recorded (offline): the browser's mark holds.
    Promise.resolve(api.post("/dashboard/empty-notice")).then((res) => {
      const fresh = res && res.data && res.data.user;
      if (fresh && setUser) setUser(fresh);
    }).catch(() => {});
  }, [shown, user, setUser]);

  if (!shown) return null;
  return <EmptyAccountDialog onClose={() => setOpen(false)} />;
}

// The dialog itself: the free period's look (FreePeriodDialog's styles and
// fade), its focus on the first button, Tab kept inside the card.
function EmptyAccountDialog({ onClose }) {
  const { theme } = useTheme();
  const cardRef = useRef(null);
  const importRef = useRef(null);

  useEffect(() => {
    const before = document.activeElement;
    if (importRef.current) importRef.current.focus();
    return () => {
      if (before && typeof before.focus === "function" && document.contains(before)) {
        try { before.focus(); } catch (e) { /* gone */ }
      }
    };
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== "Tab" || !cardRef.current) return;
      const items = Array.from(cardRef.current.querySelectorAll(FOCUSABLE));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      } else if (!cardRef.current.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="loore-empty-notice-veil"
      style={overlayStyle(theme === "light")}
      onClick={onClose}
      data-testid="empty-account-notice-veil"
    >
      <div
        ref={cardRef}
        className="loore-empty-notice-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="empty-notice-title"
        aria-describedby="empty-notice-text"
        data-testid="empty-account-notice"
        style={cardStyle}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="empty-notice-title" style={titleStyle}>{EMPTY_NOTICE_TITLE}</h2>
        <p id="empty-notice-text" style={{ ...textStyle, margin: 0 }}>{EMPTY_NOTICE_BODY}</p>
        <div style={buttonsStyle}>
          <Link
            ref={importRef}
            to="/import"
            onClick={onClose}
            style={{
              ...startStyle, boxSizing: "border-box", textDecoration: "none",
              display: "flex", alignItems: "center", justifyContent: "center",
            }}
          >
            {EMPTY_NOTICE_LINK}
          </Link>
          <button type="button" style={notNowStyle} onClick={onClose}>
            {EMPTY_NOTICE_NOT_NOW}
          </button>
        </div>
      </div>
    </div>
  );
}
