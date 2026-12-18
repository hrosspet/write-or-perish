import React, { useState, useEffect, useRef } from "react";
import ReactDOM from "react-dom";
import JSZip from "jszip";
import {
  ANALYZE_UPLOAD_TIMEOUT_MS,
  stripDocxMedia,
  FileReadError,
  FILE_READ_MESSAGE,
  NOTES_IMPORT_ACCEPT,
  DOCUMENTS_OWN_WRITING_LEAD,
  DOCUMENTS_OWN_WRITING_TAIL,
  describeAnalyzeError,
  isSingleDocument,
  isSingleTextFile,
  localFileError,
} from "../utils/docxUpload";
import { FaSpinner } from "react-icons/fa";
import api from "../api";
import PrivacySelector from "./PrivacySelector";
import { BothProvidersQuestion } from "./BothProvidersDialog";
import ProfileRebuildQuestion from "./ProfileRebuildQuestion";
import { noteBothProvidersLater } from "../hooks/useBothProvidersQuestion";
import { keptFromTrainNote } from "../utils/aiUsage";
import { useUser } from "../contexts/UserContext";
import OwnTweetsCard, { OwnTweetsHint } from "./OwnTweetsCard";

// Imports are always private (#677); same wording on the iPhone app.
const IMPORT_PRIVACY_NOTE =
  "Imported entries are private. You can share or publish the ones you choose afterwards.";

// The import result's note when a re-import could set this import's
// settings only on the last entry of some items (#638): imported before
// Loore marked an item's entries, and not every entry before the last
// could be confirmed as part of it.
export function partlyUpdatedNote(count) {
  const one = count === 1;
  return `${count} ${one ? "item" : "items"} could be updated only in part: `
    + `${one ? "its last entry" : "the last entry of each"} now has these `
    + "settings, but Loore could not confirm which entries before it belong "
    + "to the same document or message, so those kept their own. You can "
    + "change them on each entry.";
}

const ghostBtnStyle = {
  backgroundColor: "transparent",
  color: "var(--text-secondary)",
  border: "1px solid var(--border)",
  padding: "8px 16px",
  cursor: "pointer",
  borderRadius: "6px",
  fontFamily: "var(--sans)",
  fontSize: "0.85rem",
  fontWeight: 300,
};

const primaryBtnStyle = {
  ...ghostBtnStyle,
  borderColor: "var(--accent)",
  color: "var(--accent)",
};

const cancelBtnStyle = {
  ...ghostBtnStyle,
};

// Coarse stage labels shown while an import is in flight.
const STAGE_LABELS = {
  extracting: "Extracting…",
  preparing: "Preparing…",
  uploading: "Uploading…",
  analyzing: "Analyzing…",
  importing: "Importing…",
};

function importErr(userMessage) {
  const e = new Error(userMessage);
  e.userMessage = userMessage;
  return e;
}

// The ChatGPT/Claude analyze request uploads the export's conversation
// files (often 100 MB or more), so it gets a longer timeout than the 60 s
// default. HEURISTIC: 10 minutes covers 100 MB at about 1.4 Mbit/s up.
const CONVERSATIONS_UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;

// Background imports (Twitter, ChatGPT, Claude) are polled every
// POLL_INTERVAL_MS. HEURISTIC: polling gives up after POLL_MAX_FAILURES
// failed polls in a row (a phone briefly offline should not lose the import).
const POLL_INTERVAL_MS = 1500;
const POLL_MAX_FAILURES = 5;

const LOST_TWITTER_MESSAGE =
  "Lost track of the import — reload the page to check whether it finished.";

// Your own tweets from the Community Archive (A.184): the stash's source in
// the fetch's result, and the words of its dialog and card.
export const OWN_TWEETS_SOURCE = "community_archive";
const OWN_TWEETS_LOST_MESSAGE =
  "Lost track of the fetch. Please try again.";
const OWN_TWEETS_FETCH_FAILED = "Could not fetch your tweets. Please try again.";
// HEURISTIC: the iPhone's stall limit for background imports (10 minutes).
const OWN_TWEETS_STALL_MS = 10 * 60 * 1000;

// The first line: "Found" when the read reached the end of the timeline,
// "Read the N newest" when it stopped earlier (at tweets already in Loore,
// or at the cap, which its own line explains).
export function ownTweetsReadLine(data) {
  const counts = `(${data.original_count} original, ${data.reply_count} replies)`;
  const n = (data.total_tweets || 0).toLocaleString();
  if (data.stopped === "end" || !data.stopped) {
    return `Found ${n} tweets of @${data.handle} in the Community Archive ${counts}`;
  }
  return `Read the ${n} newest tweets of @${data.handle} in the Community Archive ${counts}.`
    + (data.stopped === "known_page" ? " Older tweets are already in Loore, so the read stopped there." : "");
}

// What becomes of the tweets read: how many would be imported now, and how
// many are already in Loore, named only when above zero. Replies are always
// imported (Peter, 2026-12-18), so the counts include them.
export function ownTweetsNewLine(data) {
  const fresh = data.new_count || 0;
  const held = data.held_count || 0;
  let line = fresh
    ? `${fresh.toLocaleString()} of them would be imported now.`
    : "None of them would be imported now.";
  if (held) {
    line += ` ${held.toLocaleString()} ${held === 1 ? "is" : "are"} already in Loore.`;
  }
  return line;
}

// What the confirm does to entries already in Loore (the review of #890):
// they become part of this import and take its AI usage. Null: none.
export function ownTweetsInLooreLine(data) {
  const m = data.in_loore_count || 0;
  if (!m) return null;
  return m === 1
    ? "1 tweet already in Loore becomes part of this import and takes the AI usage chosen here."
    : `${m.toLocaleString()} tweets already in Loore become part of this import and take the AI usage chosen here.`;
}

// After a no to "Start from your tweets": the prepared tweets this import
// takes over are read by the AI again. Null: none.
export function ownTweetsWithheldLine(data) {
  const w = data.withheld_count || 0;
  if (!w) return null;
  return w === 1
    ? "You said no to “Start from your tweets”, so the AI has not read the tweet Loore prepared for you. After this import it reads it, unless AI usage is None."
    : `You said no to “Start from your tweets”, so the AI has not read the ${w.toLocaleString()} tweets Loore prepared for you. After this import it reads them, unless AI usage is None.`;
}

// When the read stopped at tweets already in Loore that cannot show the older
// replies are in Loore too (a page without replies, from an archive upload or
// a pre-fill, which may have left replies out). Null otherwise.
export function ownTweetsRepliesLine(data) {
  if (data.stopped !== "known_page" || data.replies_complete) return null;
  return "Replies older than the point where this read stopped were not read, "
    + "so older replies may be missing. To bring in all your replies, use Import Tweets with your X archive file.";
}

export function ownTweetsCapLine(data) {
  return `Loore reads up to your newest ${(data.max_tweets || 0).toLocaleString()} `
    + "tweets from the archive at once, and this read reached that limit. "
    + (data.skipped_retweets ? "Retweets count toward it but are not imported. " : "")
    + "For older ones, use Import Tweets with your X archive file.";
}
// A second confirm of a ChatGPT/Claude import answers with the running job,
// so the user can pick it up again from the same dialog.
const LOST_CONVERSATIONS_MESSAGE =
  "Lost track of the import. It may still be running: press Confirm Import to follow it again, or check your Log in a few minutes.";

