import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import api from "../api";
import { freePeriodMessageOf, markSpendBlocked } from "../utils/spendCap";
import { rememberSubscription } from "../utils/subscription";
import { forgetInvite } from "../utils/invite";
import { choicesSignedIn, choicesSignedOut } from "../utils/deviceChoices";
import { isRecordingActive, subscribeRecording } from "../utils/recordingActivity";
import { accountDeleted } from "../utils/unsentAudio";
import { INTRODUCTION_PAGE_PREFIX } from "../utils/introductionsPlace";
import { isDue } from "../utils/accountDefaults";
import { onPageReturn } from "../utils/pageReturn";

// The page of somebody a Loore user wrote to (docs/INTRODUCTIONS.md). It
// asks the server for its letter alone: no account is read there and no
// time zone stored, whoever opens it. Its links load the app anew.
const onIntroductionLetter = () => window.location.pathname.startsWith(INTRODUCTION_PAGE_PREFIX);

const DEFAULTS = ["default_privacy_level", "default_ai_usage"];
const defaultsOf = (user) => Object.fromEntries(DEFAULTS.map((name) => [name, user[name]]));

// Create a new context
const UserContext = createContext(null);

// Provider component
export const UserProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(() => !onIntroductionLetter());
  const [error, setError] = useState(null);
  const userRef = useRef(null);
  userRef.current = user;
  // The readings of the account: how many were asked for, whether the newest
  // one is under way, when the last one that counted was asked for, and how
  // often the user was changed on this page.
  const readingsRef = useRef({ asked: 0, underWay: false, readAt: null, changes: 0 });

  // Every change made here goes through this one, so that an answer that was
  // asked for before it is known to be older.
  const changeUser = useCallback((next) => {
    readingsRef.current.changes += 1;
    setUser(next);
  }, []);

  // Asks for the user. profile=0: only `user` is read here, so the server
  // leaves out the profile and decrypts nothing (#481); the Profile page asks
  // for the profile itself. The answer `counts` for the account's defaults if
  // no newer one was asked for and nothing was changed here meanwhile.
  const askForUser = useCallback(() => {
    const readings = readingsRef.current;
    readings.asked += 1;
    readings.underWay = true;
    const { asked, changes } = readings;
    const at = Date.now();
    const isNewest = () => asked === readings.asked;
    const ended = () => { if (isNewest()) readings.underWay = false; };
    return api.get("/dashboard", { params: { profile: 0 } }).then((response) => {
      ended();
      const fresh = response.data.user;
      const counts = isNewest() && changes === readings.changes;
      if (fresh && counts) readings.readAt = at;
      return { fresh, counts, isNewest: isNewest() };
    }, (err) => {
      ended();
      throw err;
    });
  }, []);

  // Fetch current user info when the provider mounts.
  useEffect(() => {
    if (onIntroductionLetter()) return;
    askForUser()
      .then(({ fresh: fetchedUser }) => {
        // Before any form reads them: choices this browser remembers stay
        // with the account that made them (utils/deviceChoices).
        if (fetchedUser) choicesSignedIn(fetchedUser.id);
        setUser(fetchedUser);
        setLoading(false);
        // Remember an already-capped user so cost actions (e.g. starting a
        // voice recording) can be blocked up front this session (issue #85).
        if (fetchedUser?.spend_blocked) {
          markSpendBlocked(fetchedUser.spend_cap_lifts_on,
            fetchedUser.spend_cap_lifts_with_payment,
            freePeriodMessageOf(fetchedUser));
        }
        // Payments (#438): inert unless the server sends payments_enabled
        // (the Beta's rules apply; payments_open says whether a payment can
        // be taken now).
        rememberSubscription(fetchedUser);
        // Signed in: an invite code kept in this browser (#439) has done
        // its work, or was never this account's.
        if (fetchedUser) forgetInvite();

        // Persist the browser timezone so the LLM context can render absolute
        // local-time stamps (#130). Only PATCH when it differs from what the
        // backend has stored, to avoid a redundant write on every load.
        try {
          const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
          if (browserTz && fetchedUser && browserTz !== fetchedUser.timezone) {
            api.patch("/dashboard/timezone", { timezone: browserTz })
              .then(() => {
                changeUser((prev) =>
                  prev ? { ...prev, timezone: browserTz } : prev
                );
              })
              .catch((tzErr) => {
                // Non-fatal: stamps just fall back to the stored/UTC timezone.
                console.warn("Failed to persist timezone:", tzErr);
              });
          }
        } catch (tzDetectErr) {
          console.warn("Timezone detection unavailable:", tzDetectErr);
        }
      })
      .catch((err) => {
        console.error("Error fetching user:", err);
        const { status, data } = err?.response || {};
        if (status === 401) choicesSignedOut();
        // Deleted, here or on another device.
        if (status === 401 && data?.code === "account_deleted") accountDeleted(data);
        setError(err);
        setLoading(false);
      });
  }, [askForUser, changeUser]);

  // The user just wrote an entry (Voice or Text): from now on the screens
  // ask "What's on your mind?" instead of the welcome question (#391).
  // Set here rather than refetched from /dashboard.
  const markHasOwnEntries = useCallback(() => {
    changeUser((prev) => (prev && prev.has_own_entries === false
      ? { ...prev, has_own_entries: true }
      : prev));
  }, [changeUser]);

  // Read the user again: after the terms are accepted, the server may
  // offer what it could not before (an uninvited account's free period is
  // offered only once the current terms are accepted, so the first
  // who-am-I had none and the subscribe page would stay).
  const reloadUser = useCallback(() => (
    askForUser()
      .then(({ fresh, counts }) => {
        if (!fresh) return;
        rememberSubscription(fresh);
        setUser((prev) => (counts || prev?.id !== fresh.id
          ? fresh : { ...fresh, ...defaultsOf(prev) }));
      })
      .catch(() => {})
  ), [askForUser]);

  // Default privacy and Default AI usage as the account has them now: they may
  // have changed on another device (A.254). Nothing waits for the answer. Only
  // the two are taken from it, so no page changes under the person for another
  // reason. A failure changes nothing.
  const readDefaults = useCallback(() => {
    const id = userRef.current?.id;
    if (id == null) return;
    askForUser()
      .then(({ fresh, counts, isNewest }) => {
        if (!isNewest || fresh?.id !== id) return;
        if (!counts) {
          // Changed here meanwhile: the answer can be older than that.
          readDefaults();
          return;
        }
        setUser((prev) => (prev?.id === id && DEFAULTS.some((name) => prev[name] !== fresh[name])
          ? { ...prev, ...defaultsOf(fresh) } : prev));
      })
      .catch(() => {});
  }, [askForUser]);

  // A new entry's form or Voice opens: not while an answer is on its way, nor
  // within 30 seconds of the last reading that succeeded.
  const refreshAccountDefaults = useCallback(() => {
    const { underWay, readAt } = readingsRef.current;
    if (!underWay && isDue(readAt, Date.now())) readDefaults();
  }, [readDefaults]);

  // The page is in front again, or the connection is back: always, also while
  // an earlier request hangs.
  useEffect(() => {
    const onReturn = () => readDefaults();
    const stop = onPageReturn(onReturn);
    // Another window lay beside or over this one: the page was visible.
    window.addEventListener("focus", onReturn);
    return () => {
      stop();
      window.removeEventListener("focus", onReturn);
    };
  }, [readDefaults]);

  // Payments on (#438): the server says the account is not let in (its
  // first payment failed, say): read the user again, so the app shows
  // the subscribe page. Nothing sends this event while payments are off.
  // Not while a recording is in progress, nor while Voice says why its turn
  // got no reply (utils/recordingActivity): the server still takes that
  // recording's chunks and finalize, and leaving its screen now would stop
  // it and lose what was not sent yet, or cut the sentence off. The user is
  // read again once that has ended.
  useEffect(() => {
    let waiting = false;
    const onNoSubscription = () => {
      if (isRecordingActive()) {
        waiting = true;
        return;
      }
      reloadUser();
    };
    const unsubscribe = subscribeRecording((active) => {
      if (!active && waiting) {
        waiting = false;
        reloadUser();
      }
    });
    window.addEventListener("loore:no-subscription", onNoSubscription);
    return () => {
      unsubscribe();
      window.removeEventListener("loore:no-subscription", onNoSubscription);
    };
  }, [reloadUser]);

  return (
    <UserContext.Provider value={{ user, loading, error, setUser: changeUser, markHasOwnEntries, reloadUser, refreshAccountDefaults }}>
      {children}
    </UserContext.Provider>
  );
};

// Hook for components to use the context
export const useUser = () => useContext(UserContext);