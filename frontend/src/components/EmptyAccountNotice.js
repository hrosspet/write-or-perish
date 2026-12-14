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
export default function EmptyAccountNotice() {
  const { user } = useUser();
  // Decided when Home opens: the server stops saying so once it is shown.
  const [open, setOpen] = useState(() => !!(user && user.empty_account_notice));
  const told = useRef(false);

  useEffect(() => {
    if (!open || told.current) return;
    told.current = true;
    // Not recorded (offline): shown again at the next visit, which is
    // harmless.
    Promise.resolve(api.post("/dashboard/empty-notice")).catch(() => {});
  }, [open]);

  if (!open) return null;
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
