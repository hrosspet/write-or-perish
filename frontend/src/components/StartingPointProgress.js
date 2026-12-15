import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useUser } from "../contexts/UserContext";
import api from "../api";
import { PROFILE_LATER, prefillRefusedText } from "../utils/tweetSeed";

// How often the screen asks whether the starting point is ready.
export const STARTING_POINT_POLL_MS = 3000;

/**
 * "Preparing your starting point…" (#698, A.202). After a Yes the server
 * brings in, in the background, the material Loore has for the person's
 * X account: a bundle the lab prepared (their public tweets and the
 * profile drafted from them; kind "bundle"), or their tweets from the
 * Community Archive (kind "tweets"; the profile is drafted after):
 *  - "checking": it is still looking; shown as "preparing" when the Yes
 *    answered the question (`asked`: Loore knew it had material), else
 *    the card shows `noted` or nothing (the Account page's select);
 *  - "preparing": it is loading;
 *  - "ready": loaded; the person is let in and taken to their profile;
 *  - "failed": the load stopped; the card says so;
 *  - nothing: there was none; `noted` stays, or what the server says
 *    (`prefill_refused`).
 * With `onDone` (the no-invitation flow), the wait ends when it is ready,
 * failed, refused, gone, or when the server says the person has waited
 * long enough (`waited_out`): the user is read again and `onDone(point)`
 * decides what follows, instead of the profile.
 * Shown again after a reload while it runs (user.starting_point).
 */
export default function StartingPointProgress({
  initial, kind: initialKind, noted, style, asked, onDone,
}) {
  const { setUser } = useUser();
  const navigate = useNavigate();
  const [status, setStatus] = useState(initial || "checking");
  const [kind, setKind] = useState(initialKind || null);
  const [point, setPoint] = useState(null);
  const [refused, setRefused] = useState(null);
  const done = useRef(false);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      if (done.current) return;
      try {
        const res = await api.get("/dashboard/starting-point");
        if (cancelled) return;
        const sp = res.data.starting_point || null;
        const next = (sp && sp.status) || "none";
        if (sp && sp.kind) setKind(sp.kind);
        setPoint(sp);
        if (onDoneRef.current) {
          const waiting = (next === "checking" || next === "preparing")
            && !(sp && sp.waited_out);
          if (!waiting) {
            done.current = true;
            const me = await api.get("/dashboard", { params: { profile: 0 } });
            if (cancelled) return;
            setUser(me.data.user);
            onDoneRef.current(sp);
            return;
          }
          setStatus(next);
          return;
        }
        // The profile opens when it came with the material (a bundle); the
        // tweets alone have no profile yet: the card says when it comes.
        if (next === "ready" && res.data.approved && !(sp && sp.kind === "tweets")) {
          done.current = true;
          const me = await api.get("/dashboard", { params: { profile: 0 } });
          if (cancelled) return;
          setUser(me.data.user);
          navigate("/profile");
          return;
        }
        if (next === "failed" || next === "none" || next === "ready") {
          done.current = true;
        }
        if (next === "none") setRefused(res.data.prefill_refused || null);
        setStatus(next);
      } catch (err) {
        // A missed poll is retried on the next tick.
        console.warn("Starting point check failed:", err);
      }
    };
    const timer = setInterval(tick, STARTING_POINT_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [navigate, setUser]);

  const card = {
    background: "var(--bg-card)", border: "1px solid var(--border)",
    borderRadius: 12, padding: "2rem 2.2rem", maxWidth: 460,
    textAlign: "left", ...style,
  };
  const body = {
    fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
    lineHeight: 1.7, color: "var(--text-secondary)", margin: 0,
  };

  const refusedText = prefillRefusedText(refused);
  if (status === "none" && refusedText) {
    return (
      <div role="status" aria-live="polite" style={card}>
        <p style={body}>{refusedText}</p>
      </div>
    );
  }

  if ((status === "checking" && !asked) || status === "none") {
    if (!noted) return null;
    return (
      <div role="status" aria-live="polite" style={card}>
        <p style={body}>{noted}</p>
      </div>
    );
  }

  const tweets = kind === "tweets";
  const title = {
    failed: "Your starting point isn't ready yet.",
    ready: "Your starting point is ready.",
  }[status] || "Preparing your starting point…";
  let text;
  if (status === "failed") {
    text = "Something went wrong while bringing it in. We've been alerted and will set it up for you.";
  } else if (status === "ready") {
    text = tweets
      ? `Your public tweets are in your Loore.${point && point.profile_later ? ` ${PROFILE_LATER}` : ""}`
      : "Your public tweets and the profile drafted from them are in your Loore.";
  } else if (tweets) {
    text = "Your public tweets are on their way into your Loore. This can take a few minutes.";
  } else if (onDone) {
    text = "Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes.";
  } else {
    text = "Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes; your profile opens here when it's ready.";
  }

  return (
    <div role="status" aria-live="polite" style={card}>
      <p style={{
        fontFamily: "var(--serif)", fontWeight: 300,
        fontSize: "1.35rem", lineHeight: 1.35,
        color: "var(--text-primary)", marginBottom: "0.8rem",
      }}>
        {title}
      </p>
      <p style={body}>{text}</p>
    </div>
  );
}
