import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import api from '../api';
import {
  FREE_PERIOD_EVENT, START_FAILED, firstQuestionFirst, freePeriodNotStarted,
  freePeriodOf, notNowPath, opensBeforeStart, startFreePeriod,
} from '../utils/freePeriod';

// The free period that starts per person (first letters, #849): App's one
// place that sees every move. For a person whose period has not started:
//
// * a page outside their letter and first reflection (opensBeforeStart) is
//   not shown; the dialog that starts the period is, over the app's frame
//   (D1: "the first time they open anything other than their letter or
//   their first reflection");
// * a call the server refused with `free_period_not_started` (api.js's
//   event; a thread that is not the first reflection, a write after its
//   limit) opens the dialog where the person is: the backstop;
// * "Not now" goes back to where they last were in the first reflection
//   (D3), else its thread, else the letter; "Start" starts the period, reads
//   the user again and shows the page they were going to.
//
// *blocked*: another step comes first (the terms).
const IN_REFLECTION = /^\/(node\/\d+|voice)/;

export default function useFreePeriodGate(user, setUser, blocked = false) {
  const location = useLocation();
  const navigate = useNavigate();
  const notStarted = freePeriodNotStarted(user);
  const here = location.pathname + location.search;
  const outside = notStarted && !opensBeforeStart(location.pathname, location.search);
  // The address where a call was refused (the dialog opens there).
  const [refusedAt, setRefusedAt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  // Bumped after a start: the pages mount again and load what they could
  // not before.
  const [routesKey, setRoutesKey] = useState(0);
  // Thread and Voice pages visited before the start, newest last; one the
  // server refused is taken out (it was not the first reflection).
  const visited = useRef([]);
  // The router's address now, for the refusal's handler.
  const hereRef = useRef(here);
  hereRef.current = here;

  useEffect(() => {
    if (!notStarted || outside || !IN_REFLECTION.test(location.pathname)) return;
    const list = visited.current.filter((p) => p !== here);
    list.push(here);
    visited.current = list.slice(-5);
  }, [notStarted, outside, here, location.pathname]);

  // Why the dialog opened where the person is: null, a call the server
  // refused there (that page is outside the first reflection); else a
  // reason the page gave itself (the reflection's limit, Account's button),
  // and the page stays the person's.
  const [refusedReason, setRefusedReason] = useState(null);

  useEffect(() => {
    if (!notStarted) return undefined;
    const onRefused = (e) => {
      const at = hereRef.current;
      const reason = (e && e.detail && e.detail.reason) || null;
      if (!reason) visited.current = visited.current.filter((p) => p !== at);
      setRefusedReason(reason);
      setRefusedAt(at);
    };
    window.addEventListener(FREE_PERIOD_EVENT, onRefused);
    return () => window.removeEventListener(FREE_PERIOD_EVENT, onRefused);
  }, [notStarted]);

  // A move elsewhere leaves a refusal behind (the next page asks for itself).
  useEffect(() => {
    if (refusedAt && refusedAt !== here) setRefusedAt(null);
  }, [here, refusedAt]);

  const fp = freePeriodOf(user);
  // An uninvited person whose first reflection has not been opened: a page
  // outside goes to the first reflection's page, not to the dialog (Peter,
  // 2026-12-11: "the prepared first question, then the same dialog").
  const redirectTo = outside && firstQuestionFirst(fp) ? fp.paths.start : null;
  const open = notStarted && !blocked && !redirectTo
    && (outside || refusedAt === here);

  const onNotNow = useCallback(() => {
    if (busy) return;
    setError(null);
    setRefusedAt(null);
    const back = visited.current.filter((p) => p !== here);
    // Opened by the first reflection's own page (its limit): it stays.
    if (refusedAt === here && refusedReason && refusedReason !== 'account') return;
    const cohort = user && user.cohort;
    let target = notNowPath(fp, back[back.length - 1], cohort);
    if (target === here) {
      // The page the first reflection's path names refused a call: the
      // letter.
      target = (fp && fp.paths && fp.paths.letter) || notNowPath(null, null, cohort);
    }
    navigate(target);
  }, [busy, fp, here, navigate, user, refusedAt, refusedReason]);

  const onStart = useCallback(async () => {
    setBusy(true);
    setError(null);
    let failed = false;
    try {
      await startFreePeriod();
    } catch (e) {
      // 409: nothing to start (ended, closed, used): the user, read again,
      // shows where the account stands. Anything else: try again.
      failed = !(e && e.response && e.response.status === 409);
    }
    if (failed) {
      setBusy(false);
      setError(START_FAILED);
      return;
    }
    try {
      const res = await api.get('/dashboard', { params: { profile: 0 } });
      if (res && res.data && res.data.user) setUser(res.data.user);
      setRefusedAt(null);
      setRoutesKey((k) => k + 1);
    } catch (e) {
      setError(START_FAILED);
    } finally {
      setBusy(false);
    }
  }, [setUser]);

  return {
    notStarted,
    open,
    hideRoutes: outside,
    redirectTo,
    routesKey,
    dialogProps: {
      freePeriod: fp,
      onStart,
      onNotNow,
      busy,
      error,
      // An uninvited person's "Not now" always leads to their first
      // reflection (its page, before the thread exists).
      reflectionOpened: !!(fp && fp.paths
        && (fp.paths.reflection || fp.paths.start)),
    },
  };
}
