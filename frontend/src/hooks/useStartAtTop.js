import { useLayoutEffect, useRef } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

// A thread's page: /node/<id>, or a public entry's own address,
// /@<name>/<slug>.
const isThread = (path) => /^\/(node|@[^/]+)\/[^/]/.test(path);

/**
 * A page opened by a link or from the menu begins at its top (#978). The
 * browser keeps the window's place when the app changes the address, and a
 * thread still moving to its entry goes on moving over the next page.
 *
 * Only another path is another page: Home, the Account page and the Log
 * keep things of their own in the query and the anchor. Back and Forward
 * are the browser's: it knows where the person was. A page that goes to a
 * place of its own (an anchor, a thread's entry, the letter's reading
 * place) does so after this. From one thread to another, the thread page
 * moves from the entry it shows to the next one, without a jump to the top
 * between; `signedIn`: the public thread page, for visitors, doesn't.
 *
 * A layout effect, so nobody sees the page at the old place, and App's:
 * the pages' own effects come later.
 */
export default function useStartAtTop(signedIn) {
  const { pathname } = useLocation();
  const type = useNavigationType();
  const shown = useRef(pathname);
  useLayoutEffect(() => {
    const from = shown.current;
    if (from === pathname) return;
    shown.current = pathname;
    if (type === 'POP') return;
    if (signedIn && isThread(from) && isThread(pathname)) return;
    window.scrollTo(0, 0);
  }, [pathname, type, signedIn]);
}
