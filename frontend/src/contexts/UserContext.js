import React, { createContext, useContext, useState, useEffect, useCallback } from "react";
import api from "../api";
import { freePeriodMessageOf, markSpendBlocked } from "../utils/spendCap";
import { rememberSubscription } from "../utils/subscription";
import { forgetInvite } from "../utils/invite";
import { choicesSignedIn, choicesSignedOut } from "../utils/deviceChoices";
import { isRecordingActive, subscribeRecording } from "../utils/recordingActivity";
import { INTRODUCTION_PAGE_PREFIX } from "../utils/introductionsPlace";

// The page of somebody a Loore user wrote to (docs/INTRODUCTIONS.md). It
// asks the server for its letter alone: no account is read there and no
// time zone stored, whoever opens it. Its links load the app anew.
const onIntroductionLetter = () => window.location.pathname.startsWith(INTRODUCTION_PAGE_PREFIX);

// Create a new context
const UserContext = createContext(null);

// Provider component
export const UserProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(() => !onIntroductionLetter());
  const [error, setError] = useState(null);

  // Fetch current user info when the provider mounts. profile=0: only `user`
  // is read here, so the server leaves out the profile and decrypts nothing
  // on an app load (#481); the Profile page asks for the profile itself.
  useEffect(() => {
    if (onIntroductionLetter()) return;
    api.get("/dashboard", { params: { profile: 0 } })
      .then((response) => {
        const fetchedUser = response.data.user;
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
                setUser((prev) =>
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
        if (err?.response?.status === 401) choicesSignedOut();
        setError(err);
        setLoading(false);
      });
  }, []);

  // The user just wrote an entry (Voice or Text): from now on the screens
  // ask "What's on your mind?" instead of the welcome question (#391).
  // Set here rather than refetched from /dashboard.
  const markHasOwnEntries = useCallback(() => {
    setUser((prev) => (prev && prev.has_own_entries === false
      ? { ...prev, has_own_entries: true }
      : prev));
  }, []);

  // Read the user again: after the terms are accepted, the server may
  // offer what it could not before (an uninvited account's free period is
  // offered only once the current terms are accepted, so the first
  // who-am-I had none and the subscribe page would stay).
  const reloadUser = useCallback(() => (
    api.get("/dashboard", { params: { profile: 0 } })
      .then((res) => {
        if (res?.data?.user) {
          rememberSubscription(res.data.user);
          setUser(res.data.user);
        }
      })
      .catch(() => {})
  ), []);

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
    const readAgain = () => {
      api.get("/dashboard", { params: { profile: 0 } })
        .then((res) => {
          if (res?.data?.user) {
            rememberSubscription(res.data.user);
            setUser(res.data.user);
          }
        })
        .catch(() => {});
    };
    const onNoSubscription = () => {
      if (isRecordingActive()) {
        waiting = true;
        return;
      }
      readAgain();
    };
    const unsubscribe = subscribeRecording((active) => {
      if (!active && waiting) {
        waiting = false;
        readAgain();
      }
    });
    window.addEventListener("loore:no-subscription", onNoSubscription);
    return () => {
      unsubscribe();
      window.removeEventListener("loore:no-subscription", onNoSubscription);
    };
  }, []);

  return (
    <UserContext.Provider value={{ user, loading, error, setUser, markHasOwnEntries, reloadUser }}>
      {children}
    </UserContext.Provider>
  );
};

// Hook for components to use the context
export const useUser = () => useContext(UserContext);