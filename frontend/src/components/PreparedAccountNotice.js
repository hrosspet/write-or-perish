import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import api from "../api";
import { useUser } from "../contexts/UserContext";
import {
  PREPARED_NOTICE_DISMISS, PREPARED_NOTICE_LINK, preparedNoticeText,
} from "../utils/tweetSeed";

/**
 * "Loore started your account from your public tweets…" (Peter, 15
 * December 2026: "yes pls" to "one sentence shown once to such a person,
 * saying that Loore started their account from their public tweets and that
 * they can remove them on the Account page"). Home shows it to an account
 * Loore prepared ahead of its owner, whose owner got no letter (an invited
 * person "was already told in the invitation letter"), once, as it shows
 * the empty-account notice: the server's `prepared_account_notice` says
 * whether, and what Loore drafted, which picks the sentence; the server is
 * told when it is shown, this browser keeps the same mark, and "Got it"
 * closes it. "Account" opens the Account page, where "Delete all my
 * content" is. The two notices never come together: this one needs
 * pre-filled entries, the other no entries at all.
 */
const SEEN_KEY = "loore:prepared-notice-seen";

function seenHere(userId) {
  try {
    return window.localStorage.getItem(SEEN_KEY) === String(userId);
  } catch (e) {
    return false;
  }
}

export default function PreparedAccountNotice() {
  const { user, setUser } = useUser();
  // Decided when Home opens: the server stops saying so once it is shown,
  // and the note stays until the person leaves Home or closes it.
  const [notice, setNotice] = useState(() => {
    const n = user && user.prepared_account_notice;
    return n && !seenHere(user.id) ? n : null;
  });
  const told = useRef(false);

  useEffect(() => {
    if (!notice || told.current) return;
    told.current = true;
    try {
      window.localStorage.setItem(SEEN_KEY, String(user && user.id));
    } catch (e) {
      // No storage here: the server's record still holds it.
    }
    // Not recorded (offline): this browser's mark holds.
    Promise.resolve(api.post("/dashboard/prepared-notice")).then((res) => {
      const fresh = res && res.data && res.data.user;
      if (fresh && setUser) setUser(fresh);
    }).catch(() => {});
  }, [notice, user, setUser]);

  if (!notice) return null;
  return (
    <div role="note" data-testid="prepared-account-notice" style={{
      maxWidth: 560, width: "100%", boxSizing: "border-box",
      margin: "0 auto 28px", padding: "1rem 1.2rem",
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: 10, textAlign: "left",
    }}>
      <p style={{
        fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
        lineHeight: 1.6, color: "var(--text-secondary)", margin: "0 0 0.7rem",
      }}>
        {preparedNoticeText(notice)}
      </p>
      <div style={{ display: "flex", gap: "1.4rem", alignItems: "center" }}>
        <Link to="/account" style={{
          fontFamily: "var(--sans)", fontSize: "0.88rem", color: "var(--accent)",
        }}>
          {PREPARED_NOTICE_LINK}
        </Link>
        <button type="button" onClick={() => setNotice(null)} style={{
          background: "transparent", border: "none", padding: 0,
          fontFamily: "var(--sans)", fontSize: "0.88rem",
          color: "var(--text-muted)", cursor: "pointer",
        }}>
          {PREPARED_NOTICE_DISMISS}
        </button>
      </div>
    </div>
  );
}
