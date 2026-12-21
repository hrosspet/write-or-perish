import React, { useEffect, useState } from "react";
import api from "../api";
import { formatDay } from "../utils/subscription";
import { formatMonthDay } from "../utils/date";

// The invite on the Account page (#439). It sits here and nowhere else: no
// reminders, no counts, no names (Peter, 2026-10-02/09). One personal
// invite a month (Peter, 2026-11-13: "one invite a month, no accumulation
// of invites"): it is made for one person, by X handle or email address,
// and its link works for that person's sign-up only. The open invite shows
// with its link, Copy and Withdraw; nothing lists past ones.

const labelStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 400,
  fontSize: "0.85rem",
  color: "var(--text-secondary)",
  marginBottom: "4px",
};

const textStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.92rem",
  color: "var(--text-primary)",
  lineHeight: 1.6,
};

const helperStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.78rem",
  color: "var(--text-muted)",
  marginTop: "6px",
  lineHeight: 1.6,
};

const buttonStyle = (disabled) => ({
  padding: "8px 16px",
  borderRadius: "6px",
  border: "1px solid var(--accent)",
  background: "none",
  color: "var(--accent)",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.85rem",
  whiteSpace: "nowrap",
  cursor: disabled ? "default" : "pointer",
  opacity: disabled ? 0.4 : 1,
});

const inputStyle = {
  flex: 1,
  padding: "10px 12px",
  borderRadius: "6px",
  border: "1px solid var(--border)",
  backgroundColor: "var(--bg-input)",
  color: "var(--text-primary)",
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.9rem",
  boxSizing: "border-box",
  minWidth: 0,
};

// What a free week does for this account now (REFERRAL_REWARD "week"; the
// server's week_effect): a subscription or a card trial; a payment that is
// not through yet; a subscription set to end; a free period; nothing
// running.
const WEEK_EFFECTS = {
  payment: " Your next payment moves one week later.",
  payment_due: " Your week is added once your current payment goes through.",
  cancelling: " Your week is kept and added if you continue your subscription or subscribe again.",
  free_period: " Your free period gets one week longer.",
  kept: " Your week is kept and added when you subscribe.",
};

// While the server lets nobody without a letter in at sign-up
// (UNINVITED_FREE_PERIOD off; Peter, 2026-12-14), the invite's friend
// waits too; the server says so (friend_waits).
export const FRIEND_WAITS_TEXT = "For now, a friend who signs up joins the waiting list.";

// "December 1": the day the next month's invite comes (UTC).
function dayAndMonth(isoDay) {
  return formatMonthDay(`${isoDay}T00:00:00Z`, { fallback: isoDay, timeZone: "UTC" });
}

export default function InviteSection() {
  const [state, setState] = useState(null);
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    api.get("/referrals/invite")
      .then((res) => { if (alive) setState(res.data); })
      .catch(() => { if (alive) setError("Could not load your invite. Please try again."); });
    return () => { alive = false; };
  }, []);

  const make = async (e) => {
    e.preventDefault();
    if (!to.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.post("/referrals/invite", { to: to.trim() });
      setState(res.data);
      setTo("");
      setCopied(false);
    } catch (ex) {
      setError(ex.response?.data?.error || "Could not make the invite. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const withdraw = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.delete("/referrals/invite");
      setState(res.data);
    } catch (ex) {
      setError("Could not withdraw the invite. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const copy = async (url) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch (ex) {
      setCopied(false);
    }
  };

  // Only whether a credit is on offer; the amount is named on no page but
  // the pricing page (Peter, 2026-12-13), and that page does not state it.
  // Under REFERRAL_REWARD "week" the free week is time, not money (the
  // owner, 2026-12-13), and the page says what it does for this account now
  // (the server's week_effect).
  const weekly = !!(state && state.reward === "week");
  const hasCredit = !weekly && !!(state && state.credit);
  const weekEffect = weekly ? WEEK_EFFECTS[state.week_effect] || "" : "";
  const invite = state && state.invite;
  const who = invite ? (invite.kind === "x" ? `@${invite.to}` : invite.to) : null;

  return (
    <div id="invite" style={{ marginBottom: "1.25rem", scrollMarginTop: "72px" }}>
      <div style={labelStyle}>Invite a friend</div>
      <div style={textStyle}>
        You can invite one person a month: someone you think Loore is right for.
        {weekly ? ` When they make their first payment, you both get a free week.${weekEffect}` : ""}
        {hasCredit ? " When they make their first payment, you both get a free week." : ""}
      </div>
      {state && state.friend_waits && (
        <div style={textStyle}>{FRIEND_WAITS_TEXT}</div>
      )}
      {invite ? (
        <>
          <div style={{ ...textStyle, marginTop: "10px" }}>
            {`Your invite for ${who} works until ${formatDay(invite.expires_at)}. Send them this link:`}
          </div>
          <div style={{ display: "flex", gap: "8px", marginTop: "6px" }}>
            <input
              type="text"
              readOnly
              value={invite.url}
              aria-label="Your invite link"
              onFocus={(e) => e.target.select()}
              style={inputStyle}
            />
            <button type="button" onClick={() => copy(invite.url)} style={buttonStyle(false)}>
              {copied ? "Copied" : "Copy"}
            </button>
            <button type="button" onClick={withdraw} disabled={busy} style={buttonStyle(busy)}>
              Withdraw
            </button>
          </div>
          <div style={helperStyle}>
            The link works only for them, when they sign up with that {invite.kind === "x" ? "X account" : "email address"}. Withdraw it to invite someone else instead.
          </div>
        </>
      ) : state && state.next_invite_on ? (
        <div style={{ ...textStyle, marginTop: "10px" }}>
          {`You've used this month's invite. A new one is available on ${dayAndMonth(state.next_invite_on)}.`}
        </div>
      ) : state && state.can_invite ? (
        <form onSubmit={make} style={{ display: "flex", gap: "8px", marginTop: "10px" }}>
          <input
            type="text"
            value={to}
            onChange={(e) => setTo(e.target.value)}
            placeholder="@handle or name@example.com"
            aria-label="Your friend's X handle or email address"
            autoComplete="off"
            style={inputStyle}
          />
          <button type="submit" disabled={busy || !to.trim()} style={buttonStyle(busy || !to.trim())}>
            Make invite
          </button>
        </form>
      ) : state ? (
        <div style={helperStyle}>Invites open once your account is active.</div>
      ) : null}
      {error && <div role="status" style={{ ...helperStyle, color: "var(--error, #c0392b)" }}>{error}</div>}
      <div style={helperStyle}>
        Your friend signs up as anyone does. You'll get a note when the free week arrives.
      </div>
    </div>
  );
}
