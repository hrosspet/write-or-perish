import { useState, useEffect, useCallback, useRef } from 'react';
import api from '../api';
import { draftAndRecording } from '../utils/leftRecording';
import { placeOf, putUnderWay, underWayAt } from '../utils/openForms';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { choiceOnTheWay, saveForRecording, stricterThan } from '../utils/recordingSettings';
import {
  besides, change, enter, holdUnder, isUnsaved, leave, newWriting, note, save, saveNow, settle, versionsHere,
} from '../utils/unsavedDrafts';
import { forgetOthers, forgetUnder, writtenUnder } from '../utils/writtenUnder';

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
 * person writes, deleted when the text was sent or discarded. What the server
 * doesn't have yet outlives the form (utils/unsavedDrafts).
 *
 * Several forms can be open at one place, on this page and elsewhere. So each
 * one names itself, counts its changes and says which stored draft it goes on
 * with; the server then never overwrites or deletes a text for a form that
 * hasn't shown it (docs/DRAFTS.md).
 *
 * @param {Object} options - Draft options
 * @param {number} options.nodeId - Node ID if editing an existing node
 * @param {number} options.parentId - Parent node ID if creating a new child node
 * @param {number} options.userId - The account the form is opened in
 * @param {number} options.debounceDelay - Debounce delay for typing (default: 1000)
 * @param {string} options.baseContent - Editing: the entry's text the form was
 *   opened on, sent with each autosave (#799). The server marks a draft whose
 *   base is no longer the entry's text as older than the entry.
 * @param {Object} options.chosenRef - Ref to the settings the person chose by
 *   hand for this draft, each only once chosen ({ privacy_level, ai_usage }),
 *   also those a draft brought back (A.245).
 * @param {Function} options.settings - What each save says of the two.
 * @param {Function} options.under - A new entry: what the form shows where the
 *   person chose nothing (utils/writtenUnder).
 * @param {Object} options.sessionRef - Ref to the session of the recording
 *   whose text the form holds, else null: its text is saved in its own draft.
 * @returns {Object} - { draft, recording, noDraft, saveDraft, deleteDraft, lastSaved, isSaving, loadError }
 *   recording: the one the form offers (utils/leftRecording), else null.
 *   noDraft: the server answered that the place has none; false while its
 *   answer is on the way and when the draft could not be read.
 *   loadError: the draft could not be asked for; it is asked for again.
 */
export function useDraft(options = {}) {
  const {
    nodeId = null,
    parentId = null,
    userId = null,
    debounceDelay = 1000,
    baseContent = null,
    chosenRef = null,
    settings = null,
    under = null,
    sessionRef = null
  } = options;

  const [draft, setDraft] = useState(null);
  const [recording, setRecording] = useState(null);
  const [lastSaved, setLastSaved] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [isLoaded, setIsLoaded] = useState(false);
  const [noDraft, setNoDraft] = useState(false);

  const place = placeOf({ nodeId, parentId });
  // What a save says besides the text.
  const moreRef = useRef(null);
  moreRef.current = () => ({
    node_id: nodeId,
    parent_id: parentId,
    ...(nodeId && typeof baseContent === 'string' && { base_content: baseContent }),
    ...settings?.(),
    ...(sessionRef?.current && { session_id: sessionRef.current }),
  });
  const underRef = useRef(null);
  underRef.current = under;
  const [form] = useState(() => ({
    more: () => moreRef.current(),
    under: () => underRef.current?.(),
    onSaving: setIsSaving,
    onSaved: ({ updated_at }) => setLastSaved(utcDate(updated_at)),
  }));
  // This form's text and what it knows of its draft. When it opens it can take
  // over what a closed form left, and when it is closed the next one can do so.
  const [own] = useState(() => newWriting(place, userId, form));
  const writingRef = useRef(own);
  const debounceTimerRef = useRef(null);
  // The recording whose text is still to come into the form ({ sessionId,
  // has, chosen, failed }), else null. `sessionId` is null until the server
  // has given it; `has`: its settings; `chosen`: those of them that the person
  // chose here since it began; `failed`: its text doesn't come any more, and
  // it waits at this place until the person takes it up again.
  const recordingRef = useRef(null);

  // Build query params for API calls
  const buildParams = useCallback((more = {}) => {
    const params = new URLSearchParams();
    if (nodeId) params.append('node_id', nodeId);
    if (parentId) params.append('parent_id', parentId);
    params.append('form_key', writingRef.current.key);
    Object.entries(more).forEach(([name, value]) =>
      [value].flat().forEach((one) => params.append(name, one)));
    return params.toString();
  }, [nodeId, parentId]);

  // Asks for the draft; `askAgain` is how the form asks once more.
  const askRef = useRef(() => {});
  useEffect(() => {
    const writing = enter(writingRef.current, form);
    writingRef.current = writing;
    if (isUnsaved(writing)) {
      // Left by a form that was closed here: it is this one's text now, and
      // for the server this is the same form.
      setDraft({
        ...writing.kept, content: writing.text, version: writing.version, unsaved: true,
        under: writing.under,
      });
      setIsLoaded(true);
    }

    let closed = false;
    let timer = null;
    let wait = FIRST_RETRY_MS;
    // The connection came back while a question was on its way.
    let isBack = false;
    // What the server has here. *version*: of the draft this form went on
    // with when it asked. A text that the form has already isn't shown again,
    // nor is the recording it came from.
    const take = (data, version) => {
      const found = draftAndRecording(data);
      const isHere = (one) => one && ((version && one.version === version)
        || (one.session_id && one.session_id === sessionRef?.current));
      setDraft(isHere(found.draft) ? found.draft.older_draft || null : found.draft);
      setRecording(isHere(found.recording) ? null : found.recording);
      setLoadError(false);
    };
    const ask = async () => {
      clearTimeout(timer);
      timer = null;
      isBack = false;
      const earlier = underWayAt(place);
      if (earlier) await earlier;
      if (closed) return;
      const { version } = writing;
      try {
        // The key tells the server which recordings are this page's.
        const { data } = await api.get(
          `/drafts/?${buildParams({ device_key: RECORDING_DEVICE_KEY })}`);
        if (closed) return;
        take(data, version);
      } catch (err) {
        if (closed) return;
        if (err.response?.status === 404) {
          // No draft exists - this is fine. A recording can be open elsewhere.
          take(err.response.data, version);
          setNoDraft(true);
          if (place === 'new') forgetOthers(writing.user, versionsHere());
        } else {
          console.error('Error loading draft:', err);
          setLoadError(worthAsking(err));
          if (worthAsking(err)) {
            timer = setTimeout(ask, isBack ? 0 : wait);
            wait = Math.min(wait * 2, LONGEST_RETRY_MS);
          }
        }
      } finally {
        if (!closed) setIsLoaded(true);
      }
    };
    const askNow = () => { if (timer) ask(); else isBack = true; };
    window.addEventListener('online', askNow);
    askRef.current = ask;
    ask();

    return () => {
      closed = true;
      clearTimeout(timer);
      window.removeEventListener('online', askNow);
      clearTimeout(debounceTimerRef.current);
      leave(writing);
    };
  }, [buildParams, place, form, sessionRef]);
  const askAgain = useCallback(() => askRef.current(), []);

  // Another form at the place has taken the text over since this one was closed.
  const isTaken = useCallback(() => writingRef.current.form !== form, [form]);

  // The form's text as it is now, or the same text with another setting.
  const setText = useCallback((content) => {
    clearTimeout(debounceTimerRef.current);
    if (!isTaken()) change(writingRef.current, content);
  }, [isTaken]);

  // Debounced save function (called when user types)
  const saveDraft = useCallback((content) => {
    setText(content);
    debounceTimerRef.current = setTimeout(() => {
      if (isUnsaved(writingRef.current)) save(writingRef.current);
    }, debounceDelay);
  }, [setText, debounceDelay]);

  // Saves `content` now, without waiting for the debounce (an edit Save was
  // refused, #799 review: another device's Save may have deleted this
  // form's draft, and the text must outlive a reload).
  const saveDraftNow = useCallback((content) => {
    setText(content);
    return saveNow(writingRef.current);
  }, [setText]);

  // The form shows this draft: its text is the form's now, and the next save
  // goes on in it. Returns what a new entry's text was written under here (null:
  // not known); the form then says what it is under now (holdDraftUnder).
  const holdDraft = useCallback((loaded) => {
    const writing = writingRef.current;
    const its = place !== 'new' ? null
      : loaded.under || writtenUnder(writing.user, loaded, besides(writing, loaded.id));
    Object.assign(writing, {
      text: loaded.content, version: loaded.version || null, id: loaded.id, kept: null,
    });
    if (loaded.updated_at) setLastSaved(utcDate(loaded.updated_at));
    return its;
  }, [place]);

  // What the form shows where nothing was chosen has changed, or its text was
  // taken from a draft. Nothing is saved for that at the server: the text can
  // have been sent or changed on another device meanwhile.
  const holdDraftUnder = useCallback(() => {
    if (!isTaken()) holdUnder(writingRef.current, form.under());
  }, [form, isTaken]);

  // What was chosen goes to the recording's own draft. *beside*: it was chosen
  // for another text, as it may be once the recording's doesn't come any more:
  // then only what is stricter than what the recording has. It can have got
  // something stricter elsewhere since, so the server compares once more.
  const saveForIt = useCallback((chosen, { beside } = {}) => {
    const recording = recordingRef.current;
    const onlyStricter = !!(beside || recording.failed);
    const more = onlyStricter ? stricterThan(recording.has, chosen) : chosen;
    if (!Object.keys(more).length) return;
    recording.has = { ...recording.has, ...more };
    if (recording.sessionId) saveForRecording(recording.sessionId, more, { onlyStricter });
  }, []);

  // Saves `chosen`, a setting the person just chose, at once with the draft's
  // text. While the form dictates, or before the text is in, there is no text
  // to save yet: then it goes to the recording's own draft (A.245), which is
  // what is taken up when the page was left. Without either there is nothing
  // to keep yet: the first text typed takes it along.
  const saveChosen = useCallback((chosen) => {
    if (writingRef.current.text) saveDraftNow(writingRef.current.text);
    const recording = recordingRef.current;
    const held = sessionRef?.current;
    if (recording) {
      recording.chosen = { ...recording.chosen, ...chosen };
      // Only this one: what was chosen before is there or on its way, and may
      // have been followed by something stricter on another device. Without a
      // session nameRecording sends them all.
      saveForIt(chosen);
    // Once the text is in, only an earlier choice that is still on its way
    // there is followed by this one: it must not be the last to arrive.
    } else if (choiceOnTheWay(held)) saveForRecording(held, chosen);
  }, [saveDraftNow, saveForIt, sessionRef]);

  // A recording begins with the settings `has`, or one left behind is turned
  // into text. Its session may come later (nameRecording). endRecording: its
  // text is in the form, which saves it with what was chosen, or another tab
  // has it: the form lets go of it. What was chosen before that still arrives
  // (utils/recordingSettings).
  const beginRecording = useCallback((sessionId, has) => {
    const last = recordingRef.current;
    // Taken up again after its text didn't come: it got more since.
    const again = last?.failed && last.sessionId === sessionId;
    recordingRef.current = {
      sessionId, has: again ? last.has : has, chosen: {}, failed: false,
    };
  }, []);
  const nameRecording = useCallback((sessionId) => {
    const recording = recordingRef.current;
    if (!recording) return;
    recording.sessionId = sessionId;
    saveForIt(recording.chosen);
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
      saveForIt({ ...chosenRef?.current });
    }
  }, [saveForIt, endRecording, chosenRef]);
  // Is a recording's text still to come into the form?
  const isRecording = useCallback(
    () => !!recordingRef.current && !recordingRef.current.failed, []);

  // What the form knows of its draft at this moment: Send and "Discard
  // draft" delete that, not what is written after. `draft_id` is for a server
  // from before, which reads nothing else.
  const present = useCallback(() => {
    const { key, revision, version, id } = writingRef.current;
    return {
      form_key: key, revision,
      shown: version ? [version] : [], draft_id: id ? [id] : [],
    };
  }, []);

  // The text the form had at `revision` (present(), when Send was pressed)
  // was saved as an entry, or is discarded: its draft goes, and the stored
  // drafts in `shown` unless somebody changed them since. Without `sent`: the
  // text as it is now, if this form still has it. What was written after that
  // stays, here and there. `entryId`: the entry a new text was saved as; the
  // server then also deletes an earlier state of it that lies there.
  const deleteDraft = useCallback((sent, entryId) => {
    if (!sent && isTaken()) return Promise.resolve();
    const { revision, shown, draft_id } = sent || present();
    // The recording it is the text of goes too. One that was sent is part of
    // the entry already.
    const session_id = (!sent && sessionRef?.current) || null;
    const writing = writingRef.current;
    // Nothing was written here since the last deletion, or at all, and no
    // draft or recording was taken over.
    if (revision === writing.deleted && !shown.length && !draft_id.length
      && !session_id) return Promise.resolve();
    writing.deleted = revision;
    // What the text was written under is remembered until the server has deleted
    // the draft: without that, or changed on another device, it can come back.
    // One whose save was never answered has no version.
    const versions = [...shown];
    const forget = () => {
      if (place === 'new') forgetUnder(writing.user, versions.length ? versions : [null]);
    };
    const unchanged = () => writing.revision === revision;
    if (unchanged()) {
      if (writing.version) versions.push(writing.version); else note(writing);
      writing.text = null;
      writing.version = null;
      writing.id = null;
      settle(writing);
      clearTimeout(debounceTimerRef.current);
    }
    const request = (async () => {
      try {
        // Wait for a save already on the wire: reaching the server after the
        // DELETE, it would bring the draft back. A failed save does not skip
        // the DELETE.
        if (writing.request) await writing.request;
        await api.delete(`/drafts/?${buildParams({
          revision, shown, draft_id,
          ...(session_id && { session_id }),
          ...(entryId && { entry_id: entryId }),
        })}`);
        forget();
      } catch (err) {
        if (err.response?.status !== 404) console.error('Error deleting draft:', err);
        else if (!versions.length) forget();
      }
      if (unchanged()) {
        setDraft(null);
        setLastSaved(null);
      }
    })();
    putUnderWay(place, request);
    return request;
  }, [buildParams, place, present, isTaken, sessionRef]);

  // An older draft on offer beside the form's text: only that one goes.
  const discardOlder = useCallback(async (older) => {
    try {
      await api.delete(`/drafts/?${buildParams({
        ...(older.version && { shown: older.version }), draft_id: older.id,
      })}`);
    } catch (err) {
      if (err.response?.status !== 404) {
        console.error('Error discarding the older draft:', err);
      }
    }
  }, [buildParams]);

  return {
    draft,
    recording,
    noDraft,
    isLoaded,
    askAgain,
    saveDraft,
    saveDraftNow,
    saveChosen,
    beginRecording,
    saveForIt,
    nameRecording,
    endRecording,
    recordingRef,
    recordingFailed,
    isRecording,
    holdDraft,
    holdDraftUnder,
    present,
    deleteDraft,
    discardOlder,
    lastSaved,
    isSaving,
    loadError
  };
}
