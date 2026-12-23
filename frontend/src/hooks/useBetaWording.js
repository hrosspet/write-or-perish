// The Beta's wording (BETA_WORDING on the server; Peter, 2026-11-24, of the
// places that still say Alpha: "yes, this should all change with the Beta
// launch"). The setting is off until the Beta opens, and every page then
// reads exactly as before. The pages shown before sign-in (the landing, Why
// Loore, Vision) ask GET /api/public/status, the same answer for everyone;
// the Welcome page reads the signed-in user's `beta_wording`.
//
// False until the server's answer arrives, and on any error: the old
// wording shows by default, and a page never turns from the new wording
// back to the old one. Once the answer came, a page opened later in the
// same visit has it from its first render.
import { useEffect, useState } from 'react';
import api from '../api';

export const BETA_NOTE =
  'Loore is in Beta. It is a paid product, with a free period to try it first.';

// The answer of this page load (true or false), once it came.
let known = null;
// The request under way, shared by pages that open while it runs.
let asking = null;

function ask() {
  if (!asking) {
    asking = Promise.resolve(api.get('/public/status'))
      .then((res) => {
        known = !!(res && res.data && res.data.beta_wording === true);
        return known;
      })
      .catch(() => {
        // Asked again by the next page that opens.
        asking = null;
        return false;
      });
  }
  return asking;
}

export default function useBetaWording() {
  const [on, setOn] = useState(known === true);
  useEffect(() => {
    if (known !== null) {
      setOn(known);
      return undefined;
    }
    let live = true;
    ask().then((value) => {
      if (live && value) setOn(true);
    });
    return () => { live = false; };
  }, []);
  return on;
}

// Tests only: forget the answer, as a new page load does.
export function forgetBetaWording() {
  known = null;
  asking = null;
}