// An error shown inside a confirm dialog: the dialog covers the page, so an
// error rendered on the page behind it is never seen.
function ModalError({ message }) {
  if (!message) return null;
  return (
    <div
      role="alert"
      style={{
        color: "var(--accent)",
        fontFamily: "var(--sans)",
        fontWeight: 300,
        fontSize: "0.88rem",
        margin: "12px 0 0",
      }}
    >
      {message}
    </div>
  );
}

// A spinning icon + stage label, shown inside import buttons while an
// import is in flight. `stage` is one of STAGE_LABELS' keys; falls back to
// the provided label when the stage is unknown.
function ImportSpinner({ stage, fallback, detail }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4em" }}>
      <FaSpinner className="spin" aria-hidden="true" />
      {STAGE_LABELS[stage] || fallback}
      {detail && <span style={{ opacity: 0.75 }}>{detail}</span>}
    </span>
  );
}

// Centered modal overlay matching the import-picker pattern: portal to
// document.body, dimmed blurred backdrop, card with a quiet rise-in.
// Backdrop click and Escape both call onDismiss.
function ModalShell({ onDismiss, children, maxWidth = "440px" }) {
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onDismiss();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onDismiss]);

  return ReactDOM.createPortal(
    <div
      onClick={onDismiss}
      style={{
        position: "fixed",
        top: 0, left: 0, right: 0, bottom: 0,
        backgroundColor: "rgba(5, 4, 3, 0.75)",
        backdropFilter: "blur(10px)",
        WebkitBackdropFilter: "blur(10px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 2000,
        animation: "loore-modal-fade 0.25s ease-out",
      }}
    >
      <style>{`
        @keyframes loore-modal-fade { from { opacity: 0; } }
        @keyframes loore-modal-rise {
          from { opacity: 0; transform: translateY(14px) scale(0.98); }
        }
      `}</style>
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--border)",
          borderRadius: "12px",
          padding: "2.5rem",
          minWidth: "300px",
          maxWidth,
          width: "90vw",
          boxShadow: "0 24px 80px rgba(0,0,0,0.5)",
          maxHeight: "85vh",
          overflowY: "auto",
          animation: "loore-modal-rise 0.35s cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      >
        {children}
      </div>
    </div>,
    document.body
  );
}

// Serif modal heading with a short amber hairline underneath.
function ModalTitle({ children }) {
  return (
    <>
      <h3 style={{
        fontFamily: "var(--serif)",
        fontWeight: 300,
        fontSize: "1.35rem",
        color: "var(--text-primary)",
        margin: 0,
      }}>{children}</h3>
      <div style={{
        width: "2rem",
        height: "1px",
        backgroundColor: "var(--accent)",
        opacity: 0.6,
        margin: "0.9rem 0 1.4rem",
      }} />
    </>
  );
}

// Extract the conversation files from a Claude/ChatGPT export zip in the
// browser, so the full (potentially multi-GB) export with images/audio
// never has to traverse the network. Returns a list of {blob, name}, one per
// file to upload; the server concatenates them in this order.
// With `includeExtras` (ChatGPT only), "sectioned_conversations.json" and
// "group_chats.json" are also returned, after the conversation files, as
// their own parts; the server tells parts apart by name.
//
// Entry matching is intentionally flexible:
//   1. Prefer every file entry whose basename is exactly "conversations.json"
//      or a numbered shard "conversations-<digits>.json" (ChatGPT exports
//      are split this way), sorted by name. Other names such as
//      "sectioned_conversations.json" or "shared_conversations.json" and
//      macOS "__MACOSX/._conversations.json" files do not match.
//   2. Otherwise fall back to the largest .json entry whose parsed
//      top-level value is an array (the export's conversation list).
// Throws an Error with a `.userMessage` if no suitable entry is found or
// the zip cannot be read.
const CONVERSATION_FILE_RE = /(^|\/)conversations(-\d+)?\.json$/;
const EXTRA_FILE_RE = /(^|\/)(sectioned_conversations|group_chats)\.json$/;

async function extractConversationFiles(file, { includeExtras = false } = {}) {
  let zip;
  try {
    zip = await JSZip.loadAsync(file);
  } catch {
    throw importErr(
      "Could not read the zip file. Please make sure it's a valid data export."
    );
  }

  const entries = Object.values(zip.files).filter((f) => !f.dir);

  const named = entries
    .filter((f) => CONVERSATION_FILE_RE.test(f.name))
    .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  if (named.length) {
    if (includeExtras) {
      named.push(
        ...entries
          .filter((f) => EXTRA_FILE_RE.test(f.name))
          .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
      );
    }
    return Promise.all(
      named.map(async (f) => ({
        blob: await f.async("blob"),
        name: f.name.split("/").pop(),
      }))
    );
  }

  // Fallback: among .json entries, pick the largest whose top-level
  // parsed value is an array. Sort by uncompressed size descending so we
  // parse the most likely candidate first.
  const jsonEntries = entries
    .filter((f) => f.name.toLowerCase().endsWith(".json"))
    .sort((a, b) => {
      const sa = (a._data && a._data.uncompressedSize) || 0;
      const sb = (b._data && b._data.uncompressedSize) || 0;
      return sb - sa;
    });

  for (const entry of jsonEntries) {
    try {
      const text = await entry.async("string");
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed)) {
        return [{
          blob: new Blob([text], { type: "application/json" }),
          name: "conversations.json",
        }];
      }
    } catch {
      // Not valid JSON or not an array — keep looking.
    }
  }

  throw importErr(
    "Could not find conversations.json in the zip archive. Please upload the original data export."
  );
}

