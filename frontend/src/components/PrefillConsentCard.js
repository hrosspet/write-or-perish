import React, { useState } from "react";
import { useUser } from "../contexts/UserContext";
import api from "../api";
import {
  PREFILL_HEADING, PREFILL_LATER, PREFILL_NOT_NOW, PREFILL_YES, prefillAsks,
  prefillQuestionBody, tweetSeedNoted,
} from "../utils/tweetSeed";
import StartingPointProgress from "./StartingPointProgress";

/**
 * "Your public tweets are in the Community Archive" (A.202; Peter, 14
 * December 2026: "say directly that they have their public tweets on CA and
 * whether Loore should be prefilled with them"). Asked only when Loore
 * knows what it has for the person's X account (the server's
 * `prefill_offer`: a bundle the lab drafted, with a profile and perhaps
 * intentions, or the tweets alone in the Community Archive); never when it
 * found nothing.
 *
 * Design rules (decided 2026-08-27, kept):
 *  - Two equal-weight buttons, nothing preselected. "Not now" is a real
 *    answer and is stored — it is NOT the same as dismissing.
 *  - On the waiting-list, subscribe and welcome pages it never blocks: the
 *    card is one element on a page the person can leave; the answer rests
 *    on the Account page, where it can be changed both ways. In the
 *    no-invitation flow (FirstReflectionPage, `onAnswered`) it is the step
 *    before the first question.
 *
 * After a Yes the card follows what comes in ("Preparing your starting
 * point…", StartingPointProgress); with `onDone` the caller decides what
 * follows the wait.
 */
export default function PrefillConsentCard({ style, delayHint, onAnswered, onDone }) {
  const { user, setUser } = useUser();
  const [busy, setBusy] = useState(null); // "yes" | "no" | null
  const [error, setError] = useState("");
  const [answered, setAnswered] = useState(null);

  // After a Yes the server brings the material in; while it looks or
  // loads, the card follows it (also after a reload).
  const sp = user && user.starting_point;
  if (sp && (sp.status === "checking" || sp.status === "preparing")) {
    return (
      <StartingPointProgress
        initial={sp.status}
        kind={sp.kind}
        asked
        onDone={onDone}
        style={style}
      />
    );
  }

  // Gate on the server state — except right after "Not now", when the
  // card still owes the person a confirmation line.
  if (!answered && !prefillAsks(user)) return null;

  const answer = async (value) => {
    setBusy(value);
    setError("");
    try {
      const res = await api.put("/dashboard/user", { prefill_consent: value });
      setUser(res.data.user);
      setAnswered(value);
      if (onAnswered) onAnswered(value);
    } catch (err) {
      console.error(err);
      setError("Couldn't save your answer. Please try again.");
    } finally {
      setBusy(null);
    }
  };

  const btn = (extra) => ({
    flex: 1,
    padding: "11px 18px",
    borderRadius: 6,
    fontFamily: "var(--sans)",
    fontSize: "0.9rem",
    fontWeight: 400,
    letterSpacing: "0.03em",
    cursor: busy ? "not-allowed" : "pointer",
    opacity: busy ? 0.6 : 1,
    background: "transparent",
    transition: "all 0.3s ease",
    ...extra,
  });

  const noted = answered ? tweetSeedNoted(user, answered) : null;
  if (answered && !noted) return null;
  // In the no-invitation flow the card is the page's step, with no label.
  const eyebrow = onAnswered ? null : (delayHint || "While you wait");

  return (
    <div style={{
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: 12, padding: "2rem 2.2rem", maxWidth: 460,
      textAlign: "left", ...style,
    }}>
      {eyebrow && (
        <div style={{
          fontFamily: "var(--sans)", fontSize: "0.7rem", letterSpacing: "0.15em",
          textTransform: "uppercase", color: "var(--accent)", opacity: 0.7,
          marginBottom: "1rem",
        }}>{eyebrow}</div>
      )}

      {noted ? (
        <p style={{
          fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
          lineHeight: 1.7, color: "var(--text-secondary)",
        }}>
          {noted}
        </p>
      ) : (
        <>
          <h2 style={{
            fontFamily: "var(--serif)", fontWeight: 300,
            fontSize: "1.35rem", lineHeight: 1.35,
            color: "var(--text-primary)", margin: "0 0 0.8rem",
          }}>
            {PREFILL_HEADING}
          </h2>
          <p style={{
            fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
            lineHeight: 1.7, color: "var(--text-secondary)", marginBottom: "1.4rem",
          }}>
            {prefillQuestionBody(user.prefill_offer)}
          </p>
          <div style={{ display: "flex", gap: "0.7rem" }}>
            <button
              type="button"
              disabled={!!busy}
              onClick={() => answer("yes")}
              style={btn({ border: "1px solid var(--accent)", color: "var(--accent)" })}
            >
              {busy === "yes" ? "Saving…" : PREFILL_YES}
            </button>
            <button
              type="button"
              disabled={!!busy}
              onClick={() => answer("no")}
              style={btn({ border: "1px solid var(--border)", color: "var(--text-secondary)" })}
            >
              {busy === "no" ? "Saving…" : PREFILL_NOT_NOW}
            </button>
          </div>
          {error && (
            <div style={{ color: "var(--error)", marginTop: "0.8rem", fontSize: "0.85rem" }}>{error}</div>
          )}
          <p style={{
            fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.78rem",
            color: "var(--text-muted)", marginTop: "1rem", marginBottom: 0,
          }}>
            {PREFILL_LATER}
          </p>
        </>
      )}
    </div>
  );
}
