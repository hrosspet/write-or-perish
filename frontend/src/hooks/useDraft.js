import { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';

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
 * @returns {Object} - { draft, elsewhere, fetchDraft, saveDraft, deleteDraft,
 *   lastSaved, isSaving, loadError }
 */
export function useDraft(options = {}) {
  const {
    nodeId = null,
    parentId = null,
    autoSaveInterval = 3000,
    debounceDelay = 1000,
    baseContent = null
  } = options;

  const [draft, setDraft] = useState(null);
  // A recording of this place that another tab or device holds (A.247)
  const [elsewhere, setElsewhere] = useState(null);
  const [lastSaved, setLastSaved] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [isLoaded, setIsLoaded] = useState(false);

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
  const baseContentRef = useRef(baseContent);
  baseContentRef.current = baseContent;

  // Build query params for API calls
  const buildParams = useCallback(() => {
    const params = new URLSearchParams();
    if (nodeId) params.append('node_id', nodeId);
    if (parentId) params.append('parent_id', parentId);
    return params.toString();
  }, [nodeId, parentId]);

  // What the server has for this place now: { draft, elsewhere }, each null
  // when there is none. The key tells it which recordings are this page's.
  // Its answer names the recording held elsewhere in `live_elsewhere`, also
  // when there is no draft; in Voice's list the same field marks it.
  const fetchDraft = useCallback(async () => {
    const params = new URLSearchParams(buildParams());
    params.append('device_key', RECORDING_DEVICE_KEY);
    const found = ({ live_elsewhere: held, ...draft } = {}) => ({
      draft, elsewhere: held ? { ...held, live_elsewhere: true } : null,
    });
    try {
      return found((await api.get(`/drafts/?${params}`)).data);
    } catch (err) {
      if (err.response?.status !== 404) throw err;
      // No draft exists - this is fine
      return { ...found(err.response.data), draft: null };
    }
  }, [buildParams]);

  // Load draft on mount
  useEffect(() => {
    const loadDraft = async () => {
      try {
        const loaded = await fetchDraft();
        setDraft(loaded.draft);
        setElsewhere(loaded.elsewhere);
        if (loaded.draft) {
          savedIdRef.current = loaded.draft.id ?? null;
          // Parse server timestamp as UTC (append Z if missing)
          const timestamp = loaded.draft.updated_at;
          const utcTimestamp = timestamp.endsWith('Z') ? timestamp : timestamp + 'Z';
          setLastSaved(new Date(utcTimestamp));
          setLoadError(null);
        }
      } catch (err) {
        console.error('Error loading draft:', err);
        setLoadError(err.response?.data?.error || 'Failed to load draft');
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
  }, [fetchDraft]);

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
        const response = await api.post('/drafts/', {
          content,
          node_id: nodeId,
          parent_id: parentId,
          ...(nodeId && typeof base === 'string' && { base_content: base }),
        });
        savedIdRef.current = response.data.id ?? savedIdRef.current;
        // Only update draft state on initial load, not on every save
        // This prevents unnecessary re-renders that cause cursor jumping
        // setDraft(response.data);

        // Parse server timestamp as UTC (append Z if missing)
        const timestamp = response.data.updated_at;
        const utcTimestamp = timestamp.endsWith('Z') ? timestamp : timestamp + 'Z';
        setLastSaved(new Date(utcTimestamp));
        // Keep newer text typed while this request was in flight
        if (pendingContentRef.current === content) {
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
  }, [nodeId, parentId]);

  // Debounced save function (called when user types)
  const saveDraft = useCallback((content) => {
    // Store the pending content
    pendingContentRef.current = content;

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
    elsewhere,
    isLoaded,
    fetchDraft,
    saveDraft,
    saveDraftNow,
    deleteDraft,
    lastSaved,
    isSaving,
    loadError
  };
}
