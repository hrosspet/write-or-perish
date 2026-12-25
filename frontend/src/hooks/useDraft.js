import { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import { placeOf, putUnderWay, underWayAt } from '../utils/openForms';
import makeKey from '../utils/randomKey';

// A draft that could not be asked for is asked for again: after three
// seconds, then after twice as long each time, at most every thirty, and as
// soon as the browser is online again. INTRODUCED HEURISTIC.
export const FIRST_RETRY_MS = 3000;
export const LONGEST_RETRY_MS = 30000;

// No answer, or a server that can't answer now. A refusal stays one.
const worthAsking = (err) => !err.response || err.response.status >= 500;

const utcDate = (timestamp) =>
  new Date(timestamp.endsWith('Z') ? timestamp : `${timestamp}Z`);

/**
 * The draft of a writing form: loaded when the form opens, saved while the
 * person writes, deleted when the text was sent or discarded.
 *
 * Several forms can be open at one place, on this page and elsewhere. So each
 * one names itself, counts its changes and says which stored draft it goes on
 * with; the server then never overwrites or deletes a text for a form that
 * hasn't shown it (docs/DRAFTS.md).
 *
 * @param {Object} options - Draft options
 * @param {number} options.nodeId - Node ID if editing an existing node
 * @param {number} options.parentId - Parent node ID if creating a new child node
 * @param {number} options.autoSaveInterval - Auto-save interval in ms (default: 3000)
 * @param {number} options.debounceDelay - Debounce delay for typing (default: 1000)
 * @param {string} options.baseContent - Editing: the entry's text the form was
 *   opened on, sent with each autosave (#799). The server marks a draft whose
 *   base is no longer the entry's text as older than the entry.
 * @param {Object} options.chosenRef - Ref to the settings the person chose by
 *   hand for this draft, each only once chosen ({ privacy_level, ai_usage }):
 *   every save carries them, also those a draft brought back (A.245).
 * @param {Object} options.sessionRef - Ref to the session of the recording
 *   whose text the form holds, else null: its text is saved in its own draft.
 * @returns {Object} - { draft, noDraft, saveDraft, deleteDraft, lastSaved, isSaving, loadError }
 *   noDraft: the server answered that the place has none; false while its
 *   answer is on the way and when the draft could not be read.
 *   loadError: the draft could not be asked for; it is asked for again.
 */
export function useDraft(options = {}) {
  const {
    nodeId = null,
    parentId = null,
    autoSaveInterval = 3000,
    debounceDelay = 1000,
    baseContent = null,
    chosenRef = null,
    sessionRef = null
  } = options;

  const [draft, setDraft] = useState(null);
  const [lastSaved, setLastSaved] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [isLoaded, setIsLoaded] = useState(false);
  const [noDraft, setNoDraft] = useState(false);

  // Which form this is, for the server.
  const [formKey] = useState(makeKey);
  // Goes up with each change of the text or of a chosen setting.
  const revisionRef = useRef(0);
  // The stored draft this form goes on with, as the server named it when the
  // form took it as its text, or saved it last. Null: none.
  const versionRef = useRef(null);

  // Track pending content to save
  const pendingContentRef = useRef(null);
  const debounceTimerRef = useRef(null);
  const autoSaveTimerRef = useRef(null);
  // Promise of the autosave request currently on the wire (null if none)
  const inFlightSaveRef = useRef(null);
  // Promise of a deleteDraft until its DELETE has completed, else null
  const deletingRef = useRef(null);
  // The revision that was deleted last.
  const deletedRef = useRef(0);
  // The text of this form's draft, null while it has none: what a setting
  // chosen without typing is saved with (A.245).
  const draftTextRef = useRef(null);
  // The recording whose text is still to come into the form ({ sessionId,
  // unsaved, saving }), else null. `sessionId` is null until the server has
  // given it; `unsaved`: a setting chosen meanwhile is not with it yet.
  const recordingRef = useRef(null);
  const baseContentRef = useRef(baseContent);
  baseContentRef.current = baseContent;

  const place = placeOf({ nodeId, parentId });

  // Build query params for API calls
  const buildParams = useCallback((more = {}) => {
    const params = new URLSearchParams();
    if (nodeId) params.append('node_id', nodeId);
    if (parentId) params.append('parent_id', parentId);
    params.append('form_key', formKey);
    Object.entries(more).forEach(([name, value]) =>
      [value].flat().forEach((one) => params.append(name, one)));
    return params.toString();
  }, [nodeId, parentId, formKey]);

  // Asks for the draft; `askAgain` is how the form asks once more.
  const askRef = useRef(() => {});
  useEffect(() => {
    let closed = false;
    let timer = null;
    let wait = FIRST_RETRY_MS;
    const ask = async () => {
      clearTimeout(timer);
      timer = null;
      const earlier = underWayAt(place);
      if (earlier) await earlier;
      if (closed) return;
      try {
        const response = await api.get(`/drafts/?${buildParams()}`);
        if (closed) return;
        setDraft(response.data);
        setLoadError(false);
      } catch (err) {
        if (closed) return;
        if (err.response?.status === 404) {
          // No draft exists - this is fine
          setDraft(null);
          setNoDraft(true);
          setLoadError(false);
        } else {
          console.error('Error loading draft:', err);
          setLoadError(worthAsking(err));
          if (worthAsking(err)) {
            timer = setTimeout(ask, wait);
            wait = Math.min(wait * 2, LONGEST_RETRY_MS);
          }
        }
      } finally {
        if (!closed) setIsLoaded(true);
      }
    };
    const askNow = () => { if (timer) ask(); };
    window.addEventListener('online', askNow);
    askRef.current = ask;
    ask();

    return () => {
      closed = true;
      clearTimeout(timer);
      window.removeEventListener('online', askNow);
    };
  }, [buildParams, place]);
  const askAgain = useCallback(() => askRef.current(), []);

  // Save draft to server. The in-flight request's promise is kept in a ref
  // so deleteDraft can wait for it: a save that reaches the server after the
  // DELETE would recreate the draft with the text that was just sent.
  const saveDraftToServer = useCallback((content) => {
    // One save at a time, and none while a delete is waiting to go out.
    if (inFlightSaveRef.current || deletingRef.current) return inFlightSaveRef.current;

    setIsSaving(true);
    const request = (async () => {
      const revision = revisionRef.current;
      try {
        const base = baseContentRef.current;
        const response = await api.post('/drafts/', {
          content,
          node_id: nodeId,
          parent_id: parentId,
          ...(nodeId && typeof base === 'string' && { base_content: base }),
          ...chosenRef?.current,
          form_key: formKey,
          revision,
          ...(versionRef.current && { continues: versionRef.current }),
          ...(sessionRef?.current && { session_id: sessionRef.current }),
        });
        versionRef.current = response.data.version || versionRef.current;
        setLastSaved(utcDate(response.data.updated_at));
        // Keep newer text typed, or a setting chosen, while this request
        // was in flight
        if (revisionRef.current === revision) pendingContentRef.current = null;
      } catch (err) {
        console.error('Error saving draft:', err);
        // Don't clear pending content on error - will retry on next auto-save
      } finally {
        inFlightSaveRef.current = null;
        setIsSaving(false);
      }
    })();
    inFlightSaveRef.current = request;
    return request;
  }, [nodeId, parentId, chosenRef, sessionRef, formKey]);

  // The form's text as it is now, or the same text with another setting.
  const change = useCallback((content) => {
    revisionRef.current += 1;
    pendingContentRef.current = content;
    draftTextRef.current = content;
    clearTimeout(debounceTimerRef.current);
  }, []);

  // Debounced save function (called when user types)
  const saveDraft = useCallback((content) => {
    change(content);
    debounceTimerRef.current = setTimeout(() => {
      if (pendingContentRef.current !== null) {
        saveDraftToServer(pendingContentRef.current);
      }
    }, debounceDelay);
  }, [change, debounceDelay, saveDraftToServer]);

  // A setting chosen while the form dictates, or before the text is in, goes
  // to the recording's own draft (A.245): the form has no text to save yet,
  // and that draft is what is taken up when the page was left. One request
  // at a time, with all that was chosen; the auto-save repeats a failed one.
  const saveForRecording = useCallback(async () => {
    const recording = recordingRef.current;
    if (!recording?.sessionId || !recording.unsaved || recording.saving) return;
    recording.saving = true;
    recording.unsaved = false;
    let failed = null;
    try {
      await api.post(`/drafts/streaming/${recording.sessionId}/settings`,
        { ...chosenRef?.current });
    } catch (err) {
      failed = err;
      // Refused (404: the recording is an entry already, or was discarded):
      // the choice stays in the form and goes with the text.
      recording.unsaved = worthAsking(err);
    }
    recording.saving = false;
    if (!failed) saveForRecording();
  }, [chosenRef]);

  // Set up auto-save interval
  useEffect(() => {
    autoSaveTimerRef.current = setInterval(() => {
      if (pendingContentRef.current !== null) {
        saveDraftToServer(pendingContentRef.current);
      }
      saveForRecording();
    }, autoSaveInterval);

    return () => {
      if (autoSaveTimerRef.current) {
        clearInterval(autoSaveTimerRef.current);
      }
    };
  }, [autoSaveInterval, saveDraftToServer, saveForRecording]);

  // Saves what isn't saved yet, after a save or a deletion on the wire.
  const savePending = useCallback(async () => {
    clearTimeout(debounceTimerRef.current);
    if (deletingRef.current) {
      await deletingRef.current;
    }
    if (inFlightSaveRef.current) {
      await inFlightSaveRef.current;
    }
    if (pendingContentRef.current !== null) {
      await saveDraftToServer(pendingContentRef.current);
    }
  }, [saveDraftToServer]);

  // Saves `content` now, without waiting for the debounce (an edit Save was
  // refused, #799 review: another device's Save may have deleted this
  // form's draft, and the text must outlive a reload).
  const saveDraftNow = useCallback((content) => {
    change(content);
    return savePending();
  }, [change, savePending]);

  // The form closes: the letters typed since the last save are saved too.
  useEffect(() => () => {
    if (inFlightSaveRef.current || pendingContentRef.current !== null) {
      putUnderWay(place, savePending());
    }
  }, [place, savePending]);

  // The form shows this draft: its text is the form's now, and the next save
  // goes on in it.
  const holdDraft = useCallback((loaded) => {
    draftTextRef.current = loaded.content;
    versionRef.current = loaded.version || null;
    if (loaded.updated_at) setLastSaved(utcDate(loaded.updated_at));
  }, []);

  // Saves a setting the person just chose (chosenRef) at once, with the
  // draft's text and with a recording whose text is still to come. Without
  // either there is nothing to keep yet: the first text typed takes it along.
  const saveChosen = useCallback(() => {
    if (draftTextRef.current) saveDraftNow(draftTextRef.current);
    if (recordingRef.current) {
      recordingRef.current.unsaved = true;
      saveForRecording();
    }
  }, [saveDraftNow, saveForRecording]);

  // A recording begins, or one left behind is turned into text. Its session
  // may come later (nameRecording). endRecording: its text is in the form,
  // which saves it with what was chosen.
  const beginRecording = useCallback((sessionId = null) => {
    recordingRef.current = { sessionId, unsaved: false, saving: false };
  }, []);
  const nameRecording = useCallback((sessionId) => {
    if (!recordingRef.current) return;
    recordingRef.current.sessionId = sessionId;
    saveForRecording();
  }, [saveForRecording]);
  const endRecording = useCallback(() => { recordingRef.current = null; }, []);

  // What the form knows of its draft at this moment: Send and "Discard
  // draft" delete that, not what is written after.
  const present = useCallback(() => ({
    revision: revisionRef.current,
    shown: versionRef.current ? [versionRef.current] : [],
  }), []);

  // The text the form had at `revision` (present(), when Send was pressed)
  // was saved as an entry, or is discarded: its draft goes, and the stored
  // drafts in `shown` unless somebody changed them since. Without both: the
  // text as it is now. What was written after that stays, here and there.
  const deleteDraft = useCallback(({ revision, shown } = present()) => {
    // Nothing was written here since the last deletion, or at all, and no
    // draft was taken over.
    if (revision === deletedRef.current && !shown.length) return Promise.resolve();
    deletedRef.current = revision;
    const unchanged = () => revisionRef.current === revision;
    const letGo = () => {
      if (!unchanged()) return;
      pendingContentRef.current = null;
      draftTextRef.current = null;
      versionRef.current = null;
      clearTimeout(debounceTimerRef.current);
    };
    letGo();
    const request = (async () => {
      try {
        // Wait for a save already on the wire; the DELETE must reach the
        // server after it. The save never rejects, so a failed save does not
        // skip the DELETE.
        if (inFlightSaveRef.current) {
          await inFlightSaveRef.current;
          letGo();
        }
        await api.delete(`/drafts/?${buildParams({ revision, shown })}`);
      } catch (err) {
        if (err.response?.status !== 404) {
          console.error('Error deleting draft:', err);
        }
      }
      if (deletingRef.current === request) deletingRef.current = null;
      if (unchanged()) {
        setDraft(null);
        setLastSaved(null);
      }
    })();
    // No new autosave starts while we wait above.
    deletingRef.current = request;
    putUnderWay(place, request);
    return request;
  }, [buildParams, place, present]);

  // An older draft on offer beside the form's text: only that one goes.
  const discardOlder = useCallback(async (older) => {
    try {
      await api.delete(`/drafts/?${buildParams({ shown: older.version })}`);
    } catch (err) {
      if (err.response?.status !== 404) {
        console.error('Error discarding the older draft:', err);
      }
    }
  }, [buildParams]);

  return {
    draft,
    noDraft,
    isLoaded,
    formKey,
    askAgain,
    saveDraft,
    saveDraftNow,
    saveChosen,
    beginRecording,
    nameRecording,
    endRecording,
    holdDraft,
    present,
    deleteDraft,
    discardOlder,
    lastSaved,
    isSaving,
    loadError
  };
}
