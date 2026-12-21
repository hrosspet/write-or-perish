import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import api from "../api";
import useSubmitShortcut from "../hooks/useSubmitShortcut";
import {
  freePeriodEnded, freePeriodEndedText, freePeriodKeptOpen,
  freePeriodRunning, freePeriodRunningText, freePeriodRunsUntilText,
} from "../utils/freePeriod";
import {
  LEVEL_CHANGES_TEXT, LEVEL_NAMES, LEVEL_NOTES, LOWER_PRICE_AFTER,
  LOWER_PRICE_BEFORE, SUBSCRIPTIONS_NOT_OPEN_TEXT, formatDay, formatPrice,
  freeMonthLine, onWaitingList, paymentsOpen, rememberSubscription,
  subscriptionStatusLine,
} from "../utils/subscription";

// The Subscription section of Settings (#438). Rendered only while the
// server has the Beta's rules on (user.payments_enabled). Checkout and the
// "manage or cancel" page are Stripe's: this section only sends the user
// there and shows what comes back. The iPhone app has no such section
// (it shows the state only, and nothing to buy).
//
// Before the payment provider is live (user.payments_open false; Peter,
// 2026-12-14) the section shows the state and, where a way to pay would
// be, "Subscriptions are not open yet.": no levels, no code field, no
// Stripe page, and no call to the billing routes (they answer 404 then).

const LIVE = ["trialing", "active", "past_due"];

// No checkout carries trial days (Peter, 2026-12-14: "we decided against
// card before the free period"): the free days are the free period, with
// no card, so whoever sees the levels pays at checkout (an alpha tester
// during their free month aside).
export const FIRST_PAYMENT_AT_CHECKOUT_TEXT = "The first payment is due at checkout.";

const RETURN_NOTICES = {
  success: { type: "success", text: "Thank you. Your subscription is starting; this page shows it in a moment." },
  cancelled: { type: "info", text: "Checkout was closed. Nothing was charged." },
};

const labelStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 400,
  fontSize: "0.85rem",
  color: "var(--text-secondary)",
  marginBottom: "4px",
};

const helperStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.78rem",
  color: "var(--text-muted)",
  marginTop: "6px",
  lineHeight: 1.6,
};

const textStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.92rem",
  color: "var(--text-primary)",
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

