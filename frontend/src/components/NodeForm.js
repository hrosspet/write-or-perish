import React, { useState, useRef, forwardRef, useImperativeHandle, useEffect, useCallback } from "react";
import { flushSync } from "react-dom";
import { useAsyncTaskPolling } from "../hooks/useAsyncTaskPolling";
import { useDraft } from "../hooks/useDraft";
import usePersistedToggle from "../hooks/usePersistedToggle";
import { useUser } from "../contexts/UserContext";
import StreamingMicButton from "./StreamingMicButton";
import PrivacySelector from "./PrivacySelector";
import RegenerateTtsDialog from "./RegenerateTtsDialog";
import ApplyToRepliesDialog from "./ApplyToRepliesDialog";
import SplitContentDialog, { NODE_CHAR_CAP } from "./SplitContentDialog";
import PublicReplyDialog, { PUBLIC_REPLY_ACK_KEY } from "./PublicReplyDialog";
import { CircleReplyDialog } from "./CircleDialogs";
import {
  NO_READERS_MESSAGE, READERS_CHANGED_MESSAGE, answeredByLoore, replyAckKey,
  replyAudienceNames, sameNames, shareButtonLabel, splitNames,
} from "../utils/circles";
import QuotesNotPublicDialog from "./QuotesNotPublicDialog";
import {
  AUTO_GENERATE_OFF_HINT, isSharedPrivacy, quotesNotPublicError,
} from "../utils/sharedThread";
import { useOnlineStatus } from "../hooks/useOnlineStatus";
import { useToast } from "../contexts/ToastContext";
import RecoveryBanner from './RecoveryBanner';
import { replySkippedForLength } from "../utils/threadLength";
import { llmRequestErrorToast } from "../utils/llmRequestError";
import api from "../api";
import { uploadFileInChunks } from "../utils/chunkedUpload";
import {
  isSpendBlocked, notifySpendBlocked, isSpendCapError, spendCapToastMessage,
} from "../utils/spendCap";
import { noteSkippedReply } from "../utils/subscription";
import useSubmitShortcut from "../hooks/useSubmitShortcut";
import { NEWER_ENTRY_EDIT_MESSAGE, isContentChanged } from "../utils/markdown";
import {
  DraftNotCheckedNotice, NewerVersionNotice, OlderDraftBox, SavedMeanwhileNotice,
} from "./NewerVersionNotice";
import { accountAiOff } from "../utils/aiUsage";
import DeleteConfirmDialog from "./DeleteConfirmDialog";
import { WORDS_AT_THE_END, withLateWords } from "../utils/lateWords";
import { discardRecording, recordingText } from "../utils/leftRecording";
import { choiceOnTheWay, strictestOf } from "../utils/recordingSettings";
import { AUDIO_ARRIVED } from "../utils/unsentAudio";
import { forgetSendKey, isRecordingClosed, placeKey, sendKeyFor } from "../utils/sendKey";
import askOnce from "../utils/askOnce";
import { keepReaders, keptReaders } from "../utils/draftReaders";
import { addForm, formsAt, moment, placeOf } from "../utils/openForms";

// HEURISTIC (A.241): "Discard draft" asks first for a text longer than this.
export const ASK_BEFORE_DISCARD_CHARS = 200;

// The privacy levels a new entry may start from: what both /nodes/ and
// /textmode/start take (Circles is not offered; /textmode/start refuses
// it).
const NEW_ENTRY_PRIVACY = ["private", "public"];

// Why Record and Upload are off with AI usage None, in a form that hides
// the AI usage control (no craft mode): the place the person can change it.
export const AUDIO_NEEDS_AI_ACCOUNT =
  "Set Default AI usage on the Account page to Chat or Train to record or upload audio — transcription needs AI access.";
// Above Send when the privacy control is hidden and the new entry will be
// public (Peter, 2026-12-11: "yes pls"). A new entry starts Private or
// Public only, so this is the one sentence; Private gets none.
export const ENTRY_WILL_BE_PUBLIC = "This entry will be public.";
const RECOVERING = "Transcribing recovered audio...";
const privacyLineStyle = {
  fontFamily: "var(--sans)",
  fontWeight: 300,
  fontSize: "0.85rem",
  lineHeight: 1.5,
  color: "var(--text-secondary)",
  margin: "8px 0 0",
};
const recordingNoteStyle = { ...privacyLineStyle, margin: "0 0 8px" };

// The settings a loaded draft brings: only those chosen for it.
const ownSettings = ({ privacy_level, ai_usage }) => ({
  ...(privacy_level && { privacy_level }),
  ...(ai_usage && { ai_usage }),
});