export default function ImportData({ buttonStyle: customButtonStyle, buttonLabel, buttonHoverStyle, onProfileUpdateStarted, inline }) {
  const btnStyle = customButtonStyle || ghostBtnStyle;
  const [hovered, setHovered] = useState(false);
  const [showImportDialog, setShowImportDialog] = useState(false);
  const [importFiles, setImportFiles] = useState(null);
  // One document that is not an archive (Markdown, text, Word, PDF): its
  // dialog is the short one (Peter, 2026-12-15: "number of tokens, privacy
  // and AI usage"), without Import Type and Date Ordering.
  const [singleDocument, setSingleDocument] = useState(false);
  const [importType, setImportType] = useState("separate_nodes");
  const [dateOrdering, setDateOrdering] = useState("modified");
  const [importing, setImporting] = useState(false);
  const [importStage, setImportStage] = useState(null);
  // {done, total} while a background import task runs (Twitter: tweets;
  // ChatGPT/Claude: messages)
  const [importProgress, setImportProgress] = useState(null);
  // Set from the first Confirm press until the import ends, so a second
  // press (before React re-renders the disabled button) starts nothing.
  const confirmInFlight = useRef(false);
  const [uploadPercent, setUploadPercent] = useState(null);
  const uploadDetail =
    importStage === "uploading" && uploadPercent != null ? ` ${uploadPercent} %` : null;
  // AI usage starts at the account's setting, the default every new entry
  // gets (#593, Peter 2026-11-10), each time a confirm dialog opens. The
  // value shown is the value sent: it also applies to entries this archive
  // already brought in. "none" only if the account isn't known.
  const user = useUser()?.user;
  const accountAiUsage = user?.default_ai_usage || "none";
  const [importAiUsage, setImportAiUsage] = useState(accountAiUsage);
  const [error, setError] = useState("");

  const [showTwitterImportDialog, setShowTwitterImportDialog] = useState(false);
  const [twitterImportData, setTwitterImportData] = useState(null);
  const [includeReplies, setIncludeReplies] = useState(false);
  // The X account Loore knows is the person's (A.184): the Import page's
  // card fetches its tweets from the Community Archive into the dialog
  // above. Null: no card.
  const ownTweetsHandle = user?.own_tweets_handle || null;
  const [ownTweets, setOwnTweets] = useState({ fetching: false, read: 0, message: null });
  const fromArchive = twitterImportData?.source === OWN_TWEETS_SOURCE;

  const [showClaudeImportDialog, setShowClaudeImportDialog] = useState(false);
  const [claudeImportData, setClaudeImportData] = useState(null);

  const [showChatGPTImportDialog, setShowChatGPTImportDialog] = useState(false);
  const [chatGPTImportData, setChatGPTImportData] = useState(null);

  const [showPicker, setShowPicker] = useState(false);

  // Restore-or-skip prompt shown when a confirm collides with content
  // the user previously deleted: { count, retry }. `retry` re-runs the
  // confirm with on_deleted set to the user's choice.
  const [deletedPrompt, setDeletedPrompt] = useState(null);

  // Confirm-response stats ({ created, skipped, restored, empty, ... }) shown
  // as a summary after the import finishes; dismissing it reloads the
  // page so the new nodes appear.
  const [importResult, setImportResult] = useState(null);

  // Backdrop/Escape dismiss for the confirm-dialog modals: ignored while
  // a request is in flight or while a prompt modal is stacked on top
  // (Escape would otherwise close both layers at once).
  const dismissGuard = (cancel) => () => {
    if (importing || deletedPrompt || importResult) return;
    cancel();
  };

  // Returns true when the error is the backend's 409 "this import
  // matches soft-deleted nodes" conflict, in which case the prompt is
  // shown instead of an error message.
  const handleDeletedConflict = (err, retry) => {
    const data = err.response?.data;
    if (err.response?.status === 409 && data?.error === "deleted_content_matches") {
      setDeletedPrompt({ count: data.deleted_matches, retry });
      setImporting(false);
      setImportStage(null);
      return true;
    }
    return false;
  };

  // Close picker dialog on Escape
  useEffect(() => {
    if (!showPicker) return;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") setShowPicker(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [showPicker]);

  const handleImportFile = async (event) => {
    const picked = event.target.files[0];
    // Reset so picking the same file again after an error fires onChange
    event.target.value = "";
    if (!picked) return;

    setShowPicker(false);
    const localError = localFileError(picked);
    if (localError) {
      setError(localError);
      return;
    }
    setError("");
    setImporting(true);
    setImportStage("preparing");
    setUploadPercent(null);
    // The server never reads pictures; leave them out of the upload.
    // Always upload an in-memory copy (a PDF or zip too): a file picked from
    // a cloud app on Android can fail when it is read again during upload.
    let file;
    try {
      file = await stripDocxMedia(picked);
    } catch (err) {
      console.error("Could not read the picked file:", err);
      setError(err instanceof FileReadError ? err.message : FILE_READ_MESSAGE);
      setImporting(false);
      setImportStage(null);
      setUploadPercent(null);
      return;
    }

    const formData = new FormData();
    formData.append("zip_file", file);
    // One Markdown or text file: its own time, as a zip entry's time dates
    // a file in a zip (the copy above has the time it was made).
    if (isSingleTextFile(picked) && picked.lastModified) {
      formData.append("last_modified", String(picked.lastModified));
    }

    setImportStage("uploading");
    setUploadPercent(0);
    api.post("/import/analyze", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: ANALYZE_UPLOAD_TIMEOUT_MS,
      onUploadProgress: (e) => {
        if (!e.total) return;
        setUploadPercent(Math.min(100, Math.round((e.loaded / e.total) * 100)));
        if (e.loaded >= e.total) setImportStage("analyzing");
      },
    })
      .then((response) => {
        setImportFiles(response.data);
        setSingleDocument(isSingleDocument(picked));
        setImportAiUsage(accountAiUsage);
        setShowImportDialog(true);
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      })
      .catch((err) => {
        console.error("Error analyzing import file:", err);
        setError(describeAnalyzeError(err, picked));
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      });
  };

  // The Markdown, Word or PDF confirm with the dialog's choices: the AI
  // usage shown, and for an archive Import Type and Date Ordering (one
  // document has neither: it is one entry).
  const confirmNotesImport = (files, choices, onDeleted) => {
    if (confirmInFlight.current) return;
    confirmInFlight.current = true;

    setImporting(true);
    setImportStage("importing");
    setError("");
    api.post("/import/confirm", {
      files,
      ...(choices.importType ? {
        import_type: choices.importType,
        date_ordering: choices.dateOrdering,
      } : {}),
      ai_usage: choices.aiUsage,
      privacy_level: "private",
      // The server asks every PDF whose writing it is; everything imported
      // here is the person's own (Peter, 2026-12-10). A PDF by someone
      // else is saved on the References page.
      ...(files.some((f) => f.source_format === "pdf") ? { whose_writing: "mine" } : {}),
      ...(onDeleted ? { on_deleted: onDeleted } : {})
    })
      .then((response) => {
        confirmInFlight.current = false;
        setShowImportDialog(false);
        setImportFiles(null);
        setSingleDocument(false);
        setImporting(false);
        setImportStage(null);
        setError("");
        if (response.data.profile_update_task_id && onProfileUpdateStarted) {
          onProfileUpdateStarted(response.data.profile_update_task_id);
        }
        setImportResult(response.data);
      })
      .catch((err) => {
        confirmInFlight.current = false;
        if (handleDeletedConflict(err, (choice) => confirmNotesImport(files, choices, choice))) return;
        console.error("Error importing data:", err);
        setError(err.response?.data?.error || "Error importing data. Please try again.");
        setImporting(false);
        setImportStage(null);
      });
  };

  const handleConfirmImport = (onDeleted) => {
    if (!importFiles) return;
    confirmNotesImport(importFiles.files, singleDocument
      ? { aiUsage: importAiUsage }
      : { importType, dateOrdering, aiUsage: importAiUsage }, onDeleted);
  };

  const handleCancelImport = () => {
    setShowImportDialog(false);
    setImportFiles(null);
    setSingleDocument(false);
    setError("");
  };

  const handleTwitterImportFile = (event) => {
    const file = event.target.files[0];
    if (!file) return;

    const formData = new FormData();
    formData.append("zip_file", file);

    setError("");
    setImporting(true);
    setImportStage("analyzing");
    setShowPicker(false);
    api.post("/import/twitter/analyze", formData, {
      headers: { "Content-Type": "multipart/form-data" }
    })
      .then((response) => {
        setTwitterImportData(response.data);
        setImportAiUsage(accountAiUsage);
        setShowTwitterImportDialog(true);
        setImporting(false);
        setImportStage(null);
      })
      .catch((err) => {
        console.error("Error analyzing Twitter import:", err);
        setError(err.response?.data?.error || "Error analyzing Twitter export. Please try again.");
        setImporting(false);
        setImportStage(null);
      });

    event.target.value = "";
  };

  // ChatGPT/Claude results count messages (nodes), while the confirm dialog
  // counts conversations: carry the dialog's figures so the result names both.
  const conversationResultExtra = (data) => ({
    unit: "messages",
    archive_conversations: data.total_conversations,
    archive_messages: data.total_messages,
  });

  // A background import (Twitter, ChatGPT, Claude): the confirm request only
  // queues a Celery task (node creation for a large archive takes minutes);
  // progress and the result come from polling /import/status until it
  // completes. `retry` re-runs the confirm after the restore-or-skip prompt;
  // `onFinished` closes the confirm dialog.
  const runBackgroundImport = ({ path, body, retry, onFinished, fallbackError, lostMessage, resultExtra }) => {
    if (confirmInFlight.current) return;
    confirmInFlight.current = true;
    setImporting(true);
    setImportStage("importing");
    setImportProgress(null);
    setError("");

    const finishWith = (result) => {
      confirmInFlight.current = false;
      onFinished();
      setImporting(false);
      setImportStage(null);
      setImportProgress(null);
      setError("");
      if (result.profile_update_task_id && onProfileUpdateStarted) {
        onProfileUpdateStarted(result.profile_update_task_id);
      }
      setImportResult(resultExtra ? { ...result, ...resultExtra } : result);
    };
    const failWith = (message) => {
      confirmInFlight.current = false;
      setError(message || fallbackError);
      setImporting(false);
      setImportStage(null);
      setImportProgress(null);
    };

    let failedPolls = 0;
    const poll = (taskId) => {
      api.get(`/import/status/${taskId}`)
        .then(({ data }) => {
          failedPolls = 0;
          if (data.status === "completed") return finishWith(data.result || {});
          if (data.status === "failed") return failWith(data.error);
          if (data.status === "running") setImportProgress({ done: data.done, total: data.total });
          setTimeout(() => poll(taskId), POLL_INTERVAL_MS);
        })
        .catch((err) => {
          failedPolls += 1;
          if (failedPolls < POLL_MAX_FAILURES) {
            setTimeout(() => poll(taskId), POLL_INTERVAL_MS * failedPolls);
            return;
          }
          console.error("Error polling import status:", err);
          failWith(lostMessage);
        });
    };

    api.post(path, body)
      .then((response) => {
        setImportProgress({ done: 0, total: response.data.total });
        poll(response.data.task_id);
      })
      .catch((err) => {
        confirmInFlight.current = false;
        if (handleDeletedConflict(err, retry)) return;
        console.error("Error confirming import:", err);
        failWith(err.response?.data?.error);
      });
  };

  // "Fetch my tweets" (A.184): the server reads the account's own X
  // account from the Community Archive in the background (nothing in the
  // request names a handle); its result opens the X archive's confirm
  // dialog with the numbers, the new ones counted.
  const handleFetchOwnTweets = () => {
    if (ownTweets.fetching || importing) return;
    setError("");
    setOwnTweets({ fetching: true, read: 0, message: null });
    const fail = (message) => setOwnTweets({
      fetching: false, read: 0, message: message || OWN_TWEETS_FETCH_FAILED,
    });
    let failedPolls = 0;
    // A fetch whose status shows no change for OWN_TWEETS_STALL_MS stops
    // being followed (the iPhone's limit for every background import), so
    // the file imports it holds back come free again.
    let lastSeen = null;
    let lastChange = Date.now();
    const poll = (taskId) => {
      api.get(`/import/status/${taskId}`)
        .then(({ data }) => {
          failedPolls = 0;
          const seen = `${data.status}|${data.done}`;
          if (seen !== lastSeen) {
            lastSeen = seen;
            lastChange = Date.now();
          } else if (Date.now() - lastChange >= OWN_TWEETS_STALL_MS) {
            return fail(OWN_TWEETS_LOST_MESSAGE);
          }
          if (data.status === "completed") {
            setOwnTweets({ fetching: false, read: 0, message: null });
            setTwitterImportData({ ...(data.result || {}), source: OWN_TWEETS_SOURCE });
            setImportAiUsage(accountAiUsage);
            setShowTwitterImportDialog(true);
            return;
          }
          if (data.status === "failed") return fail(data.error);
          if (data.status === "running") {
            setOwnTweets((cur) => ({ ...cur, read: data.done || 0 }));
          }
          setTimeout(() => poll(taskId), POLL_INTERVAL_MS);
        })
        .catch(() => {
          failedPolls += 1;
          if (failedPolls < POLL_MAX_FAILURES) {
            setTimeout(() => poll(taskId), POLL_INTERVAL_MS * failedPolls);
            return;
          }
          fail(OWN_TWEETS_LOST_MESSAGE);
        });
    };
    api.post("/import/community-archive/analyze")
      .then((response) => poll(response.data.task_id))
      .catch((err) => fail(err.response?.data?.error));
  };

  const handleConfirmTwitterImport = (onDeleted) => {
    if (!twitterImportData) return;
    runBackgroundImport({
      path: twitterImportData.source === OWN_TWEETS_SOURCE
        ? "/import/community-archive/confirm"
        : "/import/twitter/confirm",
      body: {
        import_token: twitterImportData.import_token,
        import_type: importType,
        // A fetch of one's own tweets always brings the replies in (Peter,
        // 2026-12-18); the archive file keeps its checkbox.
        include_replies: twitterImportData.source === OWN_TWEETS_SOURCE || includeReplies,
        privacy_level: "private",
        ai_usage: importAiUsage,
        ...(onDeleted ? { on_deleted: onDeleted } : {})
      },
      retry: handleConfirmTwitterImport,
      onFinished: () => {
        setShowTwitterImportDialog(false);
        setTwitterImportData(null);
      },
      fallbackError: "Error importing Twitter data. Please try again.",
      lostMessage: LOST_TWITTER_MESSAGE,
    });
  };

  const handleCancelTwitterImport = () => {
    setShowTwitterImportDialog(false);
    setTwitterImportData(null);
    setError("");
  };

  const handleClaudeImportFile = async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;

    setError("");
    setImporting(true);
    setImportStage("extracting");
    setShowPicker(false);

    let conversationFiles;
    try {
      conversationFiles = await extractConversationFiles(file);
    } catch (err) {
      console.error("Error reading Claude export zip:", err);
      setError(
        err && err.userMessage
          ? err.userMessage
          : "Could not read the zip file. Please make sure it's a valid Claude data export."
      );
      setImporting(false);
      setImportStage(null);
      return;
    }

    const formData = new FormData();
    conversationFiles.forEach((f) => formData.append("conversations_file", f.blob, f.name));

    setImportStage("uploading");
    setUploadPercent(0);
    api.post("/import/claude/analyze", formData, conversationUploadConfig())
      .then((response) => {
        setClaudeImportData(response.data);
        setImportAiUsage(accountAiUsage);
        setShowClaudeImportDialog(true);
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      })
      .catch((err) => {
        console.error("Error analyzing Claude import:", err);
        setError(err.response?.data?.error || conversationUploadError(err, "Claude"));
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      });
  };

  // The analyzed conversations stay on the server; confirm sends the token
  // and the job runs in the background.
  const handleConfirmClaudeImport = (onDeleted) => {
    if (!claudeImportData) return;
    runBackgroundImport({
      path: "/import/claude/confirm",
      body: {
        import_token: claudeImportData.import_token,
        privacy_level: "private",
        ai_usage: importAiUsage,
        ...(onDeleted ? { on_deleted: onDeleted } : {})
      },
      retry: handleConfirmClaudeImport,
      resultExtra: conversationResultExtra(claudeImportData),
      onFinished: () => {
        setShowClaudeImportDialog(false);
        setClaudeImportData(null);
      },
      fallbackError: "Error importing Claude data. Please try again.",
      lostMessage: LOST_CONVERSATIONS_MESSAGE,
    });
  };

  const handleCancelClaudeImport = () => {
    setShowClaudeImportDialog(false);
    setClaudeImportData(null);
    setError("");
  };

  // Upload settings for the ChatGPT/Claude analyze request: a long timeout
  // and the upload percentage on the button.
  const conversationUploadConfig = () => ({
    headers: { "Content-Type": "multipart/form-data" },
    timeout: CONVERSATIONS_UPLOAD_TIMEOUT_MS,
    onUploadProgress: (e) => {
      if (!e.total) return;
      setUploadPercent(Math.min(100, Math.round((e.loaded / e.total) * 100)));
      if (e.loaded >= e.total) setImportStage("analyzing");
    },
  });

  // A failed ChatGPT/Claude analyze request without a message from the server.
  const conversationUploadError = (err, platform) => {
    const status = err.response?.status;
    if (!err.response && (err.code === "ECONNABORTED" || err.code === "ETIMEDOUT")) {
      return "The upload took too long and was stopped. Large exports on a slow connection can do this. Try again on Wi-Fi.";
    }
    if (status === 413) return "conversations.json is too large to upload. Please contact support.";
    if (status) return `Error analyzing ${platform} export (HTTP ${status}). Please try again.`;
    return `Error analyzing ${platform} export. The request did not reach the server — check your connection.`;
  };

  const handleChatGPTImportFile = async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;

    setError("");
    setImporting(true);
    setImportStage("extracting");
    setShowPicker(false);

    let conversationFiles;
    try {
      conversationFiles = await extractConversationFiles(file, { includeExtras: true });
    } catch (err) {
      console.error("Error reading ChatGPT export zip:", err);
      setError(
        err && err.userMessage
          ? err.userMessage
          : "Could not read the zip file. Please make sure it's a valid ChatGPT data export."
      );
      setImporting(false);
      setImportStage(null);
      return;
    }

    const formData = new FormData();
    conversationFiles.forEach((f) => formData.append("conversations_file", f.blob, f.name));

    setImportStage("uploading");
    setUploadPercent(0);
    api.post("/import/chatgpt/analyze", formData, conversationUploadConfig())
      .then((response) => {
        setChatGPTImportData(response.data);
        setImportAiUsage(accountAiUsage);
        setShowChatGPTImportDialog(true);
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      })
      .catch((err) => {
        console.error("Error analyzing ChatGPT import:", err);
        setError(err.response?.data?.error || conversationUploadError(err, "ChatGPT"));
        setImporting(false);
        setImportStage(null);
        setUploadPercent(null);
      });
  };

  // The analyzed conversations stay on the server; confirm sends the token
  // and the job runs in the background.
  const handleConfirmChatGPTImport = (onDeleted) => {
    if (!chatGPTImportData) return;
    runBackgroundImport({
      path: "/import/chatgpt/confirm",
      body: {
        import_token: chatGPTImportData.import_token,
        privacy_level: "private",
        ai_usage: importAiUsage,
        ...(onDeleted ? { on_deleted: onDeleted } : {})
      },
      retry: handleConfirmChatGPTImport,
      resultExtra: conversationResultExtra(chatGPTImportData),
      onFinished: () => {
        setShowChatGPTImportDialog(false);
        setChatGPTImportData(null);
      },
      fallbackError: "Error importing ChatGPT data. Please try again.",
      lostMessage: LOST_CONVERSATIONS_MESSAGE,
    });
  };

  const handleCancelChatGPTImport = () => {
    setShowChatGPTImportDialog(false);
    setChatGPTImportData(null);
    setError("");
  };

  // "Importing… 1,200 of 43,186 messages" while a ChatGPT/Claude job runs.
  const messageProgress = importProgress && importProgress.total
    ? `${(importProgress.done || 0).toLocaleString()} of ${importProgress.total.toLocaleString()} messages`
    : null;

  // Closing the import result reloads the page. A both-providers question
  // left unanswered there is not asked again on that reload (#599).
  const closeImportResult = () => {
    if (importResult && importResult.ask_both_providers) noteBothProvidersLater();
    window.location.reload();
  };

  // While a confirm dialog is open, its errors show inside it (ModalError):
  // the dialog covers the page, so the page's error line would be hidden.
  const confirmDialogOpen = showImportDialog || showTwitterImportDialog
    || showClaudeImportDialog || showChatGPTImportDialog;

  return (
    <div>
      {error && !confirmDialogOpen && <div style={{ color: "var(--accent)", marginBottom: "0.8rem", fontSize: "0.88rem" }}>{error}</div>}

      {/* Post-import summary: what was actually imported vs skipped */}
      {importResult && (
        <ModalShell onDismiss={closeImportResult}>
          <ModalTitle>Import Finished</ModalTitle>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "1rem 2.4rem", marginBottom: "1.3rem" }}>
            {[
              { label: "Imported", value: importResult.created, highlight: importResult.created > 0 },
              { label: "Restored", value: importResult.restored || 0, highlight: importResult.restored > 0 },
              { label: "Updated", value: importResult.updated || 0, highlight: importResult.updated > 0 },
              { label: "Skipped", value: importResult.skipped || 0, highlight: false },
              { label: "No text", value: importResult.empty || 0, highlight: false },
            ].filter((s) => s.label === "Imported" || s.value > 0).map((s) => (
              <div key={s.label}>
                <div style={{
                  fontFamily: "var(--serif)",
                  fontWeight: 300,
                  fontSize: "2.2rem",
                  lineHeight: 1.1,
                  color: s.highlight ? "var(--accent)" : "var(--text-primary)",
                }}>{s.value}</div>
                <div style={{
                  fontFamily: "var(--sans)",
                  fontWeight: 400,
                  fontSize: "0.7rem",
                  textTransform: "uppercase",
                  letterSpacing: "0.14em",
                  color: "var(--text-muted)",
                  marginTop: "0.3rem",
                }}>{importResult.unit === "messages" && s.label !== "No text" ? `Messages ${s.label.toLowerCase()}` : s.label}</div>
              </div>
            ))}
          </div>
          {importResult.unit === "messages" && importResult.archive_conversations > 0 && (
            <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
              These numbers count messages. Your archive has{" "}
              {importResult.archive_conversations.toLocaleString()} conversation{importResult.archive_conversations !== 1 ? "s" : ""}
              {importResult.archive_messages > 0 && <> with {importResult.archive_messages.toLocaleString()} messages</>}.
            </p>
          )}
          {/* Tweets Loore fetched through the X API stay off Train (#689). */}
          {keptFromTrainNote(importResult.kept_from_train) && (
            <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
              {keptFromTrainNote(importResult.kept_from_train)}
            </p>
          )}
          {importResult.private_note && (
            <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
              {importResult.private_note}
            </p>
          )}
          {importResult.created === 0 && !importResult.restored && !importResult.updated ? (
            <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
              Everything in this archive was already imported — nothing new was added.
            </p>
          ) : (
            <>
              {importResult.updated > 0 && (
                <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
                  Updated items were already imported; their AI-usage
                  setting now matches this import.
                </p>
              )}
              {importResult.partly_updated > 0 && (
                <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
                  {partlyUpdatedNote(importResult.partly_updated)}
                </p>
              )}
              {importResult.skipped > 0 && (
                <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
                  Skipped items were already imported and left untouched.
                </p>
              )}
              {importResult.empty > 0 && (
                <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
                  Posts with no text — usually media-only tweets — were not
                  imported. There was nothing to write.
                </p>
              )}
              {importResult.profile_waits_for_imports && (
                <p style={{ fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem", color: "var(--text-secondary)", margin: "0 0 1.4rem" }}>
                  Your profile will be built from this import once you have
                  stopped importing for 30 minutes, so anything else you
                  import now goes into the same build.
                </p>
              )}
              {/* The rebuild question (#625): entries already in Loore set
                  to None by this import may be in the profile. OK without
                  an answer changes nothing. */}
              {importResult.ask_profile_rebuild && (
                <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1.3rem", margin: "0 0 1.4rem" }}>
                  <ProfileRebuildQuestion question={importResult.ask_profile_rebuild} />
                </div>
              )}
              {/* The both-providers question (#599): the server asks after
                  an import that added entries AI may read, for a user who
                  never answered or said no at least 30 days ago. OK
                  without an answer records nothing. */}
              {importResult.ask_both_providers && (
                <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1.3rem", margin: "0 0 1.4rem" }}>
                  <BothProvidersQuestion title />
                </div>
              )}
            </>
          )}
          <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", alignItems: "center" }}>
            {/* One file: the way to its entry (a full load, as OK's reload). */}
            {importResult.entry_id && (
              <a
                href={`/node/${importResult.entry_id}`}
                onClick={() => {
                  if (importResult.ask_both_providers) noteBothProvidersLater();
                }}
                style={{ ...primaryBtnStyle, textDecoration: "none", display: "inline-block" }}
              >
                Open the entry
              </a>
            )}
            <button
              onClick={closeImportResult}
              style={importResult.entry_id ? cancelBtnStyle : primaryBtnStyle}
            >
              OK
            </button>
          </div>
        </ModalShell>
      )}

      {/* Restore-or-skip prompt for imports matching deleted content */}
      {deletedPrompt && (
        <ModalShell onDismiss={() => setDeletedPrompt(null)}>
          <ModalTitle>Previously Deleted Content</ModalTitle>
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300, margin: "0 0 1.4rem" }}>
            <strong style={{ color: "var(--text-primary)" }}>{deletedPrompt.count}</strong>{" "}
            message{deletedPrompt.count !== 1 ? "s" : ""} in this import{" "}
            {deletedPrompt.count !== 1 ? "match" : "matches"} content you
            previously deleted. Restore{" "}
            {deletedPrompt.count !== 1 ? "them" : "it"}, or keep{" "}
            {deletedPrompt.count !== 1 ? "them" : "it"} deleted?
          </p>
          <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", alignItems: "center" }}>
            <button
              onClick={() => {
                const retry = deletedPrompt.retry;
                setDeletedPrompt(null);
                retry("restore");
              }}
              style={primaryBtnStyle}
            >
              Restore deleted content
            </button>
            <button
              onClick={() => {
                const retry = deletedPrompt.retry;
                setDeletedPrompt(null);
                retry("skip");
              }}
              style={cancelBtnStyle}
            >
              Keep it deleted
            </button>
            <button
              onClick={() => setDeletedPrompt(null)}
              style={{ ...ghostBtnStyle, border: "none", color: "var(--text-muted)" }}
            >
              Cancel import
            </button>
          </div>
        </ModalShell>
      )}

      {/* Shared import option labels */}
      {(() => {
        const importLabelStyle = {
          display: "block",
          padding: "14px 20px",
          cursor: importing || ownTweets.fetching ? "not-allowed" : "pointer",
          fontFamily: "var(--sans)",
          fontSize: "0.92rem",
          fontWeight: 300,
          color: "var(--text-secondary)",
          border: "1px solid var(--border)",
          borderRadius: "8px",
          textAlign: "center",
          transition: "border-color 0.3s ease",
          opacity: importing || ownTweets.fetching ? 0.6 : 1,
        };

        const importOptions = (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem" }}>
            {importing ? (
              // Pre-dialog progress. While we extract the zip client-side and
              // upload the conversations blob for analysis, the buttons are
              // disabled and no dialog has appeared yet — without this the page
              // looks frozen (esp. large Claude/ChatGPT zips, where extraction
              // takes a few seconds). The .spin transform keeps animating on
              // the compositor thread even while extraction is busy.
              <div style={{ ...importLabelStyle, opacity: 1, cursor: "default", color: "var(--accent)" }}>
                <ImportSpinner stage={importStage} fallback="Working…" detail={uploadDetail} />
              </div>
            ) : (
              <>
                <label style={importLabelStyle}>
                  Import Claude
                  <input type="file" accept=".zip" disabled={ownTweets.fetching} onChange={handleClaudeImportFile} style={{ display: "none" }} />
                </label>
                <label style={importLabelStyle}>
                  Import ChatGPT
                  <input type="file" accept=".zip" disabled={ownTweets.fetching} onChange={handleChatGPTImportFile} style={{ display: "none" }} />
                </label>
                <label style={importLabelStyle}>
                  Import Markdown, Word (.docx) or PDF
                  <input type="file" accept={NOTES_IMPORT_ACCEPT} disabled={ownTweets.fetching} onChange={handleImportFile} style={{ display: "none" }} />
                </label>
                {/* A single document's dialog does not say whose writing
                    it is, so it is said where the document is picked. The
                    Import page's intro says it there (inline). */}
                {!inline && (
                  <p data-testid="documents-own-writing" style={{
                    fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.82rem",
                    lineHeight: 1.5, color: "var(--text-muted)", margin: "0 0 0.2rem",
                    textAlign: "center",
                  }}>
                    {DOCUMENTS_OWN_WRITING_LEAD}
                    {/* At the PDF part of Save a reference, which is
                        inside the folded "Add from other sources" since
                        2026-12-16: #pdf opens the dialog unfolded there. */}
                    <a href="/references#pdf" style={{ color: "var(--accent)" }}>References</a>
                    {DOCUMENTS_OWN_WRITING_TAIL}
                  </p>
                )}
                <label style={importLabelStyle}>
                  Import Tweets
                  <input type="file" accept=".zip" disabled={ownTweets.fetching} onChange={handleTwitterImportFile} style={{ display: "none" }} />
                </label>
              </>
            )}
          </div>
        );

        if (inline) {
          // Render import options directly on the page; above them, for an
          // account whose X account Loore knows, its tweets from the
          // Community Archive (A.184), and for any other signed-in account
          // the line that points to Connect X.
          return (
            <>
              {ownTweetsHandle ? (
                <OwnTweetsCard
                  handle={ownTweetsHandle}
                  fetching={ownTweets.fetching}
                  read={ownTweets.read}
                  message={ownTweets.message}
                  disabled={importing}
                  onFetch={handleFetchOwnTweets}
                />
              ) : user && <OwnTweetsHint />}
              {importOptions}
            </>
          );
        }

        return (
          <>
            {/* Main Import Data button */}
            {!showImportDialog && !showTwitterImportDialog && !showClaudeImportDialog && !showChatGPTImportDialog && (
              <button
                onClick={() => setShowPicker(!showPicker)}
                onMouseEnter={() => setHovered(true)}
                onMouseLeave={() => setHovered(false)}
                // Keyboard focus shows the hover style: the global
                // `button { outline: none }` leaves a borderless button
                // (the Welcome page's) with no focus indication otherwise.
                onFocus={(e) => { if (e.target.matches(':focus-visible')) setHovered(true); }}
                onBlur={() => setHovered(false)}
                disabled={importing}
                style={{
                  ...btnStyle,
                  ...(hovered && buttonHoverStyle ? buttonHoverStyle : {}),
                  cursor: importing ? "not-allowed" : "pointer",
                  opacity: importing ? 0.6 : 1,
                }}
              >
                {importing
                  ? <ImportSpinner stage={importStage} fallback="Analyzing…" detail={uploadDetail} />
                  : (buttonLabel || "Import Data")}
              </button>
            )}

            {/* Import type picker dialog - rendered via portal to escape overflow:hidden */}
            {showPicker && ReactDOM.createPortal(
              <div
                onClick={() => setShowPicker(false)}
                style={{
                  position: "fixed",
                  top: 0, left: 0, right: 0, bottom: 0,
                  backgroundColor: "rgba(5, 4, 3, 0.75)",
                  backdropFilter: "blur(10px)",
                  WebkitBackdropFilter: "blur(10px)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  zIndex: 2000,
                }}
              >
                <div
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    background: "var(--bg-card)",
                    border: "1px solid var(--border)",
                    borderRadius: "12px",
                    padding: "2rem",
                    minWidth: "300px",
                    maxWidth: "90vw",
                    boxShadow: "0 24px 80px rgba(0,0,0,0.5)",
                  }}
                >
                  <h3 style={{
                    fontFamily: "var(--serif)",
                    fontWeight: 300,
                    fontSize: "1.2rem",
                    color: "var(--text-primary)",
                    margin: "0 0 1.2rem 0",
                    textAlign: "center",
                  }}>Import Data</h3>
                  {importOptions}
                </div>
              </div>,
              document.body
            )}
          </>
        );
      })()}

      {/* Markdown import confirmation dialog */}
      {showImportDialog && importFiles && (
        <ModalShell onDismiss={dismissGuard(handleCancelImport)} maxWidth="520px">
          <ModalTitle>Confirm Import</ModalTitle>
          {/* One document: the number of tokens, privacy and AI usage only
              (Peter, 2026-12-15); it is one entry, so no Import Type or
              Date Ordering. */}
          {!singleDocument && (
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Found <strong style={{ color: "var(--text-primary)" }}>{importFiles.total_files}</strong> document{importFiles.total_files !== 1 ? 's' : ''}{" "}
            ({importFiles.total_size.toLocaleString()} bytes)
          </p>
          )}
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Estimated tokens: <strong style={{ color: "var(--text-primary)" }}>{importFiles.total_tokens.toLocaleString()}</strong>
          </p>
          {!singleDocument && importFiles.errors && importFiles.errors.length > 0 && (
            <div style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <p>These files could not be imported and are left out:</p>
              <ul>
                {/* One line per message, so many PDFs in one zip don't
                    repeat the same sentence */}
                {Object.entries(importFiles.errors.reduce((byMessage, e) => {
                  (byMessage[e.error] = byMessage[e.error] || []).push(e.name);
                  return byMessage;
                }, {})).map(([message, names]) => (
                  <li key={message}>{names.join(", ")}: {message}</li>
                ))}
              </ul>
            </div>
          )}

          {!singleDocument && (<>
          <div style={{ marginTop: "15px", marginBottom: "15px" }}>
            <label style={{
              display: "block",
              marginBottom: "10px",
              fontFamily: "var(--sans)",
              fontWeight: 400,
              fontSize: "0.75rem",
              textTransform: "uppercase",
              letterSpacing: "0.12em",
              color: "var(--text-muted)"
            }}>
              Import Type
            </label>
            <label style={{ display: "block", marginBottom: "8px", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="separate_nodes"
                checked={importType === "separate_nodes"}
                onChange={(e) => setImportType(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Import as separate top-level nodes (one thread per file)
            </label>
            <label style={{ display: "block", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="single_thread"
                checked={importType === "single_thread"}
                onChange={(e) => setImportType(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Import as a single thread (all files connected sequentially)
            </label>
          </div>

          <div style={{ marginTop: "15px", marginBottom: "15px" }}>
            <label style={{
              display: "block",
              marginBottom: "10px",
              fontFamily: "var(--sans)",
              fontWeight: 400,
              fontSize: "0.75rem",
              textTransform: "uppercase",
              letterSpacing: "0.12em",
              color: "var(--text-muted)"
            }}>
              Date Ordering
            </label>
            <label style={{ display: "block", marginBottom: "8px", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="modified"
                checked={dateOrdering === "modified"}
                onChange={(e) => setDateOrdering(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Order by modification date
            </label>
            <label style={{ display: "block", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="created"
                checked={dateOrdering === "created"}
                onChange={(e) => setDateOrdering(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Order by creation date
            </label>
          </div>
          </>)}

          <PrivacySelector
            aiUsage={importAiUsage}
            onPrivacyChange={() => {}}
            hidePrivacy
            privacyNote={IMPORT_PRIVACY_NOTE}
            onAIUsageChange={setImportAiUsage}
          />

          <ModalError message={error} />

          <div style={{ display: "flex", gap: "10px", marginTop: "15px" }}>
            <button
              onClick={() => handleConfirmImport()}
              disabled={importing}
              style={{
                ...primaryBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              {importing
                ? <ImportSpinner stage={importStage} fallback="Importing…" />
                : "Confirm Import"}
            </button>
            <button
              onClick={handleCancelImport}
              disabled={importing}
              style={{
                ...cancelBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              Cancel
            </button>
          </div>
        </ModalShell>
      )}

      {/* Claude import confirmation dialog */}
      {showClaudeImportDialog && claudeImportData && (
        <ModalShell onDismiss={dismissGuard(handleCancelClaudeImport)} maxWidth="520px">
          <ModalTitle>Confirm Claude Import</ModalTitle>
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Found <strong style={{ color: "var(--text-primary)" }}>{claudeImportData.total_conversations}</strong> conversation{claudeImportData.total_conversations !== 1 ? 's' : ''} with{" "}
            <strong style={{ color: "var(--text-primary)" }}>{claudeImportData.total_messages}</strong> messages
          </p>
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Estimated tokens: <strong style={{ color: "var(--text-primary)" }}>{claudeImportData.total_tokens.toLocaleString()}</strong>
          </p>
          <p style={{ color: "var(--text-muted)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.85rem" }}>
            Each conversation will be imported as a separate thread.
          </p>

          <PrivacySelector
            aiUsage={importAiUsage}
            onPrivacyChange={() => {}}
            hidePrivacy
            privacyNote={IMPORT_PRIVACY_NOTE}
            onAIUsageChange={setImportAiUsage}
          />

          <ModalError message={error} />

          <div style={{ display: "flex", gap: "10px", marginTop: "15px" }}>
            <button
              onClick={() => handleConfirmClaudeImport()}
              disabled={importing}
              style={{
                ...primaryBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              {importing
                ? <ImportSpinner stage={importStage} fallback="Importing…" detail={messageProgress} />
                : "Confirm Import"}
            </button>
            <button
              onClick={handleCancelClaudeImport}
              disabled={importing}
              style={{
                ...cancelBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              Cancel
            </button>
          </div>
        </ModalShell>
      )}

      {/* ChatGPT import confirmation dialog */}
      {showChatGPTImportDialog && chatGPTImportData && (
        <ModalShell onDismiss={dismissGuard(handleCancelChatGPTImport)} maxWidth="520px">
          <ModalTitle>Confirm ChatGPT Import</ModalTitle>
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Found <strong style={{ color: "var(--text-primary)" }}>{chatGPTImportData.total_conversations}</strong> conversation{chatGPTImportData.total_conversations !== 1 ? 's' : ''} with{" "}
            <strong style={{ color: "var(--text-primary)" }}>{chatGPTImportData.total_messages}</strong> messages
          </p>
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Estimated tokens: <strong style={{ color: "var(--text-primary)" }}>{chatGPTImportData.total_tokens.toLocaleString()}</strong>
          </p>
          <p style={{ color: "var(--text-muted)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.85rem" }}>
            Each conversation will be imported as a separate thread.
          </p>
          {(chatGPTImportData.notices || []).map((notice, i) => (
            <p key={i} style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.9rem" }}>
              {notice}
            </p>
          ))}

          <PrivacySelector
            aiUsage={importAiUsage}
            onPrivacyChange={() => {}}
            hidePrivacy
            privacyNote={IMPORT_PRIVACY_NOTE}
            onAIUsageChange={setImportAiUsage}
          />

          <ModalError message={error} />

          <div style={{ display: "flex", gap: "10px", marginTop: "15px" }}>
            <button
              onClick={() => handleConfirmChatGPTImport()}
              disabled={importing}
              style={{
                ...primaryBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              {importing
                ? <ImportSpinner stage={importStage} fallback="Importing…" detail={messageProgress} />
                : "Confirm Import"}
            </button>
            <button
              onClick={handleCancelChatGPTImport}
              disabled={importing}
              style={{
                ...cancelBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              Cancel
            </button>
          </div>
        </ModalShell>
      )}

      {/* Twitter import confirmation dialog */}
      {showTwitterImportDialog && twitterImportData && (
        <ModalShell onDismiss={dismissGuard(handleCancelTwitterImport)} maxWidth="520px">
          <ModalTitle>Confirm Twitter Import</ModalTitle>
          {fromArchive ? (
            <p data-testid="own-tweets-read" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              {ownTweetsReadLine(twitterImportData)}
            </p>
          ) : (
            <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              Found <strong style={{ color: "var(--text-primary)" }}>{twitterImportData.total_tweets}</strong> tweets
              ({twitterImportData.original_count} original, {twitterImportData.reply_count} replies)
            </p>
          )}
          {/* Your own tweets from the Community Archive (A.184): how many
              are new, what happens to those already in Loore, and when
              the read did not cover everything. */}
          {fromArchive && (
            <p data-testid="own-tweets-new" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              {ownTweetsNewLine(twitterImportData)}
            </p>
          )}
          {fromArchive && ownTweetsInLooreLine(twitterImportData) && (
            <p data-testid="own-tweets-in-loore" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              {ownTweetsInLooreLine(twitterImportData)}
            </p>
          )}
          {fromArchive && ownTweetsWithheldLine(twitterImportData) && (
            <p data-testid="own-tweets-withheld" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              {ownTweetsWithheldLine(twitterImportData)}
            </p>
          )}
          {fromArchive && ownTweetsRepliesLine(twitterImportData) && (
            <p data-testid="own-tweets-replies" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.9rem" }}>
              {ownTweetsRepliesLine(twitterImportData)}
            </p>
          )}
          {fromArchive && twitterImportData.capped && (
            <p data-testid="own-tweets-capped" style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.9rem" }}>
              {ownTweetsCapLine(twitterImportData)}
            </p>
          )}
          {twitterImportData.skipped_retweets > 0 && (
            <p style={{ color: "var(--text-muted)", fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.85rem" }}>
              Skipped {twitterImportData.skipped_retweets} retweets
            </p>
          )}
          <p style={{ color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
            Estimated tokens: <strong style={{ color: "var(--text-primary)" }}>
              {(fromArchive || includeReplies
                ? twitterImportData.total_tokens
                : twitterImportData.original_tokens
              ).toLocaleString()}
            </strong>
            {" "}({fromArchive || includeReplies ? twitterImportData.total_tweets : twitterImportData.original_count} tweets)
          </p>

          {/* The archive file only: a fetch of one's own tweets always
              includes replies (Peter, 2026-12-18), as the accounts Loore
              prepares from the Community Archive do. */}
          {!fromArchive && (
            <div style={{ marginTop: "15px", marginBottom: "15px" }}>
              <label style={{ display: "block", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
                <input
                  type="checkbox"
                  checked={includeReplies}
                  onChange={(e) => setIncludeReplies(e.target.checked)}
                  style={{ marginRight: "8px" }}
                />
                Include replies ({twitterImportData.reply_count})
              </label>
            </div>
          )}

          <div style={{ marginTop: "15px", marginBottom: "15px" }}>
            <label style={{
              display: "block",
              marginBottom: "10px",
              fontFamily: "var(--sans)",
              fontWeight: 400,
              fontSize: "0.75rem",
              textTransform: "uppercase",
              letterSpacing: "0.12em",
              color: "var(--text-muted)"
            }}>
              Import Type
            </label>
            <label style={{ display: "block", marginBottom: "8px", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="separate_nodes"
                checked={importType === "separate_nodes"}
                onChange={(e) => setImportType(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Import as separate top-level nodes (one node per tweet)
            </label>
            <label style={{ display: "block", cursor: "pointer", color: "var(--text-secondary)", fontFamily: "var(--sans)", fontWeight: 300 }}>
              <input
                type="radio"
                value="single_thread"
                checked={importType === "single_thread"}
                onChange={(e) => setImportType(e.target.value)}
                style={{ marginRight: "8px" }}
              />
              Import as a single thread (all tweets connected sequentially)
            </label>
          </div>

          <PrivacySelector
            aiUsage={importAiUsage}
            onPrivacyChange={() => {}}
            hidePrivacy
            privacyNote={IMPORT_PRIVACY_NOTE}
            onAIUsageChange={setImportAiUsage}
          />

          <ModalError message={error} />

          <div style={{ display: "flex", gap: "10px", marginTop: "15px" }}>
            <button
              onClick={() => handleConfirmTwitterImport()}
              disabled={importing}
              style={{
                ...primaryBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              {importing
                ? <ImportSpinner
                    stage={importStage}
                    fallback="Importing…"
                    detail={importProgress && importProgress.total
                      ? `${importProgress.done.toLocaleString()} / ${importProgress.total.toLocaleString()}`
                      : null}
                  />
                : "Confirm Import"}
            </button>
            <button
              onClick={handleCancelTwitterImport}
              disabled={importing}
              style={{
                ...cancelBtnStyle,
                cursor: importing ? "not-allowed" : "pointer",
                opacity: importing ? 0.6 : 1
              }}
            >
              Cancel
            </button>
          </div>
        </ModalShell>
      )}
    </div>
  );
}