const levelButtonStyle = (disabled) => ({
  flex: "1 1 220px",
  textAlign: "left",
  padding: "14px 16px",
  borderRadius: "8px",
  border: "1px solid var(--border)",
  background: "var(--bg-card)",
  cursor: disabled ? "default" : "pointer",
  opacity: disabled ? 0.5 : 1,
  color: "var(--text-primary)",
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
  fontSize: "0.95rem",
  boxSizing: "border-box",
  minWidth: 0,
};

const noticeColor = {
  success: "var(--accent)",
  info: "var(--text-secondary)",
  error: "var(--error, #c0392b)",
};

// underLevels: a sentence shown directly under the list of levels, in the
// helper style (the subscribe page passes what every level includes;
// Settings passes nothing).
export default function SubscriptionSection({ user, setUser, underLevels }) {
  if (onWaitingList(user)) return <WaitingListSection user={user} />;
  if (!paymentsOpen(user)) return <SubscriptionsNotOpen user={user} />;
  return <OpenSubscriptionSection user={user} setUser={setUser} underLevels={underLevels} />;
}

// An alpha account on the Beta's waiting list (A.225): the server's text,
// and nothing to choose or buy, payments open or not (it comes in by an
// invitation; the server refuses its checkout).
export function WaitingListSection({ user }) {
  const text = (user.subscription && user.subscription.waiting_list_message) || null;
  return (
    <div id="subscription" style={{ marginBottom: "1.25rem", scrollMarginTop: "72px" }}>
      <div style={labelStyle}>Subscription</div>
      {text && <div style={textStyle}>{text}</div>}
    </div>
  );
}

// Before the payment provider is live: the state, and no way to pay.
export function SubscriptionsNotOpen({ user }) {
  const sub = user.subscription || {};
  const live = LIVE.includes(sub.status);
  const statusLine = subscriptionStatusLine(sub);
  let lead = null;
  if (live) {
    lead = statusLine;
  } else if (sub.alpha_tester && sub.free_month_upcoming) {
    lead = freeMonthLine(sub, null);
  } else if (sub.plan_set_by_hand && freePeriodRunning(user)) {
    lead = freePeriodRunsUntilText(user.free_period);
  } else if (sub.plan_set_by_hand && !freePeriodKeptOpen(user)) {
    // A plan set by hand: nothing to pay, as with payments on.
    return (
      <div id="subscription" style={{ marginBottom: "1.25rem", scrollMarginTop: "72px" }}>
        <div style={labelStyle}>Subscription</div>
        <div style={textStyle}>
          Your account has the paid features already ({user.plan}). There is nothing to pay.
        </div>
      </div>
    );
  } else if (sub.alpha_tester) {
    lead = freeMonthLine(sub, null);
  } else if (!sub.plan_set_by_hand) {
    lead = statusLine;
  }
  // An alpha tester's month kept open (A.225): its sentence says that
  // subscriptions are not open yet already.
  const keptOpen = !live && sub.alpha_tester && sub.free_month_kept_open;
  return (
    <div id="subscription" style={{ marginBottom: "1.25rem", scrollMarginTop: "72px" }}>
      <div style={labelStyle}>Subscription</div>
      {lead && <div style={{ ...textStyle, marginBottom: keptOpen ? 0 : "6px" }}>{lead}</div>}
      {!keptOpen && <div style={textStyle}>{SUBSCRIPTIONS_NOT_OPEN_TEXT}</div>}
    </div>
  );
}

function OpenSubscriptionSection({ user, setUser, underLevels }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(() => {
    const kind = new URLSearchParams(location.search).get("subscription");
    return RETURN_NOTICES[kind] || null;
  });
  const [code, setCode] = useState("");
  const codeRef = useRef(null);

  const applyState = useCallback((data) => {
    setState(data);
    if (data && data.subscription) {
      setUser((prev) => {
        if (!prev) return prev;
        const next = { ...prev, subscription: data.subscription };
        rememberSubscription(next);
        return next;
      });
    }
  }, [setUser]);

  // Load the state; back from Checkout, read the subscription from Stripe
  // at once instead of waiting for the webhook, then drop the query.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const sessionId = params.get("session_id");
    const kind = params.get("subscription");
    let cancelled = false;
    const load = kind === "success"
      ? api.post("/billing/sync", sessionId ? { session_id: sessionId } : {})
      : api.get("/billing");
    load
      .then((res) => { if (!cancelled) applyState(res.data); })
      .catch(() => {
        if (cancelled) return;
        api.get("/billing").then((res) => applyState(res.data)).catch(() => {
          setNotice({ type: "error", text: "Could not load your subscription." });
        });
      });
    if (kind) {
      navigate({ pathname: location.pathname, hash: location.hash }, { replace: true });
    }
    return () => { cancelled = true; };
    // Once per visit: the query is dropped right away.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const goTo = async (path, body) => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.post(path, body);
      if (res.data && res.data.url) {
        window.location.assign(res.data.url);
        return;
      }
      setBusy(false);
    } catch (e) {
      setBusy(false);
      setNotice({
        type: "error",
        text: (e.response && e.response.data && e.response.data.message)
          || "Something went wrong. Please try again.",
      });
    }
  };

  const subscribe = (level) => goTo("/billing/checkout", { level });
  const applyCode = () => {
    if (!code.trim() || busy) return;
    goTo("/billing/checkout", { code: code.trim() });
  };
  const manage = () => goTo("/billing/portal", {});

  useSubmitShortcut(codeRef, applyCode, !busy && !!code.trim());

  const sub = (state && state.subscription) || user.subscription || {};
  const live = LIVE.includes(sub.status);
  const statusLine = subscriptionStatusLine(sub);
  const levels = (state && state.levels) || [];
  const contact = (state && state.contact_email) || "info@loore.org";
  // The alpha free month (#438): the discounted level is offered without
  // a code, and the free month takes the trial's place.
  const alpha = !!sub.alpha_tester;
  const reduced = levels.find((l) => l.level === "discounted");
  const freeLine = alpha
    ? freeMonthLine(sub, reduced && formatPrice(reduced.amount_cents, reduced.currency))
    : null;
  const freeUntil = formatDay(sub.free_month_until);

  return (
    <div id="subscription" style={{ marginBottom: "1.25rem", scrollMarginTop: "72px" }}>
      <div style={labelStyle}>Subscription</div>
      {notice && (
        <div role="status" style={{ ...helperStyle, color: noticeColor[notice.type], marginTop: 0, marginBottom: "8px" }}>
          {notice.text}
        </div>
      )}

      {/* A live subscription shows first, also on a plan set by hand:
          it renews until it is cancelled. */}
      {live ? (
        <>
          {sub.plan_set_by_hand && (
            <div style={{ ...textStyle, marginBottom: "6px" }}>
              Your account has the paid features already ({user.plan}), so this subscription is not needed for them.
            </div>
          )}
          <div style={textStyle}>{statusLine}</div>
          <div style={{ marginTop: "10px" }}>
            <button type="button" onClick={manage} disabled={busy} style={buttonStyle(busy)}>
              {sub.status === "past_due" ? "Update card or cancel" : "Manage or cancel"}
            </button>
          </div>
          <div style={helperStyle}>
            {`Switch between Standard and Supporter, change your card, see invoices or cancel on Stripe's page. ${LEVEL_CHANGES_TEXT}`}
          </div>
        </>
      ) : alpha && sub.free_month_upcoming ? (
        // An alpha tester before the free month (#438): nothing changes
        // until it starts, and nothing can be bought before then.
        <div style={textStyle}>{freeLine}</div>
      ) : sub.plan_set_by_hand && freePeriodRunning(user) ? (
        // First letters (#849): the free days run; no card before or
        // during them (D5).
        <div style={textStyle}>{freePeriodRunningText(user.free_period)}</div>
      ) : sub.plan_set_by_hand ? (
        <div style={textStyle}>
          Your account has the paid features already ({user.plan}). There is nothing to pay.
        </div>
      ) : (
        <>
          {alpha ? (
            <>
              {/* An alpha tester: the free month, then the price without
                  a code. No card until they subscribe. */}
              <div style={{ ...textStyle, marginBottom: "8px" }}>{freeLine}</div>
              <div style={{ ...textStyle, color: "var(--text-secondary)", marginBottom: "10px" }}>
                {sub.free_month_active
                  ? `If you subscribe now, the first payment is on ${freeUntil}, when your free month ends. Until then nothing is charged.`
                  : "The first payment is due at checkout."}
              </div>
            </>
          ) : (
            <>
              {statusLine && <div style={{ ...textStyle, marginBottom: "8px" }}>{statusLine}</div>}
              <div style={{ ...textStyle, color: "var(--text-secondary)", marginBottom: "10px" }}>
                {sub.state === "none" && freePeriodEnded(user)
                  ? freePeriodEndedText(user.free_period)
                  : sub.state === "none"
                    ? FIRST_PAYMENT_AT_CHECKOUT_TEXT
                    : "Subscribe to keep AI replies, Voice mode and profile updates."}
              </div>
            </>
          )}
          <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
            {levels.map((l) => (
              <button
                key={l.level}
                type="button"
                onClick={() => subscribe(l.level)}
                disabled={busy}
                style={levelButtonStyle(busy)}
              >
                <span style={{ display: "block", fontFamily: "var(--serif)", fontSize: "1.1rem", fontWeight: 400 }}>
                  {LEVEL_NAMES[l.level] || l.level}
                </span>
                <span style={{ display: "block", fontFamily: "var(--sans)", fontSize: "0.9rem", fontWeight: 300, color: "var(--accent)", margin: "2px 0 6px" }}>
                  {formatPrice(l.amount_cents, l.currency)} a month, plus tax where it applies
                </span>
                <span style={{ display: "block", fontFamily: "var(--sans)", fontSize: "0.78rem", fontWeight: 300, color: "var(--text-muted)", lineHeight: 1.5 }}>
                  {LEVEL_NOTES[l.level]}
                </span>
              </button>
            ))}
          </div>
          {underLevels && (
            <div style={helperStyle} data-testid="levels-include">{underLevels}</div>
          )}
          {!alpha && (
          <>
          <div style={helperStyle}>
            {`${LOWER_PRICE_BEFORE}${contact}${LOWER_PRICE_AFTER}`}
          </div>
          <form
            onSubmit={(e) => { e.preventDefault(); applyCode(); }}
            style={{ display: "flex", gap: "8px", marginTop: "8px" }}
          >
            <input
              ref={codeRef}
              type="text"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="Code"
              aria-label="Code"
              autoComplete="off"
              style={inputStyle}
            />
            <button type="submit" disabled={busy || !code.trim()} style={buttonStyle(busy || !code.trim())}>
              Use code
            </button>
          </form>
          </>
          )}
        </>
      )}
    </div>
  );
}
