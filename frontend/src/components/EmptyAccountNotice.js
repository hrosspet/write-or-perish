import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import api from "../api";
import { useUser } from "../contexts/UserContext";
import { EMPTY_NOTICE, EMPTY_NOTICE_LINK } from "../utils/tweetSeed";

/**
 * "Your Loore is new and empty." (A.202; Peter, 14 December 2026: "We
 * should just inform them that their account is fresh new and invite them
 * to import their ChatGPT / Claude archives, twitter archives, etc.").
 * Home shows it to an account let in with no entries at all (the server's
 * `empty_account_notice`: nothing written, nothing imported, nothing
 * being brought in), once: the server is told when it is shown, and the
 * person can close it. The link opens the Import page.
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
  // Decided when Home opens: the server stops saying so once it is shown.
  // While the user this page holds says the account is empty, it is read
  // again first (null meanwhile): it may be older than an entry written
  // since (an answer to the first question, a reply, a Voice turn), and the
  // server's "no entries" is the one that holds now (review of PR 920). A
  // read that fails keeps what the page had.
  const [open, setOpen] = useState(() => (
    user && user.empty_account_notice && !seenHere(user.id) ? null : false));
  const told = useRef(false);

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
    if (open !== true || told.current) return;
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
  }, [open, user, setUser]);

  if (open !== true) return null;
  return (
    <div role="note" data-testid="empty-account-notice" style={{
      position: "relative", maxWidth: 560, width: "100%", boxSizing: "border-box",
      margin: "0 auto 28px", padding: "1rem 2.6rem 1rem 1.2rem",
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: 10, textAlign: "left",
    }}>
      <p style={{
        fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
        lineHeight: 1.6, color: "var(--text-secondary)", margin: 0,
      }}>
        {EMPTY_NOTICE}{" "}
        <Link to="/import" style={{ color: "var(--accent)" }}>{EMPTY_NOTICE_LINK}</Link>
      </p>
      <button type="button" aria-label="Close" onClick={() => setOpen(false)} style={{
        position: "absolute", top: 8, right: 10, background: "transparent",
        border: "none", color: "var(--text-muted)", cursor: "pointer",
        fontSize: "1.1rem", lineHeight: 1, padding: 4,
      }}>
        ×
      </button>
    </div>
  );
}