// `onSuccess(data, sendKey)`: the entry is saved, and the page closes the form
// and goes on to it. `onSavedMeanwhile(data, sendKey)`, optional, is called
// instead when a form at this place stays open because its text was changed
// after Send (#1014): the page does what the saved entry needs (its automatic
// reply) and stays where it is.
const NodeForm = forwardRef(
  (
    { parentId, onSuccess, onSavedMeanwhile, hideSubmit, initialContent, editMode = false, nodeId, initialPrivacyLevel, initialAiUsage, detachPrompt, hidePowerFeatures = false, placeholder, onSubmitOverride, uploadReplyOptions, compact = false, hideAudioUpload = false, allowAgenticPrompt = false, hasGeneratedTts = false, hasChildren = false, aiReply = false, parentPrivacyLevel, parentReplyAiUsage, parentEdits = 0, parentOwnedByViewer, trainRefused = false },
    ref
  ) => {
    const { user, refreshAccountDefaults } = useUser();
    const isOnline = useOnlineStatus();
    const { addToast } = useToast();
    const [content, setContent] = useState(initialContent || "");
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(false);
    const [uploadedNodeId, setUploadedNodeId] = useState(null);
    const [uploadProgress, setUploadProgress] = useState(0);
    const [isUploading, setIsUploading] = useState(false);
    const [hasDraft, setHasDraft] = useState(false);
    const [confirmDiscard, setConfirmDiscard] = useState(false);
    // When editing an entry that has generated TTS, ask whether to keep or
    // regenerate the now-stale audio before saving (#66).
    const [showTtsDialog, setShowTtsDialog] = useState(false);
    // Editing a node that has replies and changing its privacy / AI usage:
    // ask whether the change is for this node only or also for the user's
    // replies below it, before saving. pendingResumeRef carries the TTS
    // choice already made so the resumed save keeps it.
    const [showScopeDialog, setShowScopeDialog] = useState(false);
    const pendingResumeRef = useRef({});

    // Per-entry character cap: oversized new entries are split
    // server-side into serially connected entries after explicit
    // consent (paste or submit opens the dialog). pendingPaste holds
    // paste text awaiting that consent.
    const [showSplitDialog, setShowSplitDialog] = useState(false);
    const [showPublicReplyDialog, setShowPublicReplyDialog] = useState(false);
    // Parent's privacy, tracked whenever replying — drives the public-reply
    // consent dialog (#228). Independent of the inherit-defaults effect.
    // A reply starts from the level the page already holds for the parent
    // (parentPrivacyLevel), so a send before the form's own request for
    // the parent answers, or after it failed, uses the parent's level and
    // not the account's default.
    const [parentPrivacy, setParentPrivacy] = useState(
      (!editMode && parentId && parentPrivacyLevel) || null);
    // Is the parent the user's own (they wrote it, or asked for the AI
    // reply)? From the form's own request for the parent once it
    // answers, before that from the page (parentOwnedByViewer). Under a
    // public parent of the user's own the reply may be Private or
    // Circles (Peter, 2026-11-24: "they should adhere to the form's
    // selection"); under someone else's it is public (#228).
    const [parentOwnerId, setParentOwnerId] = useState(undefined);
    const parentOwned = parentOwnerId !== undefined
      ? !!user && parentOwnerId === user.id
      : !!parentOwnedByViewer;
    const [pendingPaste, setPendingPaste] = useState(null);
    const [splitAcknowledged, setSplitAcknowledged] = useState(false);

    // Circles. `audience` is what the author picked for an entry of
    // their own (circles + names for this entry only); `audienceInfo`
    // is who that resolves to (CircleAudiencePicker reports it).
    // `threadAudience` is set instead when the node is a reply in a
    // shared thread: its readers are the thread's, named before sending.
    const circlesOn = !!user?.circles_enabled;
    const [audience, setAudience] = useState({ circleIds: [], namesText: '' });
    const [savedAudienceKey, setSavedAudienceKey] = useState(null);
    // Editing: the names the entry was shared with when the form opened.
    // The save sends them, so a person who left since is not named again
    // by a form that still lists them (the server leaves them off).
    const [startedNames, setStartedNames] = useState(null);
    const [audienceInfo, setAudienceInfo] = useState(
      { readers: [], error: '', pending: false, circles: [] });
    const [threadAudience, setThreadAudience] = useState(null);
    // Raised to have the picker look the typed names up now (the check
    // before sharing found readers its sentence did not name).
    const [audienceCommitSignal, setAudienceCommitSignal] = useState(0);
    // A reply under the user's own node that only they read, in a thread
    // someone else shared (GET /nodes/<parent> reply_only_private).
    const [replyOnlyPrivate, setReplyOnlyPrivate] = useState(false);
    // An entry of the user's own that has something above it in its
    // thread. Sharing the entry shares only the entry; `sharePath` is
    // the box "Share also the discussion leading up to this node?",
    // which shares everything from the start of the thread down to it.
    // `threadPath` is { count, shared } from GET /nodes/<id>/audience
    // when editing, { shared: false } for a new reply under the user's
    // own node in a thread that is not shared, and null when there is
    // nothing above the node (then the box is not offered).
    const [threadPath, setThreadPath] = useState(null);
    const myId = user?.id;
    const myUsername = user?.username;
    const [sharePath, setSharePath] = useState(false);
    // "Loore reads only this thread": the tick now, and as it was saved.
    const [threadOnly, setThreadOnly] = useState(false);
    const [savedThreadOnly, setSavedThreadOnly] = useState(false);
    // Editing an AI reply: what Loore wrote it with, in one sentence.
    const [writtenWith, setWrittenWith] = useState(null);
    const [pickerKey, setPickerKey] = useState(0);
    const [showCircleReplyDialog, setShowCircleReplyDialog] = useState(false);
    const audienceKey = (a) =>
      `${[...(a.circleIds || [])].sort().join(',')}|${splitNames(a.namesText).map((n) => n.toLowerCase()).sort().join(',')}`;

    // A new top-level entry (a new thread) starts from the account's
    // defaults, with or without craft mode: the simplified form sends
    // them, and the full form's selectors start at them (Peter,
    // 2026-12-14: "the account defaults are always taken in this
    // simplified view"; "in the craft mode the visible settings should
    // also be populated from account defaults, not from last setting
    // used"). Nothing is remembered from an earlier entry. An edit shows
    // the entry's own settings (initialPrivacyLevel / initialAiUsage) and a
    // reply follows the thread it replies to (parentId, below).
    const newEntry = !editMode && !parentId
      && !initialPrivacyLevel && !initialAiUsage;

    // Privacy: the entry's own (edit), else the parent's as the page holds
    // it (a reply; the form's request for the parent updates it), else the
    // account's default, else Private. An account default the Account page
    // cannot set (Circles, only through the API) is not used: a new entry
    // starts Private or Public, nothing else (/textmode/start refuses
    // Circles).
    const [privacyLevel, setPrivacyLevel] = useState(
      initialPrivacyLevel
      || (!editMode && parentId && parentPrivacyLevel)
      || (NEW_ENTRY_PRIVACY.includes(user?.default_privacy_level) ? user.default_privacy_level : null)
      || "private"
    );
    // AI usage: the entry's own (edit), else what the page holds for replies
    // under the parent (the server's reply_ai_usage; the form's request for
    // the parent updates it), else the account's default, the person's
    // standing AI-interaction consent, else None.
    // While the account's Default AI usage is None a new thread starts at
    // None (Peter, 2026-12-14: "account ai usage None means no AI requests
    // go out"). A reply keeps its thread's setting and an edit the entry's
    // own mark, as before: the account's None alone stops every request,
    // and the thread works again once the account allows AI.
    const accountOff = accountAiOff(user);
    const [aiUsage, setAiUsage] = useState(
      (accountOff && !editMode && !parentId ? 'none' : null)
      || initialAiUsage
      || (!editMode && parentId && parentReplyAiUsage)
      || user?.default_ai_usage
      || "none"
    );
    // Whether this entry's text may go to a model: its own AI usage and the
    // account's. Every control that would start a request follows it.
    const aiOn = aiUsage !== 'none' && !accountOff;

    // What the form starts with, above: the entry's settings, the parent's
    // once they are in, or the account's defaults.
    const startRef = useRef({ privacy_level: privacyLevel, ai_usage: aiUsage });
    // What the user chose in the privacy / AI usage selector themselves,
    // each only once chosen: it wins over the start, also over the parent's
    // settings arriving later (the form's request for the parent, an edit of
    // the parent above). It belongs to the draft (A.245): saved with it, it
    // comes back when the form is opened again, and goes with it on Send and
    // "Discard draft".
    const chosenRef = useRef({});
    // What the words of recordings in the box were spoken under; null while
    // there are none. The form holds nothing more open than that (A.247), also
    // when what it starts with becomes more open meanwhile, unless the person
    // chooses it.
    const recordedRef = useRef(null);
    // A new entry: the strictest of the account's defaults that what the form
    // holds has been under (followDefaults, A.254); null: nothing but the start.
    // The same holds for it, but it isn't saved as if it had been chosen: this
    // device remembers it with the draft (utils/writtenUnder).
    const underRef = useRef(null);
    // Track streaming session ID when transcription completes (for "review before save" flow)
    // With draft-based streaming, no node exists until user explicitly saves
    const [streamingSessionId, setStreamingSessionId] = useState(null);
    // "Recover" was pressed: the recording's text is coming into the box.
    const [isRecoveringAudio, setIsRecoveringAudio] = useState(false);
    const sessionRef = useRef(null);
    // Until it is in, the form's text is the one typed before, which is not
    // saved as the recording's.
    sessionRef.current = isRecoveringAudio ? null : streamingSessionId;
    // What is said about that recording (by the server: a part that reached
    // Loore late); stands above the text.
    const [recordingNote, setRecordingNote] = useState(null);
    // The form's text is this recording's; null: no recording's any more.
    const holdRecording = useCallback((held) => {
      setStreamingSessionId(held?.session_id || null);
      setRecordingNote(held?.note || null);
    }, []);
    // The simplified form has no selectors, except for a draft that brought
    // a setting and for what was spoken or written under a stricter one than
    // the form starts with: the person sees what will be used and can change it.
    const [draftHasSettings, setDraftHasSettings] = useState(false);
    const [recordedStricter, setRecordedStricter] = useState(false);
    const showSelectors = !hidePowerFeatures || draftHasSettings || recordedStricter;
    const showSettings = useCallback(() => {
      const start = startRef.current;
      const atMost = strictestOf(start, underRef.current, recordedRef.current);
      const settings = { ...atMost, ...chosenRef.current };
      setPrivacyLevel(settings.privacy_level);
      setAiUsage(settings.ai_usage);
      setRecordedStricter(Object.keys(atMost).some((name) => atMost[name] !== start[name]));
    }, []);
    // The account's defaults can change while the form is open, in Account
    // or on another device (A.254): what was not picked here follows them,
    // but a form that holds something takes only a stricter one, and so does
    // each one that takes its text on this device.
    const defaultPrivacy = NEW_ENTRY_PRIVACY.includes(user?.default_privacy_level)
      ? user.default_privacy_level : "private";
    const defaultAiUsage = user?.default_ai_usage || "none";
    const followDefaults = useCallback((isHeld) => {
      const before = startRef.current;
      const now = { privacy_level: defaultPrivacy, ai_usage: defaultAiUsage };
      startRef.current = now;
      if (isHeld) underRef.current = strictestOf(underRef.current, before);
      showSettings();
    }, [defaultPrivacy, defaultAiUsage, showSettings]);
    // What each save says of them: what was chosen, and both while there are
    // words of a recording in the text.
    const settingsUnder = useCallback(() => strictestOf(startRef.current, underRef.current), []);
    const settingsToSave = useCallback(() => ({
      ...(recordedRef.current && strictestOf(settingsUnder(), recordedRef.current)),
      ...chosenRef.current,
    }), [settingsUnder]);

    // "Agentic Reply" — attaches the textmode system prompt (profile +
    // recent + todo + prefs as context). ON by default wherever it is
    // offered (#261: a first message without it is the weakest possible
    // first impression, and a pre-loaded account only pays off on the
    // agentic path) and remembered in localStorage like Auto-generate, so
    // switching it off is respected while a fresh account starts agentic.
    const [useAgenticPrompt, setUseAgenticPrompt] = usePersistedToggle(
      'loore_agentic_reply', allowAgenticPrompt);

    // "Auto-generate" — does an LLM reply fire automatically on submit,
    // so the user doesn't have to click LLM Response manually on the
    // resulting node? Tied to the same `loore_auto_generate`
    // localStorage key that NodeDetail reads, so there's ONE preference
    // for "auto-generate after submit" across the app. Default true on
    // a fresh install. Orthogonal to Agentic Reply: if Agentic is ON
    // the LLM fires via /textmode/start regardless; if Agentic is OFF
    // and Auto-generate is ON we follow the /nodes/ POST with an
    // explicit /nodes/<id>/llm call.
    const [useAutoGenerate, setUseAutoGenerate] = usePersistedToggle(
      'loore_auto_generate', allowAgenticPrompt);
    // Something about to be public quoted an entry that isn't: the
    // server's answer ({ message, quoted }), shown as a dialog; nothing
    // was saved (Peter, 2026-11-12).
    const [quotesRefusal, setQuotesRefusal] = useState(null);
    // An edit's Save was refused: the entry changed since the form was
    // opened (#799). The form keeps the person's text and says what to do.
    const [newerVersion, setNewerVersion] = useState(false);
    // A draft that isn't the form's text (an unsaved edit written on an
    // older version of the entry, #761, #799; an older draft of the place,
    // #1014): offered below the editor, never loaded into it.
    const [olderDraft, setOlderDraft] = useState(null);
    // The entry a Send made while this form's text was changed (#1014), as
    // { id }: said above the settings until the next Send.
    const [savedMeanwhile, setSavedMeanwhile] = useState(null);
    // An edit form that stayed open so: the entry as that Send saved it,
    // which is what the form's text is an edit of from then on.
    const [savedEntry, setSavedEntry] = useState(null);
    const entryText = savedEntry ? savedEntry.content : initialContent;
    const entryPrivacy = savedEntry ? savedEntry.privacy_level : initialPrivacyLevel;
    const entryAiUsage = savedEntry ? savedEntry.ai_usage : initialAiUsage;

    // Draft auto-save hook
    const {
      draft,
      recording,
      noDraft,
      isLoaded: isDraftLoaded,
      loadError: draftNotChecked,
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
      present: presentDraft,
      deleteDraft,
      discardOlder,
      lastSaved,
      isSaving: isDraftSaving
    } = useDraft({
      nodeId: editMode ? nodeId : null,
      parentId: editMode ? null : parentId,
      userId: user?.id,
      // The entry's text the form was opened on: the draft records it, so
      // a draft written on an older version is offered, not loaded (#799).
      baseContent: editMode && typeof entryText === "string" ? entryText : null,
      chosenRef,
      settings: settingsToSave,
      under: newEntry ? settingsUnder : null,
      sessionRef,
    });

    // The forms at one place hear of each other's Send (utils/openForms):
    // what this one can be asked, as it is at the last render (below).
    const place = placeOf({ nodeId: editMode ? nodeId : null, parentId: editMode ? null : parentId });
    const formRef = useRef(null);
    useEffect(() => addForm(place, formRef), [place]);
    // True from the press of Send until its answer.
    const sendingRef = useRef(false);
    // When the person last changed something here.
    const changedRef = useRef(0);

    // This form's own key (utils/sendKey): the one it pressed Send with, or
    // the place's when the form takes the draft as its text (takeKey). Until
    // the entry is saved or the text discarded.
    const sendKeyRef = useRef(null);
    const [keyAtOpening] = useState(() => (editMode ? null : placeKey(parentId)));
    const takeKey = useCallback(() => {
      sendKeyRef.current = sendKeyRef.current || keyAtOpening;
    }, [keyAtOpening]);
    // The people a draft is to be shared with, chosen in this browser
    // (utils/draftReaders), as the form found them: the server keeps only the
    // level with the draft. They were chosen for one text, and are forgotten
    // with it: what comes into the form later is not for them.
    const readersAtOpeningRef = useRef(undefined);
    if (readersAtOpeningRef.current === undefined) {
      readersAtOpeningRef.current = circlesOn && !editMode && !initialPrivacyLevel
        ? keptReaders(parentId, myId) : null;
    }
    const forgetKey = useCallback(() => {
      sendKeyRef.current = null;
      readersAtOpeningRef.current = null;
      const others = formsAt(place).filter((form) => form !== formRef);
      others.forEach((form) => form.current.forgetReaders());
      // Another form's Send that is on the way may need the place's key, and
      // the people kept with it.
      if (!editMode && !others.some((form) => form.current.needsKey())) {
        forgetSendKey(parentId);
        keepReaders(parentId, myId, null);
      }
    }, [editMode, parentId, place, myId]);
    // Opened where no draft is: a key left there belongs to a text that is
    // gone. Not when Send was pressed before that answer came.
    useEffect(() => {
      if (noDraft && !sendKeyRef.current) forgetKey();
    }, [noDraft, forgetKey]);

    // Whom the picker names while nothing was chosen here: nobody, or the
    // people an edited entry is shared with (GET /audience).
    const readersAtStartRef = useRef({ circleIds: [], namesText: '' });
    const showReaders = useCallback((shown) => {
      setAudience({ circleIds: shown.circleIds, namesText: shown.namesText });
      setThreadOnly(!!shown.threadOnly);
      setSharePath(!!shown.sharePath);
      setPickerKey((k) => k + 1);
    }, []);

    const choose = (setting) => {
      chosenRef.current = { ...chosenRef.current, ...setting };
      changedRef.current = moment();
      showSettings();
      saveChosen(setting);
    };

    // Words of a recording are in the box, or its sound goes with what is
    // there ({ has, chosen }, useDraft). From now on the stricter one holds of
    // its settings and the form's, except where the person chose one since the
    // recording began. A choice from before was made for something else.
    const takeRecorded = useCallback((recording) => {
      const { has, chosen } = recording || {};
      const both = strictestOf(chosenRef.current, has);
      chosenRef.current = {
        ...Object.fromEntries(Object.keys(chosenRef.current).map((name) => [name, both[name]])),
        ...chosen,
      };
      recordedRef.current = strictestOf(recordedRef.current, has);
      showSettings();
    }, [showSettings]);

    // The settings of a recording as the server names it (*found*), with a
    // choice made on this page that is still on its way there. `recorded`, and
    // not what the form starts with where the draft's own say null: this page's
    // copy of the account, or of the entry above, can be older than the server's.
    const settingsOfRecording = useCallback((found) => {
      const own = { ...startRef.current, ...ownSettings(found), ...found.recorded };
      const has = { ...own, ...choiceOnTheWay(found.session_id, own) };
      if (has.privacy_level === "circles" && !circlesOn) has.privacy_level = "private";
      return has;
    }, [circlesOn]);

    // A draft's own choice (null: none was made), as the server answers it:
    // already the stricter one where the entry, the thread or the account
    // became stricter since (utils/draft_settings). What the user has chosen
    // in this form meanwhile was for an empty box: it counts where it is
    // stricter or where the draft has no choice, and is saved with the draft.
    // Circles comes with the people chosen in this browser, else with nobody
    // yet: then Send asks for them.
    const takeSettings = useCallback((loaded) => {
      const here = chosenRef.current;
      const own = ownSettings(loaded);
      const draftsOwn = { ...own, ...choiceOnTheWay(loaded.session_id, own) };
      if (draftsOwn.privacy_level === "circles" && !circlesOn) draftsOwn.privacy_level = "private";
      chosenRef.current = ownSettings(strictestOf(here, draftsOwn));
      if (chosenRef.current.privacy_level === "circles" && here.privacy_level !== "circles"
        && readersAtOpeningRef.current) showReaders(readersAtOpeningRef.current);
      recordedRef.current = null;
      if (loaded.session_id) takeRecorded({ has: settingsOfRecording(loaded) });
      else showSettings();
      setDraftHasSettings(Object.keys(draftsOwn).length > 0);
      const chosen = chosenRef.current;
      if (Object.keys(chosen).some((name) => chosen[name] !== draftsOwn[name])) saveChosen(chosen);
    }, [showSettings, takeRecorded, settingsOfRecording, saveChosen,
      showReaders, circlesOn]);

    // The dictation that runs or is being finished: the text that was in the
    // box before it, its own text as it came last, and whether some of it is
    // at the end that belongs elsewhere.
    const dictationRef = useRef({ typed: "", had: "", moved: false });

    // The form takes this draft as its text: its row, its key and the
    // settings chosen for it come along. The text of an ended recording keeps
    // its session, so that Send makes the entry of it, with its audio.
    const showDraft = useCallback((loaded) => {
      takeKey();
      setContent(loaded.content);
      holdRecording(loaded);
      setHasDraft(true);
      underRef.current = holdDraft(loaded);
      if (newEntry) holdDraftUnder();
      takeSettings(loaded);
    }, [takeKey, holdRecording, holdDraft, holdDraftUnder, newEntry, takeSettings]);

    // The box is emptied. While a recording runs or is turned into text, what
    // was chosen stays: its text comes into the form with that.
    const forgetSettings = useCallback(() => {
      recordedRef.current = null;
      if (!isRecording()) {
        chosenRef.current = {};
        setDraftHasSettings(false);
        showReaders(readersAtStartRef.current);
      }
      showSettings();
    }, [showSettings, showReaders, isRecording]);

    // Audio file upload state
    const [uploadedFile, setUploadedFile] = useState(null);
    const fileInputRef = React.useRef(null);
    // The text that was in the box when a file was chosen instead.
    const textBesideFileRef = useRef("");

    const textareaRef = React.useRef(null);

    // Track if streaming is in progress (set by StreamingMicButton callbacks)
    const [isStreamingRecording, setIsStreamingRecording] = useState(false);
    // Editing an entry that has an original recording (GET /audience).
    const [editHasRecording, setEditHasRecording] = useState(false);

    // Transcription polling (for non-streaming mode)
    const {
      status: transcriptionStatus,
      progress: transcriptionProgress,
      data: transcriptionData,
      error: transcriptionError,
      startPolling: startTranscriptionPolling
    } = useAsyncTaskPolling(
      uploadedNodeId ? `/nodes/${uploadedNodeId}/transcription-status` : null,
      { enabled: false }
    );

    // What the page has said of the parent since the form asked for it
    // itself: newer than the answer to that request.
    const pageSaidRef = useRef({});

    // With Circles an edit of the parent saved on the page can also change who
    // reads this thread: the form then asks for the parent again.
    const editsToAsk = circlesOn ? parentEdits : 0;

    // Goes up when an entry that was sent here has shared the discussion
    // above it, and the form stays open: its next text is a reply in a
    // shared thread.
    const [parentShared, setParentShared] = useState(0);
    // Fetch parent node privacy settings when creating a child node
    useEffect(() => {
      // Only fetch parent if we have a parentId and we're not in edit mode
      // and we haven't explicitly provided initial privacy settings
      if (parentId && !editMode) {
        pageSaidRef.current = {};
        api.get(`/nodes/${parentId}`)
          .then((response) => {
            const parent = response.data;
            setParentPrivacy(pageSaidRef.current.privacy_level || parent.privacy_level || "private");
            // A shared thread (Circles): the reply is read by its people.
            setThreadAudience(parent.audience || null);
            // The user's own node that only they read, in a thread
            // someone else shared: a reply under it is Only me (the
            // server refuses anything else there).
            const onlyMe = !!parent.reply_only_private;
            setReplyOnlyPrivate(onlyMe);
            // The user's own node, in a thread that is not shared: a new
            // entry under it can be shared together with what is above it.
            const parentIsMine = myId != null && (
              parent.user?.id === myId
              || (parent.node_type === "llm" && (parent.human_owner_username
                ? parent.human_owner_username === myUsername
                : parent.parent_user_id === myId)));
            setThreadPath(parentIsMine && !parent.audience && !onlyMe
              ? { shared: false } : null);
            // An AI reply belongs to the user who asked for it.
            setParentOwnerId((parent.node_type === "llm"
              ? parent.parent_user_id : parent.user?.id) ?? null);
            if (!initialPrivacyLevel && !initialAiUsage) {
              // Set privacy settings to match parent's settings. AI usage
              // is the backend's reply default (#362): the parent's, but
              // under a Read the thread's, since a Read's nodes are 'chat'
              // only for the tweets they quote. A selector the user has
              // already changed keeps their choice (the user's edit wins):
              // a Private picked before this answer arrives must not turn
              // Public, nor a None turn Chat.
              startRef.current = {
                privacy_level: parent.privacy_level || "private",
                ai_usage: parent.reply_ai_usage || parent.ai_usage || "none",
                ...pageSaidRef.current,
              };
              showSettings();
            }
          })
          .catch((err) => {
            console.error("Error fetching parent node:", err);
            // If we can't fetch parent, keep the defaults
          });
      }
    }, [parentId, editMode, initialPrivacyLevel, initialAiUsage, showSettings, myId, myUsername, editsToAsk, parentShared]);

    // The parent as the page holds it now: an edit of the parent while this
    // form is open (made public or private, set to None or back to Chat)
    // moves the reply's settings with it, and the public-reply dialog
    // follows, unless the user has chosen the reply's own. The AI usage is
    // that of replies under the parent: in a Glean thread the thread's, not
    // the read's own mark (reply_ai_usage). After an edit saved on the page
    // (parentEdits counts them) its values count also when they are the ones
    // it had before: the form's own request may have found others. The first
    // values come from that request, above; the text typed stays.
    const pageRef = useRef({});
    useEffect(() => {
      const before = pageRef.current;
      const now = {
        privacy_level: parentPrivacyLevel, ai_usage: parentReplyAiUsage, edits: parentEdits,
      };
      pageRef.current = now;
      if (editMode || !parentId || !('edits' in before)) return;
      const said = {};
      for (const name of ['privacy_level', 'ai_usage']) {
        if (now[name] && (now[name] !== before[name] || now.edits !== before.edits)) {
          said[name] = now[name];
        }
      }
      pageSaidRef.current = { ...pageSaidRef.current, ...said };
      if (said.privacy_level) setParentPrivacy(said.privacy_level);
      startRef.current = { ...startRef.current, ...said };
      showSettings();
    }, [parentPrivacyLevel, parentReplyAiUsage, parentEdits, parentId, editMode, showSettings]);

    // Replies under someone else's public node are public (#228): pin the
    // STATE, not just the display — a 'private' from the account's
    // default must never reach the submit path. Under a
    // public node of the user's own the reply starts at Public (the
    // parent's level) and the selector stays free.
    const publicParentLock = !editMode && parentPrivacy === "public"
      && !parentOwned;
    useEffect(() => {
      if (publicParentLock && privacyLevel !== "public") {
        setPrivacyLevel("public");
      }
    }, [publicParentLock, privacyLevel]);

    // A reply in a shared thread is "circles", read by the thread's
    // people (enforced server-side too): pin the state like the public
    // case above.
    useEffect(() => {
      if (!editMode && threadAudience && privacyLevel !== "circles") {
        setPrivacyLevel("circles");
      }
    }, [threadAudience, privacyLevel, editMode]);

    // Under the user's own Only-me node in someone else's shared thread
    // the reply is Only me: pinned like the cases above.
    useEffect(() => {
      if (!editMode && replyOnlyPrivate && privacyLevel !== "private") {
        setPrivacyLevel("private");
      }
    }, [replyOnlyPrivate, privacyLevel, editMode]);

    // Editing: what the entry is shared with now, to seed the picker; or,
    // for a reply in a shared thread, the thread's people.
    useEffect(() => {
      if (!editMode || !nodeId || !circlesOn) return;
      let alive = true;
      api.get(`/nodes/${nodeId}/audience`)
        .then((res) => {
          if (!alive) return;
          const path = res.data.thread_path || null;
          setThreadPath(path);
          setSharePath(!!path?.shared);
          readersAtStartRef.current.sharePath = !!path?.shared;
          setEditHasRecording(!!res.data.has_recording);
          setWrittenWith(res.data.written_with || null);
          const own = res.data.audience;
          if (own && own.is_entry && own.is_author) {
            const seeded = {
              circleIds: own.circle_ids || [],
              namesText: (own.usernames || []).map((n) => `@${n}`).join(', '),
            };
            setAudience(seeded);
            setSavedAudienceKey(audienceKey(seeded));
            setThreadOnly(!!own.reads_only_thread);
            setSavedThreadOnly(!!own.reads_only_thread);
            setStartedNames(own.usernames || []);
            setPickerKey((k) => k + 1);
            Object.assign(readersAtStartRef.current, seeded, {
              threadOnly: !!own.reads_only_thread });
          } else {
            setThreadAudience(res.data.thread_audience || (own && !own.is_entry ? own : null));
          }
        })
        .catch(() => { /* the picker starts empty */ });
      return () => { alive = false; };
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [editMode, nodeId, circlesOn]);

    // The "nobody could read this" refusal goes as soon as somebody can
    // (or the entry is no longer for circles): it must not stand beside
    // a button that says "Share with 3 people".
    const hasReaders = (audienceInfo.readers || []).length > 0;
    useEffect(() => {
      if (hasReaders || privacyLevel !== "circles") {
        setError((current) => (current === NO_READERS_MESSAGE ? "" : current));
      }
    }, [hasReaders, privacyLevel]);

    // A public (or circles) entry gets no automatic reply (Peter,
    // 2026-11-12): the toggle shows off and can't be turned on, and the
    // stored preference is left as the user set it for private entries.
    const autoGenerateLocked = isSharedPrivacy(
      publicParentLock ? "public" : privacyLevel);
    const autoGenerateOn = useAutoGenerate && !autoGenerateLocked;

    // A recording on offer above Send (#389, A.247): one left behind in this
    // place (reload, crash, navigating away mid-recording), or one that
    // another tab or device holds without sending audio. GET /drafts/ returns
    // no session that somebody is recording (#320). The user is asked first,
    // with the voice page's banner: Recover brings its transcript into the
    // box, Discard removes the recording, "Leave it there" only hides it.
    // Not while a dictation runs or its text is in the box: an entry has the
    // audio of one recording.
    const [offer, setOffer] = useState(null);
    const showOffer = offer && !streamingSessionId && !isStreamingRecording;
    // What became of the last press there, when it did not work.
    const [offerProblem, setOfferProblem] = useState(null);
    useEffect(() => {
      if (!isDraftLoaded) return;
      setOffer(recording && { ...recording, has: settingsOfRecording(recording) });
    }, [isDraftLoaded, recording, settingsOfRecording]);
    // Closed meanwhile: the recording stays at its place, with its text.
    const goneRef = React.useRef(false);
    useEffect(() => {
      goneRef.current = false;
      return () => { goneRef.current = true; };
    }, []);

    // The place's draft is in: it becomes the form's text, or it is offered
    // below. A recording that was left behind is neither: it is on offer above.
    const contentRef = React.useRef(content);
    contentRef.current = content;

    // Text, a recording (running, being turned into text, or its text), or an
    // audio file. An emptied box still has its draft: Undo brings the text back,
    // and so does opening it again.
    const isHeldRef = useRef(false);
    const isHeld = !!content.trim() || hasDraft || !!uploadedFile || !!streamingSessionId
      || isStreamingRecording || isRecoveringAudio || loading;
    isHeldRef.current = isHeld;
    const followsAccount = newEntry && !!user;
    useEffect(() => {
      if (!followsAccount) return;
      const holds = isHeldRef.current || isRecording();
      followDefaults(holds);
      if (holds) holdDraftUnder();
    }, [followsAccount, followDefaults, holdDraftUnder, isRecording]);
    // With nothing in it any more it starts again with what the account has now.
    useEffect(() => {
      if (isHeld || isRecording() || !underRef.current) return;
      underRef.current = null;
      showSettings();
    }, [isHeld, isRecording, showSettings]);
    const startsAnEntry = !editMode && !parentId;
    useEffect(() => {
      if (startsAnEntry) refreshAccountDefaults?.();
    }, [startsAnEntry, refreshAccountDefaults]);
    useEffect(() => {
      if (!isDraftLoaded || !draft) return;
      const typed = contentRef.current;
      // Something was begun here before the draft was in (#1014): a text, a
      // recording, a file, or a Send that waits. Both stay.
      const isBusy = (typed.trim() && typed !== (entryText || "") && typed !== draft.content)
        || isRecording() || uploadedFile || sendingRef.current;
      if (editMode && draft.older_than_entry) {
        // Written on an older version of the entry (#761, #799): loaded,
        // its Save would put the older text over the newer one. The form
        // keeps the entry's text and offers the draft below it.
        if (draft.content !== (entryText || "")) setOlderDraft(draft);
      } else if (draft.content && isBusy) {
        setOlderDraft(draft);
      } else {
        // Without a text it is a recording whose text isn't there yet.
        if (draft.content) showDraft(draft);
        // Under it lies another one, not sent and not discarded.
        setOlderDraft(draft.older_draft || null);
      }
    }, [isDraftLoaded, draft]); // eslint-disable-line react-hooks/exhaustive-deps

    // The dictation's text goes into the box as the person has it by now, and
    // they can go on typing there (utils/lateWords). Returns the box's text.
    const addWords = (has) => {
      const dictation = dictationRef.current;
      const { text, moved, shift } = withLateWords(contentRef.current, { ...dictation, has });
      dictationRef.current = { ...dictation, had: has, moved: dictation.moved || moved };
      const box = textareaRef.current;
      const caret = document.activeElement === box
        && [box.selectionStart, box.selectionEnd, box.scrollTop];
      // Now, and not with the next frame: a key pressed in between would put
      // the box's older text back.
      flushSync(() => {
        setContent(text);
        if (has && !dictation.had) takeRecorded(recordingRef.current);
      });
      if (caret) {
        box.setSelectionRange(shift(caret[0]), shift(caret[1]));
        box.scrollTop = caret[2];
      }
      if (moved) setRecordingNote(WORDS_AT_THE_END);
      return text;
    };

    // The last audio of a dictation that was left (a moment ago, or by an
    // earlier page) has reached Loore: it may be this place's.
    const hasRecordingRef = React.useRef(false);
    hasRecordingRef.current = isStreamingRecording || isRecoveringAudio || !!streamingSessionId;
    useEffect(() => {
      const onArrived = () => { if (!hasRecordingRef.current) askAgain(); };
      window.addEventListener(AUDIO_ARRIVED, onArrived);
      return () => window.removeEventListener(AUDIO_ARRIVED, onArrived);
    }, [askAgain]);

    const handleRecoverRecording = useCallback(async () => {
      const left = offer;
      setOffer(null);
      setOfferProblem(null);
      setIsRecoveringAudio(true);
      holdRecording(left);
      takeKey();
      beginRecording(left.session_id, left.has);
      // The text in the box stays: the transcript goes after it.
      const typedBefore = contentRef.current;
      const withTyped = (transcript) =>
        typedBefore.trim() ? `${typedBefore.replace(/\s+$/, '')}\n\n${transcript}` : transcript;

      const { text, recorded, problem, stays } = await recordingText(left, {
        userId: user?.id,
        // What was chosen here before counts for the recording too.
        onStart: () => saveForIt(chosenRef.current, { beside: true }),
        onText: (soFar) => setContent(withTyped(soFar)),
        isOver: () => goneRef.current,
      });
      if (goneRef.current) return;
      setIsRecoveringAudio(false);
      setOfferProblem(problem);
      if (text === null) {
        // The form doesn't get it: the box is as it was, and what is written
        // there is a text of its own.
        holdRecording(null);
        setContent(typedBefore);
        if (stays) {
          recordingFailed({ fatal: true });
          setOffer(left);
        } else {
          endRecording();
          askAgain();
        }
        return;
      }
      // Its settings come with it, as they are now: somebody may have changed
      // them since it was offered here, also after a choice made here (the
      // stricter one counts then). Not before: nobody can change the box until
      // then, and what was typed there has its own.
      const { chosen, ...taken } = recordingRef.current;
      const has = recorded ? settingsOfRecording({ ...left, recorded }) : taken.has;
      const both = recorded ? strictestOf(chosen, has) : chosen;
      // One made for Circles comes with its people, as a draft does (takeSettings).
      const here = chosenRef.current.privacy_level;
      const forCircles = has.privacy_level === "circles" && !typedBefore.trim();
      if (forCircles) chosenRef.current = { privacy_level: "circles", ...chosenRef.current };
      takeRecorded({
        has, chosen: Object.fromEntries(Object.keys(chosen).map((name) => [name, both[name]])),
      });
      if (forCircles && here !== "circles" && chosenRef.current.privacy_level === "circles"
        && readersAtOpeningRef.current) showReaders(readersAtOpeningRef.current);
      endRecording();
      // From now on in the recording's own draft, also what was typed beside
      // one without words.
      const whole = text ? withTyped(text) : typedBefore;
      setContent(whole);
      changedRef.current = moment();
      sessionRef.current = left.session_id;
      setHasDraft(true);
      if (whole.trim()) await saveDraftNow(whole);
      // Another recording can be there too.
      if (!goneRef.current) askAgain();
    }, [offer, holdRecording, takeKey, beginRecording, saveForIt, recordingFailed,
      endRecording, recordingRef, takeRecorded, settingsOfRecording, askAgain, saveDraftNow,
      showReaders, user?.id]);

    // Discard goes through the voice banner's path: it deletes the session,
    // its chunk records and its audio folder. Only this one recording.
    const handleDiscardRecording = useCallback(async () => {
      setOfferProblem(null);
      const refused = await discardRecording(offer.session_id);
      if (goneRef.current) return;
      setOfferProblem(refused);
      if (refused) return;
      setOffer(null);
      // Another recording can be there too.
      askAgain();
    }, [offer, askAgain]);

    // Handle discard draft: the text typed here. An older one on offer stays
    // (#766).
    const handleDiscardDraft = useCallback(() => {
      deleteDraft();
      setHasDraft(false);
      holdRecording(null);
      setOfferProblem(null);
      setSavedMeanwhile(null);
      forgetKey();
      // Reset content to initial value (empty for new nodes, original content for edit mode)
      setContent(entryText || "");
      // A recording's text that is still to come goes after that, all of it.
      dictationRef.current = { typed: entryText || "", had: "", moved: false };
      textBesideFileRef.current = "";
      forgetSettings();
    }, [deleteDraft, entryText, forgetKey, forgetSettings, holdRecording]);

    // "Discard" on the older draft: only that one goes; the form's text stays.
    const handleDiscardOlderDraft = useCallback(() => {
      discardOlder(olderDraft);
      setOlderDraft(null);
    }, [olderDraft, discardOlder]);

    // An entry of the author's own that is being shared with circles /
    // named people (not a reply in a shared thread, whose readers are
    // the thread's), and who these are.
    const sharesEntry = circlesOn && privacyLevel === "circles" && !threadAudience;
    const readers = sharesEntry ? { ...audience, threadOnly, sharePath } : null;
    const sameReaders = (one, other) => audienceKey(one) === audienceKey(other)
      && !!one.threadOnly === !!other.threadOnly && !!one.sharePath === !!other.sharePath;
    // Chosen by hand: a change like one of the text.
    const chooseReaders = (set) => (value) => {
      changedRef.current = moment();
      set(value);
    };

    // The sent text leaves the box: the page can stay on screen until the
    // entry's node loads (NodeDetailWrapper, useNodePrefetch), and it must
    // not be sendable twice. An edit keeps its text.
    const clear = () => {
      setHasDraft(false);
      if (editMode) return;
      setContent("");
      setUploadedFile(null);
      holdRecording(null);
      setOfferProblem(null);
      forgetSettings();
    };
    // What a form at this place is asked when what was sent at `sent`
    // (handleSubmit) is saved as an entry, in this form or in another one.
    formRef.current = {
      // Does its Send wait with a key? Once the entry is saved the key is
      // forgotten, though the automatic reply may still be asked for.
      needsKey: () => sendingRef.current && !!sendKeyRef.current,
      forgetReaders: () => { readersAtOpeningRef.current = null; },
      // Does it hold something else: changed after `sent`, or a recording
      // that becomes text?
      holdsAnother: (sent) => {
        if (isStreamingRecording || isRecoveringAudio) return true;
        if (changedRef.current < sent.at) return false;
        if (uploadedFile && uploadedFile !== sent.file) return true;
        const text = content.trim();
        return !!text && (text !== sent.content.trim()
          || Object.entries(chosenRef.current)
            .some(([name, value]) => value !== sent.settings[name])
          || !!(readers && sent.readers && !sameReaders(readers, sent.readers)));
      },
      // It does: its text and settings stay, for an entry (or an edit) of
      // their own, and it says what became of the first one. `stored`: an
      // edited entry's text now; a space around it isn't stored.
      stayOpen: (sent, entryId, stored = sent.content) => {
        // Not the key of a Send of its own that is on the way.
        if (!sendingRef.current) sendKeyRef.current = null;
        if (streamingSessionId === sent.sessionId) holdRecording(null);
        if (editMode) {
          setSavedEntry({ content: stored, ...sent.settings });
          startRef.current = sent.settings;
          chosenRef.current = Object.fromEntries(Object.entries(chosenRef.current)
            .filter(([name, value]) => value !== sent.settings[name]));
          setNewerVersion(false);
          // Circles: and whom that Send shared it with.
          readersAtStartRef.current = sent.readers || { circleIds: [], namesText: '' };
          setSavedAudienceKey(sent.readers && audienceKey(sent.readers));
          setSavedThreadOnly(!!sent.readers?.threadOnly);
          setStartedNames(sent.readers && splitNames(sent.readers.namesText));
          setThreadPath((path) => path && { ...path, shared: !!sent.readers?.sharePath });
        } else if (sent.readers?.sharePath) {
          setParentShared((n) => n + 1);
        }
        setError("");
        setSavedMeanwhile({ id: entryId });
      },
      // It doesn't: the same text goes here too.
      letGo: (sent) => {
        if (sent.file || content.trim() !== sent.content.trim()) return;
        deleteDraft();
        if (!sendingRef.current) sendKeyRef.current = null;
        clear();
      },
    };
    // The changed text is a draft at once: the first one's was deleted.
    useEffect(() => {
      if (savedMeanwhile && !sendingRef.current && !isStreamingRecording
          && !isRecoveringAudio && contentRef.current.trim()) {
        saveDraftNow(contentRef.current);
        setHasDraft(true);
      }
    }, [savedMeanwhile]); // eslint-disable-line react-hooks/exhaustive-deps

    // What was sent at `sent` is saved as `entryId` (`data.id` can be the
    // reply's). Unless a form at this place holds something else by now,
    // this one or one opened since, the page goes on (onSuccess).
    const succeed = (sent, data, { sendKey, entryId = data?.id } = {}) => {
      sendingRef.current = false;
      const forms = formsAt(place);
      const staying = forms.filter((form) => form.current.holdsAnother(sent));
      staying.forEach((form) => form.current.stayOpen(sent, entryId, data?.node?.content));
      forms.filter((form) => form !== formRef && !staying.includes(form))
        .forEach((form) => form.current.letGo(sent));
      // What was changed here since without being another text (a space) goes
      // too, also when this form was closed by then. Not beside a file.
      if (!sent.file && !formRef.current.holdsAnother(sent)) deleteDraft();
      if (!staying.includes(formRef)) clear();
      if (staying.length) {
        if (onSavedMeanwhile) onSavedMeanwhile(data, sendKey);
        return;
      }
      // An older edit of the entry's text before goes with the Save; one of
      // its present text is an edit of its own.
      if (editMode && olderDraft?.older_than_entry) discardOlder(olderDraft);
      // The key of the press, where the page asks for the reply (askOnce).
      if (sendKey) onSuccess(data, sendKey);
      else onSuccess(data);
    };
    // For the transcription effect below, which must not re-run when only
    // the caller's `onSuccess` changes: a page that re-renders while the
    // entry's node loads (WritePage's spinner) would otherwise handle the
    // same completed upload twice (its toasts shown twice).
    const succeedRef = useRef(succeed);
    useEffect(() => { succeedRef.current = succeed; });
    // What was sent with the file whose transcription is waited for.
    const uploadSentRef = useRef(null);

    // Auto-start polling when uploadedNodeId is set
    useEffect(() => {
      if (uploadedNodeId) {
        startTranscriptionPolling();
      }
    }, [uploadedNodeId, startTranscriptionPolling]);

    // Handle transcription completion
    useEffect(() => {
      if (transcriptionStatus === 'completed' && transcriptionData) {
        setLoading(false);
        // A text typed before the file was chosen was not sent: its draft
        // stays.
        // A Text-mode upload's reply (#342): land on the entry with
        // ?awaitLlm like a typed or recorded one, or say why it was skipped.
        (transcriptionData.warnings || []).forEach((w) => addToast(w, 10000));
        const normalizedData = {
          ...transcriptionData,
          id: transcriptionData.node_id,
          user_node_id: transcriptionData.node_id,
          ...(transcriptionData.llm_node_id
            && { awaitLlm: transcriptionData.llm_node_id }),
        };
        succeedRef.current(uploadSentRef.current, normalizedData);
        setUploadedNodeId(null);
      } else if (transcriptionStatus === 'failed') {
        setLoading(false);
        sendingRef.current = false;
        setError(transcriptionError || 'Transcription failed');
        setUploadedNodeId(null);
      }
    }, [transcriptionStatus, transcriptionData, transcriptionError, addToast]);

    const handleFileSelect = (event) => {
      const file = event.target.files[0];
      if (!file) return;

      // Validate file size (200 MB)
      const maxSize = 200 * 1024 * 1024;
      if (file.size > maxSize) {
        setError("File size must be under 200 MB");
        return;
      }

      // Validate file type
      const allowedTypes = ['audio/webm', 'audio/wav', 'audio/wave', 'audio/x-wav', 'audio/m4a', 'audio/x-m4a',
                           'audio/mp3', 'audio/mpeg', 'audio/mp4', 'audio/ogg', 'audio/flac', 'audio/aac', 'audio/x-aac'];
      const allowedExts = ['.webm', '.wav', '.m4a', '.mp3', '.mp4', '.mpeg', '.mpga', '.ogg', '.oga', '.flac', '.aac'];

      const fileExt = '.' + file.name.split('.').pop().toLowerCase();
      if (!allowedTypes.includes(file.type) && !allowedExts.includes(fileExt)) {
        setError("Invalid file type. Please upload an audio file (mp3, wav, m4a, webm, ogg, flac, aac)");
        return;
      }

      setError("");
      setUploadedFile(file);
      changedRef.current = moment();
      // Clear text content; "Remove" brings it back, also when another file
      // was chosen before.
      if (!uploadedFile) textBesideFileRef.current = content;
      setContent("");
    };

    // Kept with the draft (utils/draftReaders), once the person has chosen
    // who can read it and as long as there is a text or a recording. Kept
    // again when they went with the text that was sent and the form stays
    // open, and when they were chosen before the place said that it has no
    // draft (forgetKey).
    const hasDraftOfItsOwn = !!content.trim() || isStreamingRecording
      || !!streamingSessionId;
    useEffect(() => {
      if (editMode || !chosenRef.current.privacy_level) return;
      keepReaders(parentId, myId, sharesEntry && hasDraftOfItsOwn
        ? { ...audience, threadOnly, sharePath } : null);
    }, [editMode, parentId, myId, sharesEntry, hasDraftOfItsOwn, audience,
      threadOnly, sharePath, content, savedMeanwhile, noDraft]);
    // share_path goes along when the box is ticked (true), or when a
    // path that was shared is unticked (false: the server takes it back
    // to only the author). Otherwise it is left out.
    const audienceFields = () => ({
      circle_ids: audience.circleIds || [],
      circle_usernames: splitNames(audience.namesText),
      ...((threadOnly || savedThreadOnly)
        && { circle_reads_only_thread: threadOnly }),
      ...(editMode && startedNames && { circle_usernames_from: startedNames }),
      ...(threadPath && (sharePath || threadPath.shared)
        && { share_path: sharePath }),
    });
    const readersChanged = sharesEntry
      && savedAudienceKey !== audienceKey(audience);

    // An entry that an earlier press of Send shared stays shared as it is.
    // Whether that is what the form shows now: after a reload the person may
    // have chosen others, or have changed the entry elsewhere.
    const sharedAsChosen = async (id) => {
      try {
        const { data } = await api.get(`/nodes/${id}/audience`);
        const now = data.audience;
        return !!now && audienceKey(audience) === audienceKey({
          circleIds: now.circle_ids, namesText: (now.usernames || []).join(', ') })
          && !!now.reads_only_thread === threadOnly
          && !!data.thread_path?.shared === !!(threadPath && sharePath);
      } catch {
        return false;
      }
    };

    // The second step for entries created on a path that carries no
    // audience (a recording, an upload, a Text-mode start): until this
    // lands the entry is "circles" with nobody chosen, which only its
    // author reads. A refusal leaves it that way and says so; without
    // Loore's own answer the entry may be shared, and the form says that.
    // `saved` is the answer to the first step: its `audience_set` says that
    // nothing is left to share, as for an entry that an earlier press of
    // Send saved and shared (docs/SEND-ONCE.md). The key of the press is
    // forgotten only after this step: a page closed in between keeps the
    // draft and the key, and the next press finds the entry and shares it.
    const shareCreated = async (saved, createdId = saved?.id) => {
      if (!sharesEntry || !createdId) return;
      try {
        // This sets who reads the entry. An AI reply under a shared
        // entry is read by the same people (the server applies that).
        // `if_unset`: two forms can hold the entry of one press (closed and
        // opened again, Send), and only the first of them shares it.
        const before = saved?.audience_set || (await api.put(
          `/nodes/${createdId}/audience`, { ...audienceFields(), if_unset: true },
        )).data?.already_set;
        if (before && !(await sharedAsChosen(createdId))) {
          addToast('The entry is saved and was shared before. Open it to '
            + 'see who can read it.', 12000);
        }
      } catch (err) {
        const quotesErr = quotesNotPublicError(err);
        if (quotesErr) {
          // It quotes an entry not all of the chosen people can read:
          // the entry stays Only me, and the dialog names the quote.
          setQuotesRefusal({
            ...quotesErr,
            message: `The entry is saved and no other user can read it. ${quotesErr.message}`,
          });
          return;
        }
        if (!answeredByLoore(err)) {
          addToast('The entry is saved. Loore got no answer about sharing '
            + 'it. Open the entry to see who can read it.', 12000);
          return;
        }
        addToast(
          'The entry is saved and no other user can read it. Sharing it did '
          + `not work: ${err.response.data.error || err.message}`, 12000);
      }
    };

    const handleSubmit = async (event, regenerateTts, splitConfirmed, publicConfirmed, applyToReplies, circleConfirmed) => {
      event && event.preventDefault();
      // The moment of the press: what is changed while the readers are
      // checked, below, is changed after it.
      const pressed = { at: moment(), ...presentDraft() };
      // Validate: require content or audio
      if (!editMode && uploadedFile) {
        // Submit uploaded audio file
      } else if (!content.trim()) {
        setError("Content is required.");
        return;
      }

      // Editing an entry that has generated TTS and whose text actually
      // changed: ask whether to keep or regenerate the now-stale audio
      // before saving (#66). `regenerateTts` is undefined on the initial
      // submit (→ open the dialog) and a boolean once the user has chosen.
      if (
        editMode && nodeId && hasGeneratedTts && regenerateTts === undefined
        && content !== entryText
      ) {
        setShowTtsDialog(true);
        return;
      }

      // Circles: the readers are checked before anything is saved. A
      // name nobody has, or nobody in the audience, is refused with a
      // plain message (the server refuses it too).
      if (sharesEntry && !(editMode && !readersChanged
                           && entryPrivacy === "circles"
                           && savedAudienceKey !== null)) {
        try {
          const res = await api.post('/circles/audience-preview', {
            circle_ids: audience.circleIds || [],
            usernames: splitNames(audience.namesText),
            ...(editMode && nodeId && { node_id: nodeId }),
            // The text is checked too: it may not quote an entry one of
            // these people cannot read (409 quotes_not_shared); with the
            // discussion leading up to it, that discussion as well.
            ...(!uploadedFile && { content }),
            ...(!editMode && parentId && { parent_id: parentId }),
            ...(threadPath && sharePath && { share_path: true }),
          });
          const fresh = res.data.readers || [];
          if (!fresh.length) {
            setError(NO_READERS_MESSAGE);
            return;
          }
          // Nobody is shared with unless the sentence on the screen names
          // them: when the readers differ from the ones it names (a name
          // typed and not yet looked up, a lookup not back yet) the save
          // stops, and the sentence is brought up to date to be checked.
          if (!sameNames(audienceInfo.readers || [], fresh)) {
            setAudienceCommitSignal((n) => n + 1);
            setError(READERS_CHANGED_MESSAGE);
            return;
          }
        } catch (err) {
          const quotesErr = quotesNotPublicError(err);
          if (quotesErr) {
            // Nothing was saved: the form keeps its text and settings.
            setQuotesRefusal(quotesErr);
            return;
          }
          setError(err.response?.data?.error
            || "The readers could not be worked out. Try again.");
          return;
        }
      }

      // Changing privacy / AI usage on a node that has replies: ask whether
      // the change is for this node only or also for the user's replies.
      // `applyToReplies` is undefined on the initial submit (→ open the
      // dialog) and a boolean once the user has chosen.
      if (
        editMode && nodeId && hasChildren && applyToReplies === undefined
        && (
          (entryPrivacy != null && privacyLevel !== entryPrivacy)
          || (entryAiUsage != null && aiUsage !== entryAiUsage)
          || readersChanged
        )
      ) {
        pendingResumeRef.current = { regenerateTts };
        setShowScopeDialog(true);
        return;
      }

      // Per-entry character cap. New entries can split into serially
      // connected entries (server-side, after consent via the dialog);
      // edits and custom-submit conversations can't, so they get a
      // plain error instead.
      if (content.length > NODE_CHAR_CAP && !uploadedFile) {
        // A recorded transcript (streamingSessionId) saves through
        // save-as-node, which splits server-side, even on a custom-submit
        // page — only typed custom submits and edits get the hard error.
        if (editMode || (onSubmitOverride && !streamingSessionId)) {
          setError(
            `This entry is ${content.length.toLocaleString()} characters — ` +
            `above the ${NODE_CHAR_CAP.toLocaleString()}-character limit. ` +
            `Please move part of it into separate entries.`
          );
          return;
        }
        if (!splitAcknowledged && !splitConfirmed) {
          setShowSplitDialog(true);
          return;
        }
      }

      // Replying under a PUBLIC node with a public reply: under someone
      // else's node always (#228, enforced server-side too; the state is
      // pinned public by the effect above), under the user's own when
      // Public is chosen. Make the consent felt once — the dialog offers
      // don't-show-again.
      if (
        !editMode && parentPrivacy === "public"
        && (publicParentLock || privacyLevel === "public")
        && !publicConfirmed
        && localStorage.getItem(PUBLIC_REPLY_ACK_KEY) !== "true"
      ) {
        setShowPublicReplyDialog(true);
        return;
      }

      // Replying in a shared thread (Circles): name the people who will
      // see the reply, once per thread unless "Don't ask again". Nobody is
      // left to name when the others have left the thread.
      if (
        !editMode && !circleConfirmed
        && replyAudienceNames(threadAudience, user?.username).length > 0
        && localStorage.getItem(
          replyAckKey(threadAudience.entry_id, user?.id)) !== "true"
      ) {
        setShowCircleReplyDialog(true);
        return;
      }

      setLoading(true);
      setError("");
      setNewerVersion(false);
      setSavedMeanwhile(null);
      // What is sent now: the answer is for this, whatever the form holds by
      // then.
      const sent = {
        ...pressed, content, file: uploadedFile,
        // A file took the place of the recording's text.
        sessionId: uploadedFile ? null : streamingSessionId,
        settings: { privacy_level: privacyLevel, ai_usage: aiUsage }, readers,
      };
      sendingRef.current = true;
      try {
        let response;
        // The same key again after a lost answer (utils/sendKey).
        if (!editMode) sendKeyRef.current = sendKeyFor(parentId, sendKeyRef.current);
        const sendKey = editMode ? undefined : sendKeyRef.current;

        // Custom submit (e.g. /textmode/start). Skips /nodes/ POST entirely
        // and still handles draft cleanup + onSuccess for the caller. A
        // recorded entry (transcript held in a streaming draft, audio
        // attached) goes through the same override with its session id,
        // so the page applies one policy to typed and recorded entries —
        // previously it bypassed the override and landed as a bare node
        // with no system prompt and no auto-generated reply.
        if (onSubmitOverride && !editMode && !uploadedFile) {
          const data = await onSubmitOverride({
            content,
            parent_id: parentId,
            privacy_level: privacyLevel,
            ai_usage: aiUsage,
            streaming_session_id: streamingSessionId || undefined,
            send_key: sendKey,
            // Which form saves a recording, and at which change of its text.
            form_key: sent.form_key,
            revision: sent.revision,
          });
          await shareCreated(data, data && (data.user_node_id || data.id));
          forgetKey();
          const entryId = data?.user_node_id || data?.id;
          deleteDraft(sent, entryId);
          // Spend cap: backend kept the system + user nodes but skipped the
          // LLM placeholder (e.g. /textmode/start). Surface the banner.
          if (data && data.spend_capped) {
            notifySpendBlocked(data.spend_cap_lifts_on, data.spend_cap_lifts_with_payment);
          }
          noteSkippedReply(data);
          // The entry was saved but the reply was refused (e.g. an
          // uncapped {user_export} on a non-Pro plan): say why. A thread
          // too long for another reply (#648) says so above the reply form
          // of the page the entry opens on, so no toast repeats it.
          if (data && data.llm_error && !replySkippedForLength(data)) {
            addToast(data.llm_error, 10000);
          }
          succeed(sent, data, { entryId });
          setLoading(false);
          return;
        }

        // Opt-in agentic top-level entry: route through /textmode/start
        // so the new thread gets a system node with the textmode prompt
        // attached. Whether an LLM placeholder is also created depends
        // on the independent Auto-generate toggle — when it's off, the
        // backend skips the LLM and returns only conversation/user IDs,
        // letting the user click LLM Response manually later after any
        // edits or follow-up nodes they want to add first. An entry above
        // the cap goes here too: the server splits it into parts and puts
        // the reply under the last one.
        if (useAgenticPrompt && !editMode && !uploadedFile
            && !streamingSessionId && !parentId && aiOn) {
          const res = await api.post('/textmode/start', {
            content,
            privacy_level: privacyLevel,
            ai_usage: aiUsage,
            auto_generate: autoGenerateOn,
            send_key: sendKey,
          });
          await shareCreated(res.data, res.data.user_node_id);
          forgetKey();
          deleteDraft(sent, res.data.user_node_id);
          // Spend cap: backend kept the system + user nodes but skipped the
          // LLM placeholder. Surface the banner; the no-llm_node_id branch
          // below lands the user on their new thread without a placeholder.
          if (res.data.spend_capped) {
            notifySpendBlocked(res.data.spend_cap_lifts_on, res.data.spend_cap_lifts_with_payment);
          }
          noteSkippedReply(res.data);
          if (res.data.llm_error && !replySkippedForLength(res.data)) {
            addToast(res.data.llm_error, 10000);
          }
          if (res.data.llm_node_id) {
            // Through the USER node so the entry gets its own URL/history
            // step; ?awaitLlm hands the pending LLM response to NodeDetail,
            // which goes on to it.
            succeed(sent, {
              id: res.data.user_node_id,
              awaitLlm: res.data.llm_node_id,
              ...res.data,
            });
          } else {
            succeed(sent, {
              id: res.data.user_node_id,
              ...res.data,
            });
          }
          setLoading(false);
          return;
        }

        // Handle streaming transcription completion - draft exists, create node from it
        if (sent.sessionId) {
          // Save the streaming draft as a node with any edits the user made.
          // Top-level entries carry the same decisions the typed paths make
          // below: Agentic Reply → textmode system node (like
          // /textmode/start), Auto-generate → LLM reply (like the
          // /nodes/<id>/llm follow-up). Replies (parentId) send neither —
          // NodeDetail fires auto-generate for those itself.
          const topLevelWithAi = !parentId && aiOn;
          const response = await api.post(`/drafts/streaming/${streamingSessionId}/save-as-node`, {
            content,
            // The settings the form shows now, which can differ from the
            // ones the recording started with.
            privacy_level: privacyLevel,
            ai_usage: aiUsage,
            ...(topLevelWithAi && useAgenticPrompt && { agentic: true }),
            ...(topLevelWithAi && autoGenerateOn && allowAgenticPrompt
              && { auto_generate: true }),
            send_key: sendKey,
            parent_id: parentId,
            form_key: sent.form_key,
            revision: sent.revision,
          });
          await shareCreated(response.data);
          forgetKey();
          deleteDraft(sent, response.data.id);
          if (response.data.spend_capped) {
            notifySpendBlocked(response.data.spend_cap_lifts_on,
              response.data.spend_cap_lifts_with_payment);
          }
          noteSkippedReply(response.data);
          // Saved, but the reply was refused: say why, as the typed paths
          // above do (#747). A thread too long for a reply shows the limit
          // on the entry's page instead.
          if (response.data.llm_error && !replySkippedForLength(response.data)) {
            addToast(response.data.llm_error, 10000);
          }
          // Land on the entry; ?awaitLlm hands a pending reply to NodeDetail.
          succeed(sent, {
            ...response.data,
            ...(response.data.llm_node_id && { awaitLlm: response.data.llm_node_id }),
          }, { sendKey });
          setLoading(false);
          return;
        }

        if (editMode && nodeId) {
          // Update (edit) existing node (text only)
          response = await api.put(`/nodes/${nodeId}`, {
            content,
            // The text the form was opened on (#799): saved only while it is
            // still the entry's text, so an older text never goes over a
            // newer one. Untouched text saves only the settings.
            ...(typeof entryText === "string" && { base_content: entryText }),
            privacy_level: privacyLevel,
            ai_usage: aiUsage,
            // Circles: who reads the entry (only when it is the author's
            // to choose; a reply in a shared thread sends none).
            ...(sharesEntry && audienceFields()),
            // Detaching the pinned prompt only makes sense when the text was
            // actually edited; a privacy/AI-usage-only save keeps it.
            ...(detachPrompt && content !== entryText && { detach_prompt: true }),
            ...(regenerateTts && { regenerate_tts: true }),
            // Cascade the privacy / AI-usage change to the user's replies
            // (chosen in ApplyToRepliesDialog).
            ...(applyToReplies && { apply_to_descendants: true }),
          });
        } else if (uploadedFile) {
          // Upload audio file
          const fileToUpload = uploadedFile;
          uploadSentRef.current = sent;

          // The same two decisions a typed or recorded entry makes (#342):
          // Agentic Reply → textmode system node, Auto-generate → an LLM
          // reply once the transcript exists (the transcription task
          // creates it). A page with its own submit policy (Text mode)
          // supplies them; otherwise the form's toggles do, for top-level
          // entries only, as in the recorded branch above.
          const topLevelWithAi = !parentId && aiOn;
          const replyOptions = uploadReplyOptions
            ? (uploadReplyOptions({ ai_usage: aiUsage, privacy_level: privacyLevel }) || {})
            : {
              ...(topLevelWithAi && useAgenticPrompt && { agentic: true }),
              ...(topLevelWithAi && autoGenerateOn && allowAgenticPrompt
                && { auto_generate: true }),
            };

          // Check file size - use chunked upload for files larger than 10MB
          const useChunkedUpload = fileToUpload.size > 10 * 1024 * 1024;

          if (useChunkedUpload) {
            // Use chunked upload for large files
            setIsUploading(true);
            setUploadProgress(0);

            try {
              const uploadResult = await uploadFileInChunks(
                fileToUpload,
                {
                  parent_id: parentId,
                  node_type: 'user',
                  privacy_level: privacyLevel,
                  ai_usage: aiUsage,
                  ...replyOptions,
                },
                (progress) => {
                  setUploadProgress(progress);
                }
              );

              setIsUploading(false);
              setUploadProgress(100);

              // uploadFileInChunks returns data directly (not axios response)
              const nodeId = uploadResult.id;
              await shareCreated(uploadResult);
              setUploadedNodeId(nodeId);
              // Keep loading state active while transcription is in progress
              // Polling will start automatically via useEffect
              return;
            } catch (uploadErr) {
              setIsUploading(false);
              setUploadProgress(0);
              throw uploadErr;
            }
          } else {
            // Use traditional upload for small files (< 10MB)
            const formData = new FormData();
            formData.append('audio_file', fileToUpload);
            if (parentId) formData.append('parent_id', parentId);
            formData.append('privacy_level', privacyLevel);
            formData.append('ai_usage', aiUsage);
            if (replyOptions.agentic) formData.append('agentic', 'true');
            if (replyOptions.auto_generate) formData.append('auto_generate', 'true');
            // A thread started from the Glean card (#435).
            if (replyOptions.entry) formData.append('entry', replyOptions.entry);
            formData.append('send_key', sendKey);

            response = await api.post("/nodes/", formData, {
              headers: { 'Content-Type': 'multipart/form-data' }
            });

            // Set the node ID to trigger polling via useEffect
            const nodeId = response.data.id;
            await shareCreated(response.data);
            forgetKey();
            setUploadedNodeId(nodeId);
            // Keep loading state active while transcription is in progress
            // Polling will start automatically via useEffect
            return;
          }
        } else {
          // Create a new text node
          response = await api.post("/nodes/", {
            content,
            parent_id: parentId,
            privacy_level: privacyLevel,
            ai_usage: aiUsage,
            ...(sharesEntry && audienceFields()),
            send_key: sendKey,
          });
          // The readers went along, and are part of what makes it the same
          // press: with others chosen it is another entry.
          if (!response.data.audience_set) await shareCreated(response.data);
          forgetKey();
        }
        // Delete draft after successful save: this form's own. Another
        // device's unsaved edit of the entry stays (#799 review), and the
        // older edit on offer goes when the form closes (succeed).
        deleteDraft(sent, editMode ? null : response.data.id);

        // Auto-generate path (without Agentic Reply): after creating
        // the plain /nodes/ entry, trigger an LLM response so the user
        // doesn't have to click LLM Response manually. Only fires when
        // the toggle is visible (top-level text entry with AI allowed).
        const shouldAutoGenerate = autoGenerateOn
          && allowAgenticPrompt
          && !editMode
          && !uploadedFile
          && !streamingSessionId
          && !parentId
          && aiOn
          && !useAgenticPrompt  // agentic path already fires via /textmode/start
          && response?.data?.id;
        if (shouldAutoGenerate) {
          try {
            // A long entry is saved as a chain of parts: the reply goes
            // under the last one (tip_id), so it reads the whole entry.
            const tipId = response.data.tip_id || response.data.id;
            const llmRes = await askOnce(sendKey, tipId, () => api.post(
              `/nodes/${tipId}/llm`,
              { source_mode: 'textmode', auto_generate: true },
            ));
            succeed(sent, {
              ...response.data,
              id: llmRes.data.node_id,
              awaitLlm: llmRes.data.node_id,
            }, { entryId: response.data.id });
            setLoading(false);
            return;
          } catch (llmErr) {
            // LLM trigger failed — still fall through to plain success
            // so the user at least keeps their entry, and say why, as the
            // thread page does (#747).
            console.error('Auto-generate LLM trigger failed:', llmErr);
            const message = llmRequestErrorToast(llmErr);
            if (message) addToast(message, 8000);
          }
        }

        succeed(sent, response.data, { sendKey });
        setLoading(false);
      } catch (err) {
        sendingRef.current = false;
        console.error("Error in NodeForm:", err);
        const quotesErr = quotesNotPublicError(err);
        if (quotesErr) {
          // Nothing was saved: the form keeps its text and settings.
          setQuotesRefusal(quotesErr);
        } else if (editMode && isContentChanged(err)) {
          // Nothing was saved: the entry changed since the form was opened
          // (#799). The text stays in the form, and the notice says what
          // to do with it. It is saved as a draft at once, with the form's
          // base: another device's Save may have deleted this form's draft,
          // and a reload must not lose it (#799 review). Reopened, the
          // form offers it beside the entry's current text. Only typed
          // text: a refused settings-only Save keeps no copy of the old
          // text as "your unsaved edit" (#799 second review).
          setNewerVersion(true);
          const typed = contentRef.current.trim() ? contentRef.current : content;
          if (typed !== entryText) {
            saveDraftNow(typed);
            setHasDraft(true);
          }
        } else if (uploadedFile && isSpendCapError(err)) {
          // The client-side cap flag was stale; the server refused the
          // upload before storing anything (#341). The banner is up; the
          // toast says what happened to this press.
          addToast(spendCapToastMessage('upload'), 8000);
        } else {
          if (isRecordingClosed(err)) holdRecording(null);
          setError(err.response?.data?.error || err.message || "Error submitting form.");
        }
        setLoading(false);
        setIsUploading(false);
        setUploadProgress(0);
      }
    };

    useImperativeHandle(ref, () => ({
      submit: () => handleSubmit({ preventDefault: () => {} }),
      isDirty: () => content.trim().length > 0 || uploadedFile,
    }));

    // Explain why the record/upload buttons are disabled (#62). The most
    // common cause is "No AI Access" — audio needs transcription, which
    // requires AI access. Surfaced as a tooltip on both buttons.
    // A new entry without the AI usage control takes it from the
    // account's default, so the reason names the Account page. With the
    // account set to None the Account page's setting is the one that
    // matters, also in the full form (choosing Chat here would not help).
    const audioDisabledReason = accountOff
      ? AUDIO_NEEDS_AI_ACCOUNT
      : aiUsage === 'none' && !showSelectors && newEntry
        ? AUDIO_NEEDS_AI_ACCOUNT
        : aiUsage === 'none'
        ? "Set AI Usage to Chat or Train to record or upload audio — transcription needs AI access."
        : !isOnline
        ? "You're offline — reconnect to record or upload audio."
        : isStreamingRecording
        ? "Finish the current recording first."
        : isRecoveringAudio
        ? RECOVERING
        : "";
    // A dictation runs, or a recording's text is still coming into the box.
    const recordingBusy = isStreamingRecording || isRecoveringAudio;

    // Format time ago for last saved indicator
    const formatTimeAgo = (date) => {
      if (!date) return '';
      const seconds = Math.floor((new Date() - date) / 1000);
      if (seconds < 60) return 'just now';
      const minutes = Math.floor(seconds / 60);
      if (minutes < 60) return `${minutes}m ago`;
      const hours = Math.floor(minutes / 60);
      return `${hours}h ago`;
    };

    // Cmd+Return / Ctrl+Enter submits (#129). Mirrors the submit button's
    // enabled state: needs content (or an uploaded audio file) and must not
    // be loading / offline / mid-recording. Plain Enter still inserts a newline.
    const canSubmit =
      (content.trim().length > 0 || (!editMode && !!uploadedFile)) &&
      !loading && isOnline && !recordingBusy;
    useSubmitShortcut(textareaRef, () => handleSubmit(), canSubmit);

    return (
      <>
      <form onSubmit={handleSubmit}>
        {recordingNote && <p role="status" style={recordingNoteStyle}>{recordingNote}</p>}
        {/* Text entry */}
        <textarea
          ref={textareaRef}
          value={content}
          readOnly={isRecoveringAudio}
          onChange={(e) => {
            const newContent = e.target.value;
            changedRef.current = moment();
            setContent(newContent);
            // Auto-save draft when user types
            if (newContent.trim()) {
              saveDraft(newContent);
              setHasDraft(true);
            } else {
              forgetKey();  // emptied: what comes next is new
            }
            // Discard uploaded file if user types
            if (!editMode && uploadedFile) {
              setUploadedFile(null);
            }
          }}
          onPaste={(e) => {
            // Per-entry cap: intercept pastes that would exceed it and
            // offer to split (new entries) or explain the limit
            // (edits / custom-submit conversations).
            const pasted = e.clipboardData
              ? e.clipboardData.getData("text") : "";
            if (!pasted) return;
            const el = e.target;
            const next = content.slice(0, el.selectionStart)
              + pasted + content.slice(el.selectionEnd);
            if (next.length <= NODE_CHAR_CAP) return;
            e.preventDefault();
            if (editMode || onSubmitOverride) {
              setError(
                `Pasting this would make the entry ` +
                `${next.length.toLocaleString()} characters — above the ` +
                `${NODE_CHAR_CAP.toLocaleString()}-character limit.`
              );
              return;
            }
            setPendingPaste(next);
            setShowSplitDialog(true);
          }}
          rows={compact ? 3 : 6}
          style={{
            width: "100%",
            backgroundColor: "var(--bg-input)",
            border: "1px solid var(--border)",
            borderRadius: "8px",
            padding: "14px 16px",
            fontFamily: "var(--sans)",
            fontSize: "1.05rem",
            fontWeight: 300,
            color: "var(--text-primary)",
            lineHeight: 1.6,
            height: compact ? "auto" : "clamp(120px, 40vh, 400px)",
            minHeight: compact ? "90px" : "120px",
            boxSizing: "border-box",
            transition: "border-color 0.3s ease",
            resize: "vertical",
          }}
          placeholder={placeholder || "What's present for you right now..."}
          disabled={!editMode && uploadedFile}
        />

        {savedMeanwhile && (
          <SavedMeanwhileNotice entryId={savedMeanwhile.id} edit={editMode} />
        )}
        {draftNotChecked && <DraftNotCheckedNotice />}
        {newerVersion && (
          <NewerVersionNotice message={NEWER_ENTRY_EDIT_MESSAGE} text={content} />
        )}
        {olderDraft && (
          <OlderDraftBox
            draft={olderDraft}
            edit={editMode}
            formShowsNewerText={hasDraft}
            formSettings={{ privacy_level: privacyLevel, ai_usage: aiUsage }}
            onDiscard={handleDiscardOlderDraft}
          />
        )}

        {/* Privacy Settings */}
        {showSelectors && (
          <PrivacySelector
            privacyLevel={publicParentLock ? "public" : privacyLevel}
            aiUsage={aiUsage}
            onPrivacyChange={(level) => choose({ privacy_level: level })}
            onAIUsageChange={(usage) => choose({ ai_usage: usage })}
            disabled={loading}
            lockPrivacy={publicParentLock || (!!threadAudience && !editMode)}
            audience={audience}
            onAudienceChange={chooseReaders(setAudience)}
            onAudienceResolved={setAudienceInfo}
            threadAudience={threadAudience
              ? replyAudienceNames(threadAudience, user?.username) : null}
            lockPublic={editMode && !!threadAudience && !threadAudience.is_author}
            // An AI reply in a shared thread: Only me, or the thread's
            // people. Never Everyone, and no other circle.
            hidePublic={editMode && !!threadAudience && aiReply}
            onlyMe={replyOnlyPrivate && !editMode}
            audienceNodeId={editMode ? nodeId : null}
            audienceCommitSignal={audienceCommitSignal}
            pathShare={threadPath && !threadAudience
              ? { checked: sharePath, onChange: chooseReaders(setSharePath) } : null}
            threadOnly={threadAudience
              ? null : { checked: threadOnly, onChange: chooseReaders(setThreadOnly) }}
            writtenWith={editMode && aiReply ? writtenWith : null}
            pickerKey={pickerKey}
            trainRefused={trainRefused}
            // Readers of a shared entry can play its original recording,
            // also after the text is edited; the share step says so
            // (Peter, 2026-11-23: "keep & say so").
            hasRecording={editMode ? editHasRecording
              : !!uploadedFile || !!streamingSessionId || isStreamingRecording}
            accountAiOff={accountOff}
          />
        )}

        {/* Agentic reply opt-in — only for new top-level text entries
            where AI is allowed. Mirrors the Craft-mode toggle visual
            from the NavBar. */}
        {allowAgenticPrompt && !editMode && !parentId && !hidePowerFeatures
            && aiOn && (
          <div style={{ marginTop: '12px', marginBottom: '12px' }}>
            <button
              type="button"
              onClick={() => setUseAgenticPrompt(v => !v)}
              disabled={loading}
              style={{
                display: 'inline-flex',
                justifyContent: 'flex-start',
                alignItems: 'center',
                gap: '12px',
                background: 'none',
                border: 'none',
                padding: 0,
                cursor: loading ? 'not-allowed' : 'pointer',
                textAlign: 'left',
              }}
            >
              <label style={{
                display: 'block',
                fontFamily: 'var(--sans)',
                fontWeight: 400,
                fontSize: '0.7rem',
                textTransform: 'uppercase',
                letterSpacing: '0.14em',
                color: 'var(--text-muted)',
                cursor: 'inherit',
              }}>
                Agentic Reply
              </label>
              <span style={{
                width: '32px',
                height: '18px',
                borderRadius: '9px',
                background: useAgenticPrompt ? 'var(--accent)' : 'var(--border)',
                position: 'relative',
                transition: 'background 0.2s ease',
                flexShrink: 0,
              }}>
                <span style={{
                  width: '14px',
                  height: '14px',
                  borderRadius: '50%',
                  background: 'var(--text-primary)',
                  position: 'absolute',
                  top: '2px',
                  left: useAgenticPrompt ? '16px' : '2px',
                  transition: 'left 0.2s ease',
                }} />
              </span>
            </button>
            <div style={{
              fontSize: '0.8rem',
              color: 'var(--text-muted)',
              marginTop: '4px',
              fontFamily: 'var(--sans)',
              fontWeight: 300,
            }}>
              {useAgenticPrompt
                ? 'AI will include your profile, recent entries, todos and preferences as context.'
                : 'No agentic context. AI replies only see this entry.'}
            </div>
          </div>
        )}

        {/* Auto-generate — fire an LLM reply after the entry is saved,
            so the user doesn't have to click LLM Response manually.
            Shares the `loore_auto_generate` localStorage key with
            NodeDetail's inline toggle so there's one "auto-generate
            after submit" preference across the app. */}
        {allowAgenticPrompt && !editMode && !parentId && !hidePowerFeatures
            && aiOn && (
          <div style={{ marginTop: '12px', marginBottom: '12px' }}>
            <button
              type="button"
              onClick={() => setUseAutoGenerate(v => !v)}
              disabled={loading || autoGenerateLocked}
              aria-pressed={autoGenerateOn}
              title={autoGenerateLocked ? AUTO_GENERATE_OFF_HINT : undefined}
              style={{
                display: 'inline-flex',
                justifyContent: 'flex-start',
                alignItems: 'center',
                gap: '12px',
                background: 'none',
                border: 'none',
                padding: 0,
                cursor: (loading || autoGenerateLocked) ? 'not-allowed' : 'pointer',
                opacity: autoGenerateLocked ? 0.5 : 1,
                textAlign: 'left',
              }}
            >
              <label style={{
                display: 'block',
                fontFamily: 'var(--sans)',
                fontWeight: 400,
                fontSize: '0.7rem',
                textTransform: 'uppercase',
                letterSpacing: '0.14em',
                color: 'var(--text-muted)',
                cursor: 'inherit',
              }}>
                Auto-generate
              </label>
              <span style={{
                width: '32px',
                height: '18px',
                borderRadius: '9px',
                background: autoGenerateOn ? 'var(--accent)' : 'var(--border)',
                position: 'relative',
                transition: 'background 0.2s ease',
                flexShrink: 0,
              }}>
                <span style={{
                  width: '14px',
                  height: '14px',
                  borderRadius: '50%',
                  background: 'var(--text-primary)',
                  position: 'absolute',
                  top: '2px',
                  left: autoGenerateOn ? '16px' : '2px',
                  transition: 'left 0.2s ease',
                }} />
              </span>
            </button>
            <div style={{
              fontSize: '0.8rem',
              color: 'var(--text-muted)',
              marginTop: '4px',
              fontFamily: 'var(--sans)',
              fontWeight: 300,
            }}>
              {autoGenerateLocked
                ? `${AUTO_GENERATE_OFF_HINT} You can click LLM Response on the created node; the reply stays private until you change it.`
                : autoGenerateOn
                  ? 'AI will reply automatically after you submit.'
                  : 'No AI reply. You can click LLM Response on the created node later.'}
            </div>
          </div>
        )}

        {showOffer && (
          <div style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            padding: '16px 12px',
            border: '1px solid var(--border)',
            borderRadius: '6px',
            marginBottom: '8px',
          }}>
            <RecoveryBanner
              draft={offer}
              note={offer.live_elsewhere
                ? "The recording is turned into text in this box."
                : "Recover turns the recording into text in this box."}
              continueLabel="Recover"
              onContinue={handleRecoverRecording}
              onDiscard={handleDiscardRecording}
              onLeave={() => { setOffer(null); setOfferProblem(null); }}
            />
          </div>
        )}
        {offerProblem && (
          <div role="alert" style={{ color: "var(--accent)", fontFamily: "var(--sans)", fontSize: "0.9rem" }}>
            {offerProblem}
          </div>
        )}

        {isRecoveringAudio && (
          <div style={{
            padding: '8px 12px',
            backgroundColor: 'var(--bg-surface)',
            border: '1px solid var(--border)',
            borderRadius: '6px',
            color: 'var(--text-secondary)',
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            fontWeight: 300,
            marginBottom: '8px',
          }}>
            {RECOVERING}
          </div>
        )}

        {!isOnline && <div style={{ color: "var(--text-muted)", fontFamily: "var(--sans)", fontSize: "0.85rem", opacity: 0.8 }}>You're offline</div>}
        {error && <div style={{ color: "var(--accent)", fontFamily: "var(--sans)", fontSize: "0.9rem" }}>{error}</div>}

        {/* Auto-save status, and "Discard draft" (A.241). The line keeps its
            height while empty, so neither its text nor the button moves
            anything when it appears: a press aimed at Record must not land
            on Discard. */}
        <div style={{
          marginTop: '4px',
          minHeight: '24px',
          fontSize: '0.85em',
          fontFamily: 'var(--sans)',
          fontWeight: 300,
          color: 'var(--text-muted)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '12px',
        }}>
          <span>
            {!content.trim() ? null : isDraftSaving ? (
              <span style={{ color: 'var(--accent)' }}>Saving...</span>
            ) : lastSaved ? (
              <span>Draft saved {formatTimeAgo(lastSaved)}</span>
            ) : null}
          </span>
          {hasDraft && !hideSubmit && (
            <button
              type="button"
              onClick={() => (content.trim().length > ASK_BEFORE_DISCARD_CHARS
                ? setConfirmDiscard(true) : handleDiscardDraft())}
              disabled={loading || isRecoveringAudio}
              style={{
                background: 'none', border: 'none', padding: '0 2px',
                minHeight: '24px', cursor: 'pointer',
                fontFamily: 'var(--sans)', fontSize: 'inherit', fontWeight: 300,
                color: 'var(--text-muted)', textDecoration: 'underline',
                whiteSpace: 'nowrap',
              }}
            >
              Discard draft
            </button>
          )}
        </div>

        {/* Display uploaded file info */}
        {uploadedFile && (
          <div style={{
            marginTop: '8px',
            padding: '8px 12px',
            backgroundColor: 'var(--bg-surface)',
            border: '1px solid var(--border)',
            borderRadius: '6px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            color: 'var(--text-secondary)',
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
          }}>
            <span>{uploadedFile.name} ({(uploadedFile.size / 1024 / 1024).toFixed(2)} MB)</span>
            <button
              type="button"
              onClick={() => {
                setUploadedFile(null);
                changedRef.current = moment();
                setContent(textBesideFileRef.current);
                if (fileInputRef.current) fileInputRef.current.value = '';
              }}
              style={{ marginLeft: '8px', padding: '4px 8px', cursor: 'pointer' }}
            >
              Remove
            </button>
          </div>
        )}

        {/* Without the privacy control (no craft mode), a new entry that
            will be public says so above Send (Peter, 2026-12-11). Read
            from the form's state, so it follows any change while open. */}
        {!showSelectors && !editMode && !parentId && privacyLevel === "public" && (
          <p data-testid="entry-privacy-line" style={privacyLineStyle}>
            {ENTRY_WILL_BE_PUBLIC}
          </p>
        )}

        {!hideSubmit && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '8px' }}>
            <button
              type="submit"
              disabled={loading || !isOnline || recordingBusy}
              style={{
                borderColor: 'var(--accent)',
                color: 'var(--accent)',
                opacity: !isOnline || recordingBusy ? 0.35 : 1,
                cursor: loading || !isOnline || recordingBusy ? 'not-allowed' : 'pointer',
              }}
            >
              {isUploading
                ? `Uploading... ${uploadProgress}%`
                : loading && transcriptionStatus === 'processing' && transcriptionProgress > 0
                ? `Transcribing... ${transcriptionProgress}%`
                : loading && transcriptionStatus === 'pending'
                ? "Waiting to transcribe..."
                : loading
                ? "Sending..."
                : sharesEntry && !hidePowerFeatures
                ? shareButtonLabel({
                  circles: audienceInfo.circles,
                  circleIds: audience.circleIds,
                  names: splitNames(audience.namesText),
                  readers: audienceInfo.readers,
                })
                : "Send"}
            </button>
            {!editMode && (
              <>
                <StreamingMicButton
                  parentId={parentId}
                  privacyLevel={privacyLevel}
                  aiUsage={aiUsage}
                  disabledReason={audioDisabledReason}
                  onRecordingStart={() => {
                    dictationRef.current = { typed: content, had: "", moved: false };
                    setRecordingNote((note) => (note === WORDS_AT_THE_END ? null : note));
                    setIsStreamingRecording(true);
                    setOfferProblem(null);
                    beginRecording(null, { privacy_level: privacyLevel, ai_usage: aiUsage });
                  }}
                  onSession={nameRecording}
                  onTranscriptUpdate={addWords}
                  onComplete={(data) => {
                    // Don't navigate immediately - let user review/edit the transcript first
                    // With draft-based streaming, no node exists yet - just a draft
                    setLoading(false);
                    setIsStreamingRecording(false);
                    const whole = addWords(data.content || "");
                    // Also without words: its sound goes with the entry.
                    takeRecorded(recordingRef.current);
                    changedRef.current = moment();
                    holdRecording({
                      session_id: data.sessionId,
                      note: dictationRef.current.moved ? WORDS_AT_THE_END : null,
                    });
                    // All of it in the recording's draft, so it persists on reopen
                    endRecording();
                    saveDraft(whole);
                    setHasDraft(true);
                  }}
                  onError={(err) => {
                    recordingFailed(err);
                    // A start refused by the monthly spend cap is not a
                    // failure; the recorder already showed a toast (#341).
                    // Nor is one refused without a subscription (#438):
                    // the banner says why.
                    if (!err?.spendCapped && !err?.subscriptionRequired) {
                      setError(err.message || 'Streaming transcription failed');
                    }
                    setLoading(false);
                    setIsStreamingRecording(false);
                  }}
                  disabled={loading || uploadedFile || !aiOn || isRecoveringAudio}
                />
                {!hideAudioUpload && (
                  <>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".mp3,.wav,.m4a,.webm,.ogg,.oga,.flac,.aac,.mp4,.mpeg,.mpga,audio/*"
                      onChange={handleFileSelect}
                      style={{ display: 'none' }}
                    />
                    {/* Tooltip on the wrapper span, not the disabled button —
                        disabled elements don't fire hover, so a title on the
                        button itself never shows (#62). */}
                    <span
                      title={(recordingBusy || !aiOn || !isOnline) ? (audioDisabledReason || undefined) : undefined}
                      style={{ display: 'inline-flex', cursor: recordingBusy || !aiOn || !isOnline ? 'not-allowed' : 'default' }}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          // Refuse before the file picker opens: a capped
                          // user would otherwise pick and send a file only
                          // to have it refused (#341).
                          if (isSpendBlocked()) {
                            notifySpendBlocked();
                            addToast(spendCapToastMessage('upload'), 8000);
                            return;
                          }
                          fileInputRef.current?.click();
                        }}
                        disabled={recordingBusy || !aiOn || !isOnline}
                        style={{ padding: '8px 16px', cursor: recordingBusy || !aiOn || !isOnline ? 'not-allowed' : 'pointer', opacity: recordingBusy || !aiOn || !isOnline ? 0.35 : 1, pointerEvents: recordingBusy || !aiOn || !isOnline ? 'none' : 'auto' }}
                      >
                        Upload
                      </button>
                    </span>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </form>
      <DeleteConfirmDialog
        open={confirmDiscard}
        mode="draft"
        onClose={() => setConfirmDiscard(false)}
        onConfirm={() => {
          setConfirmDiscard(false);
          handleDiscardDraft();
        }}
      />
      <RegenerateTtsDialog
        open={showTtsDialog}
        onClose={() => setShowTtsDialog(false)}
        onChoice={(regenerate) => {
          setShowTtsDialog(false);
          // Resume the save with the user's choice (no event object).
          handleSubmit(null, regenerate);
        }}
      />
      <ApplyToRepliesDialog
        open={showScopeDialog}
        privacyChanged={(entryPrivacy != null && privacyLevel !== entryPrivacy) || readersChanged}
        aiUsageChanged={entryAiUsage != null && aiUsage !== entryAiUsage}
        onClose={() => setShowScopeDialog(false)}
        onChoice={(applyToReplies) => {
          setShowScopeDialog(false);
          // Resume the save with the scope chosen, keeping any TTS choice
          // already made (no event object).
          handleSubmit(
            null, pendingResumeRef.current.regenerateTts,
            undefined, undefined, applyToReplies,
          );
        }}
      />
      <QuotesNotPublicDialog
        open={!!quotesRefusal}
        message={quotesRefusal?.message}
        quoted={quotesRefusal?.quoted}
        shared={!!quotesRefusal?.shared}
        onClose={() => setQuotesRefusal(null)}
      />
      <PublicReplyDialog
        open={showPublicReplyDialog}
        onClose={() => setShowPublicReplyDialog(false)}
        onConfirm={() => {
          setShowPublicReplyDialog(false);
          // Resume the send with public consent given (no event object).
          handleSubmit(null, undefined, undefined, true);
        }}
      />
      <CircleReplyDialog
        open={showCircleReplyDialog}
        names={replyAudienceNames(threadAudience, user?.username)}
        onClose={() => setShowCircleReplyDialog(false)}
        onConfirm={(dontAskAgain) => {
          setShowCircleReplyDialog(false);
          if (dontAskAgain && threadAudience) {
            localStorage.setItem(
              replyAckKey(threadAudience.entry_id, user?.id), "true");
          }
          // Resume the send with the readers named (no event object).
          handleSubmit(null, undefined, undefined, undefined, undefined, true);
        }}
      />
      <SplitContentDialog
        open={showSplitDialog}
        charCount={pendingPaste ? pendingPaste.length : content.length}
        onClose={() => {
          setShowSplitDialog(false);
          setPendingPaste(null);
        }}
        onConfirm={() => {
          setShowSplitDialog(false);
          setSplitAcknowledged(true);
          if (pendingPaste) {
            // Paste path: insert the text; the split happens at save.
            changedRef.current = moment();
            setContent(pendingPaste);
            saveDraft(pendingPaste);
            setHasDraft(true);
            setPendingPaste(null);
          } else {
            // Submit path: resume the save (no event object); the
            // server splits into connected entries.
            handleSubmit(null, undefined, true);
          }
        }}
      />
      </>
    );
  }
);

export default NodeForm;
