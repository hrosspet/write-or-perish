import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import { INTRODUCTION_PAGE_PREFIX } from '../utils/introductionsPlace';
import { openedFromChangelog } from '../utils/fromChangelog';
import { noteUpdates } from '../utils/homeLine';

// The page a newly activated user lands on (the approval email links
// here). The updates modal never opens over it (#392).
export const WELCOME_PATH = '/welcome';

// A letter's page (first letters, /invitation/<code>): the invited person
// arrives there from X and goes on into a private reflection, so a visit
// that starts on it does not ask either, as for /welcome. The same for the
// page of a person somebody wrote to (/introduction/<token>).
export function isLetterPath(pathname) {
  return typeof pathname === 'string'
    && (pathname.startsWith('/invitation/') || pathname.startsWith(INTRODUCTION_PAGE_PREFIX));
}

// The account deletion confirmation (emailed link), the restore offer,
// the question about a prepared account (#714) and the Chrome clipper's
// Connect step (A.175), whose button must not sit under a dialog. The
// updates modal never opens over them either, nor over the page after: a
// restore, or opening the prepared account, signs in with a full page
// load, so the next page is a new session and only this flag, kept for
// the tab, carries the decision over.
export const QUIET_PATHS = [
  '/confirm-account-deletion', '/account-restore', '/prepared-account',
  '/clipper/connect'];
export const QUIET_FLAG = 'loore.skipUpdatesOnce';

// Call right before a full page load that must not open the modal (a
// restore reloads the app): the next load skips the ask once and clears it.
export function skipUpdatesOnce() {
  try { window.sessionStorage.setItem(QUIET_FLAG, '1'); } catch (e) { /* optional */ }
}

const storage = (fn) => { try { return fn(window.sessionStorage); } catch (e) { return null; } };

// How long the ask before the terms may take before the terms show
// without it (A.226): until it answers, a plain cover stands where the
// terms dialog would be.
export const BEFORE_TERMS_TIMEOUT_MS = 10000;

// An account that gets the terms dialog (App's showTerms), approved: it
// is asked once for unread changelog sections before the dialog (A.226).
function asksBeforeTerms(user) {
  return !!(user && user.approved && !user.terms_up_to_date
    && !user.account_blocked);
}

/**
 * The dev-update channel (#207): once per session, after terms are
 * settled, ask what's unread. Returns [updates, clearUpdates,
 * waitingBeforeTerms]; updates stays null when nothing is unread, and
 * then no modal is shown.
 *
 * Before the terms (A.226; Peter, 2026-12-21): an approved account whose
 * terms are not current is asked once per session for its unread
 * changelog sections, so an announcement that explains new terms comes
 * before them. Only the changelog: notifications and polls wait for the
 * terms (a poll's "Draft with AI" is a model call). updates then carries
 * `beforeTerms: true`, and App shows it in place of the terms dialog,
 * which follows when it closes. waitingBeforeTerms is true while that ask
 * is due or running, so App shows neither dialog for a moment rather than
 * the terms and then the changelog over them. A section shown before the
 * terms is not shown again in this session's ask after them, whatever
 * button closed it ("Later" brings it back at a later visit).
 *
 * A session that starts on /welcome doesn't ask at all (#392): not on
 * /welcome, and not on the next page either, since that is where
 * "Reflect" takes a newcomer to write their first entry. Nothing is lost:
 * whatever is unread is shown on the next visit.
 *
 * The same holds for a session that starts on one of QUIET_PATHS (account
 * deletion confirmation, account restore): no ask there, and none on the
 * page it leads to, even after a full reload (restore signs in that way).
 *
 * Nor does a tab opened by a link in a changelog section ask
 * (2026-12-22): the window with that section is still open, unread, in the
 * tab the link was in. Terms not accepted yet follow on the first page
 * that needs them, without the changelog before them.
 */
export function useSessionUpdates(user, pathname) {
  const [updates, setUpdates] = useState(null);
  const asked = useRef(false);
  const started = useRef(false);
  // The ask before the terms: made (or decided against) once per session.
  const askedBeforeTerms = useRef(false);
  const [beforeTermsDone, setBeforeTermsDone] = useState(false);
  const shownBeforeTerms = useRef([]);

  useEffect(() => {
    if (!started.current) {
      started.current = true;
      if (QUIET_PATHS.includes(pathname)) {
        asked.current = true;
        storage((s) => s.setItem(QUIET_FLAG, '1'));
      } else if (storage((s) => s.getItem(QUIET_FLAG))) {
        // The page after a quiet one: consume the flag, stay silent.
        asked.current = true;
        storage((s) => s.removeItem(QUIET_FLAG));
      } else if (openedFromChangelog()) {
        asked.current = true;
      }
    }
    if (asksBeforeTerms(user)) {
      if (askedBeforeTerms.current) return;
      askedBeforeTerms.current = true;
      // A quiet session (a tab opened from the changelog too), /welcome or
      // a letter's page: no ask, before the terms or after them (#392).
      if (asked.current || pathname === WELCOME_PATH || isLetterPath(pathname)) {
        asked.current = true;
        setBeforeTermsDone(true);
        return;
      }
      // Past the limit the terms show; an answer after it changes nothing
      // (the ask after the terms then has the changelog too).
      let expired = false;
      const limit = setTimeout(() => {
        expired = true;
        setBeforeTermsDone(true);
      }, BEFORE_TERMS_TIMEOUT_MS);
      api.get('/updates', { timeout: BEFORE_TERMS_TIMEOUT_MS }).then((res) => {
        clearTimeout(limit);
        if (expired) return;
        const changelog = (res.data && res.data.changelog) || [];
        // Answered after the terms were accepted some other way: the ask
        // after them has the whole picture.
        if (changelog.length > 0 && !asked.current) {
          shownBeforeTerms.current = changelog.map((s) => s.id);
          setUpdates({
            changelog, notifications: [], polls: [], beforeTerms: true,
          });
        }
        setBeforeTermsDone(true);
      }).catch(() => {
        clearTimeout(limit);
        setBeforeTermsDone(true);
      });
      return;
    }
    if (!user || !user.approved || !user.terms_up_to_date) return;
    if (asked.current) return;
    asked.current = true;
    if (pathname === WELCOME_PATH || isLetterPath(pathname)) return;
    api.get('/updates').then((res) => {
      const d = res.data || {};
      const changelog = (d.changelog || []).filter(
        (s) => !shownBeforeTerms.current.includes(s.id));
      const count = changelog.length +
        (d.notifications?.length || 0) + (d.polls?.length || 0);
      noteUpdates(d, user.username);
      if (count > 0) setUpdates({ ...d, changelog });
    }).catch(() => {});
  }, [user, pathname]);

  const clearUpdates = useCallback(() => setUpdates(null), []);
  const waitingBeforeTerms = asksBeforeTerms(user) && !beforeTermsDone;
  return [updates, clearUpdates, waitingBeforeTerms];
}
