import React, { useCallback, useRef } from 'react';
import api from '../api';
import SameMatterNote from '../components/SameMatterNote';
import { useToast } from '../contexts/ToastContext';

/**
 * offerSameMatter(answer, id, done, toast): called with the server's *answer*
 * to a deletion, or to a save that set AI usage None. When the answer says so,
 * asks which other entries seem to be about the same, and when there are any,
 * the confirmation *toast* gives way to one line with them (SameMatterNote).
 * The deletion is done by then and waits for nothing; a request that fails, or
 * finds nothing, says nothing.
 */
export default function useSameMatter() {
  const { addToast, removeToast } = useToast();
  const shown = useRef(null);
  return useCallback((answer, id, done, toast = null) => {
    if (!answer?.ask_same_matter) return;
    if (shown.current !== null) removeToast(shown.current);
    api.get(`/same-matter/${id}`).then(({ data: found }) => {
      if (!found.ids.length) return;
      if (toast !== null) removeToast(toast);
      const note = addToast(
        <SameMatterNote
          done={done}
          takenBack={id}
          found={found}
          onGone={() => removeToast(note)}
        />, null);
      shown.current = note;
    }).catch(() => {});
  }, [addToast, removeToast]);
}
