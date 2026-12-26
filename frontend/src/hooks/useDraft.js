import { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import { isOnTheWay, saveForRecording, stricterThan } from '../utils/recordingSettings';

/**
 * Custom hook for managing auto-saved drafts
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
 *   whose text the form holds, else null.
 * @returns {Object} - { draft, noDraft, saveDraft, deleteDraft, lastSaved, isSaving, loadError }
 *   noDraft: the server answered that the place has none; false while its
 *   answer is on the way and when the draft could not be read.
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
  const [loadError, setLoadError] = useState(null);
  const [isLoaded, setIsLoaded] = useState(false);
  const [noDraft, setNoDraft] = useState(false);

  // Track pending content to save
  const pendingContentRef = useRef(null);
  const debounceTimerRef = useRef(null);
  const autoSaveTimerRef = useRef(null);
  // Promise of the autosave request currently on the wire (null if none)
  const inFlightSaveRef = useRef(null);
  // True from the start of deleteDraft until its DELETE has completed
  const deletingRef = useRef(false);
  // The draft row this form's text is saved in (the loaded one, then each
  // save's answer): with an older edit on offer, "Discard draft" deletes
  // only this one (#766).
  const savedIdRef = useRef(null);
  // The text of this form's draft, null while it has none: what a setting
  // chosen without typing is saved with (A.245).
  const draftTextRef = useRef(null);
  // The recording whose text is still to come into the form ({ sessionId,
  // has, chosen, failed }), else null. `sessionId` is null until the server
  // has given it; `has`: its settings; `chosen`: one was chosen for it before
  // it had its session; `failed`: its text doesn't come any more, and it
  // waits at this place until the person takes it up again.
  const recordingRef = useRef(null);
  const baseContentRef = useRef(baseContent);
  baseContentRef.current = baseContent;

  // Build query params for API calls
  const buildParams = useCallback(() => {
    const params = new URLSearchParams();
    if (nodeId) params.append('node_id', nodeId);
    if (parentId) params.append('parent_id', parentId);
    return params.toString();
  }, [nodeId, parentId]);

  // Load draft on mount
  useEffect(() => {
    const loadDraft = async () => {
      try {
        const params = buildParams();
        const response = await api.get(`/drafts/?${params}`);
        setDraft(response.data);
        savedIdRef.current = response.data.id ?? null;
        // Parse server timestamp as UTC (append Z if missing)
        const timestamp = response.data.updated_at;
        const utcTimestamp = timestamp.endsWith('Z') ? timestamp : timestamp + 'Z';
        setLastSaved(new Date(utcTimestamp));
        setLoadError(null);
      } catch (err) {
        if (err.response?.status === 404) {
          // No draft exists - this is fine
          setDraft(null);
          setNoDraft(true);
        } else {
          console.error('Error loading draft:', err);
          setLoadError(err.response?.data?.error || 'Failed to load draft');
        }
      } finally {
        setIsLoaded(true);
      }
    };

    loadDraft();

    // Cleanup timers on unmount
    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
      }
      if (autoSaveTimerRef.current) {
        clearInterval(autoSaveTimerRef.current);
      }
    };
  }, [buildParams]);

  // Save draft to server. The in-flight request's promise is kept in a ref
  // so deleteDraft can wait for it: a save that reaches the server after the
  // DELETE would recreate the draft with the text that was just sent.
  const saveDraftToServer = useCallback((content) => {
    // One save at a time, and none while a delete is waiting to go out.
    if (inFlightSaveRef.current || deletingRef.current) return inFlightSaveRef.current;

    setIsSaving(true);
    const request = (async () => {
      try {
        const base = baseContentRef.current;
        const chosen = { ...chosenRef?.current };
        const response = await api.post('/drafts/', {
          content,
          node_id: nodeId,
          parent_id: parentId,
          ...(nodeId && typeof base === 'string' && { base_content: base }),
          ...chosen,
        });
        savedIdRef.current = response.data.id ?? savedIdRef.current;
        // Only update draft state on initial load, not on every save
        // This prevents unnecessary re-renders that cause cursor jumping
        // setDraft(response.data);

        // Parse server timestamp as UTC (append Z if missing)
        const timestamp = response.data.updated_at;
        const utcTimestamp = timestamp.endsWith('Z') ? timestamp : timestamp + 'Z';
        setLastSaved(new Date(utcTimestamp));
        // Keep newer text typed, or a setting chosen, while this request
        // was in flight
        const now = chosenRef?.current || {};
        if (pendingContentRef.current === content
            && Object.keys(now).every((name) => now[name] === chosen[name])) {
          pendingContentRef.current = null;
        }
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
  }, [nodeId, parentId, chosenRef]);

  // Debounced save function (called when user types)
  const saveDraft = useCallback((content) => {
    // Store the pending content
    pendingContentRef.current = content;
    draftTextRef.current = content;

    // Clear existing debounce timer
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }

    // Set new debounce timer
    debounceTimerRef.current = setTimeout(() => {
      if (pendingContentRef.current !== null) {
        saveDraftToServer(pendingContentRef.current);
      }
    }, debounceDelay);
  }, [debounceDelay, saveDraftToServer]);

  // Set up auto-save interval
  useEffect(() => {
    autoSaveTimerRef.current = setInterval(() => {
      if (pendingContentRef.current !== null) {
        saveDraftToServer(pendingContentRef.current);
      }
    }, autoSaveInterval);

    return () => {
      if (autoSaveTimerRef.current) {
        clearInterval(autoSaveTimerRef.current);
      }
    };
  }, [autoSaveInterval, saveDraftToServer]);

  // Saves `content` now, without waiting for the debounce (an edit Save was
  // refused, #799 review: another device's Save may have deleted this
  // form's draft, and the text must outlive a reload).
  const saveDraftNow = useCallback(async (content) => {
    pendingContentRef.current = content;
    draftTextRef.current = content;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }
    if (inFlightSaveRef.current) {
      await inFlightSaveRef.current;
    }
    if (pendingContentRef.current !== null) {
      await saveDraftToServer(pendingContentRef.current);
    }
  }, [saveDraftToServer]);

  // The form shows this draft: its text and its row are the form's now.
  const holdDraft = useCallback((loaded) => {
    draftTextRef.current = loaded.content;
    savedIdRef.current = loaded.id ?? null;
  }, []);

  // What was chosen goes to the recording's own draft. Once its text doesn't
  // come any more the form may hold another text: then only what is stricter
  // than what the recording has.
  const saveForIt = useCallback(() => {
    const recording = recordingRef.current;
    const chosen = { ...chosenRef?.current };
    const settings = recording.failed ? stricterThan(recording.has, chosen) : chosen;
    if (!Object.keys(settings).length) return;
    recording.has = { ...recording.has, ...settings };
    if (recording.sessionId) saveForRecording(recording.sessionId, settings);
    else recording.chosen = true;
  }, [chosenRef]);

  // Saves a setting the person just chose (chosenRef) at once, with the
  // draft's text. While the form dictates, or before the text is in, there is
  // no text to save yet: then it goes to the recording's own draft (A.245),
  // which is what is taken up when the page was left. Without either there is
  // nothing to keep yet: the first text typed takes it along.
  const saveChosen = useCallback(() => {
    if (draftTextRef.current) saveDraftNow(draftTextRef.current);
    const held = sessionRef?.current;
    if (recordingRef.current) saveForIt();
    // Once the text is in, only an earlier choice that is still on its way
    // there is followed by this one: it must not be the last to arrive.
    else if (isOnTheWay(held)) saveForRecording(held, { ...chosenRef?.current });
  }, [saveDraftNow, saveForIt, chosenRef, sessionRef]);

  // A recording begins with the settings `has`, or one left behind is turned
  // into text. Its session may come later (nameRecording). endRecording: its
  // text is in the form, which saves it with what was chosen, or another tab
  // has it: the form lets go of it. What was chosen before that still arrives
  // (utils/recordingSettings).
  const beginRecording = useCallback((sessionId, has) => {
    recordingRef.current = { sessionId, has, chosen: false, failed: false };
  }, []);
  const nameRecording = useCallback((sessionId) => {
    const recording = recordingRef.current;
    if (!recording) return;
    recording.sessionId = sessionId;
    if (recording.chosen) saveForIt();
  }, [saveForIt]);
  const endRecording = useCallback(() => { recordingRef.current = null; }, []);
  // An error, as the recorder flags it. Without a flag the text may still
  // come: a chunk that failed is sent again.
  const recordingFailed = useCallback((err) => {
    const recording = recordingRef.current;
    if (!recording) return;
    if (!recording.sessionId || err?.startup || err?.sessionEnded) {
      // It never began, was ended or goes on elsewhere.
      endRecording();
    } else if (err?.fatal) {
      recording.failed = true;
      saveForIt();
    }
  }, [saveForIt, endRecording]);
  // Is a recording's text still to come into the form?
  const isRecording = useCallback(
    () => !!recordingRef.current && !recordingRef.current.failed, []);

  // Delete draft from server. Without options: every draft of the place.
  // `keepingId`: an older edit on offer stays; only this form's own row
  // goes (none yet: nothing is deleted). `shownIds`: this form's own row
  // and these (the rows the form showed, after an edit's Save, #799
  // review); a row it never showed stays.
  const deleteDraft = useCallback(async ({ keepingId = null, shownIds = null } = {}) => {
    // Block new autosaves first, so none can start while we wait below
    deletingRef.current = true;
    // Clear any pending saves
    pendingContentRef.current = null;
    draftTextRef.current = null;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }

    try {
      // Wait for a save already on the wire; the DELETE must reach the
      // server after it. The save never rejects, so a failed save does not
      // skip the DELETE.
      if (inFlightSaveRef.current) {
        await inFlightSaveRef.current;
      }
      let params = buildParams();
      if (keepingId != null) {
        const own = savedIdRef.current;
        if (own == null || own === keepingId) return;
        params += `&draft_id=${own}`;
      } else if (shownIds) {
        const ids = [...new Set([savedIdRef.current, ...shownIds].filter((id) => id != null))];
        if (ids.length === 0) return;
        params += ids.map((id) => `&draft_id=${id}`).join('');
      }
      await api.delete(`/drafts/?${params}`);
      savedIdRef.current = null;
      setDraft(null);
      setLastSaved(null);
    } catch (err) {
      if (err.response?.status !== 404) {
        console.error('Error deleting draft:', err);
      }
      // Even on error, clear local state
      setDraft(null);
      setLastSaved(null);
    } finally {
      deletingRef.current = false;
    }
  }, [buildParams]);

  return {
    draft,
    noDraft,
    isLoaded,
    saveDraft,
    saveDraftNow,
    saveChosen,
    beginRecording,
    nameRecording,
    endRecording,
    recordingFailed,
    isRecording,
    holdDraft,
    deleteDraft,
    lastSaved,
    isSaving,
    loadError
  };
}
