import React, { useState, useEffect, useLayoutEffect, useRef, useCallback } from "react";
import { useNavigate, useSearchParams, useLocation } from "react-router-dom";
import { FaThumbtack, FaMicrophone, FaSpinner } from "react-icons/fa";
import NodeFooter from "./NodeFooter";
import SpeakerIcon from "./SpeakerIcon";
import DownloadAudioIcon from "./DownloadAudioIcon";
import ModelSelector from "./ModelSelector";
import NodeForm from "./NodeForm";
import { errandOffer, errandOfResult, errandResultParts, splitErrandOffer } from "../utils/errands";
import ProposalInline, { hasProposalSections, hasShareBlocks, splitProposalText } from "./ProposalInline";
import { useUser } from "../contexts/UserContext";
import { useToast } from "../contexts/ToastContext";
import { useAsyncTaskPolling } from "../hooks/useAsyncTaskPolling";
import { useLlmTextStream } from "../hooks/useSSE";
import { peekPrefetchedNode, takePrefetchedNode } from "../hooks/useNodePrefetch";
import api from "../api";
import {
  AUTO_GENERATE_OFF_HINT, ONLY_YOU_SEE_REPLY, isAutoGenerateOff,
  isSharedPrivacy, onlyYouSeeReply,
} from "../utils/sharedThread";
import {
  NEWER_ENTRY_MESSAGE, insertEdit, tickEdit, useChecklistEdits,
} from "../utils/markdown";
import { llmRequestErrorToast } from "../utils/llmRequestError";
import askOnce from "../utils/askOnce";
import {
  accountAiOff, contextAllowsAi, isAiUsageRefusedError, keptFromTrainRepliesNote,
} from "../utils/aiUsage";
import {
  THREAD_LIMIT_TEXT, THREAD_TOO_LONG_CODE, isThreadTooLong,
} from "../utils/threadLength";
import ThreadLengthNotice from "./ThreadLengthNotice";
import NodeFormModal from "./NodeFormModal";
import Bubble from "./Bubble";
import BubbleKebabMenu from "./BubbleKebabMenu";
import QuotedContent from "./QuotedContent";
import InterruptedAnswer from "./InterruptedAnswer";
import FeedPicks from "./FeedPicks";
import GleanSourceGroup from "./GleanSourceGroup";
import ToolActionsTaken from "./ToolActionsTaken";
import ToolApprovalDialog from "./ToolApprovalDialog";
import { useToolApprovals } from "../hooks/useToolApprovals";
import useThreadShown from "../hooks/useThreadShown";
import {
  ReadWindowLine, ReadReplyTail, ReadCancelledLine, NewsWindowLine, WorldRisksWindowLine,
} from "./ReadReply";
import {
  GLEAN_TITLES, PEOPLE, gleaningsSubline, SOURCE_OF_PROMPT_KEY, chosenSource, gleanPath, gleanSourcesOf,
  saveGleanSource,
} from "../utils/gleanSources";

import DeleteConfirmDialog from "./DeleteConfirmDialog";
import { SharedMark } from "./CircleReaders";
import { CircleReplyDialog } from "./CircleDialogs";
import { LeaveThreadButton } from "./CircleLeave";
import ThreadTellsSwitch from "./ThreadTellsSwitch";
import {
  aiReplyAckKey, aiReplyOffReason,
  sharedBannerText, hasTellsSwitch,
} from "../utils/circles";
import NotSharedNotice from "./NotSharedNotice";
import { letterPath } from "../utils/cohort";
import { isReflectionThread, useReflectionSignals } from "./cohort/reflectionSignals";
import FirstReflectionClosed, {
  FirstReflectionEnded, useFirstReflectionLimit,
} from "./FirstReflectionClosed";
import { freePeriodEnded } from "../utils/freePeriod";
import { notLetIn } from "../utils/subscription";
import { ENTRY_LABEL, errorOf } from "../utils/shareSuggestionsPlace";
import { whenShown } from "../utils/whenOpened";

const ErrandOffer = whenShown(() => import("./ErrandOffer"));
const ErrandUnderResult = whenShown(() => import("./ErrandJudgement"));

// First letters' private reflection (backend utils/cohort.REFLECTION_KEY):
// a failed opening under its prompt sends the person back to their letter,
// which says so and offers Try again, instead of the prompt shown whole.
const REFLECTION_PROMPT_KEY = 'cohort_first_reflection';


// Glean (#435) is the Community Archive read under its user-facing name.
// The Glean button's tooltip before the thread's first gleaning, and
// after it (another pass over the day).
const GLEAN_AGAIN_TITLE = "Another pass over today's tweets, against everything in this thread so far "
  + "— your marks on the earlier picks included.";
// Wording: Peter, 2026-10-13. The reflection thread's top-right button
// uses the same text.
const GLEAN_TITLE = "Loore reads today's Community Archive tweets and shows you those relevant "
  + "for this thread.";
export const GLEAN_MENU_LABEL = 'Glean for this reflection';
export const GLEANINGS_TITLE = "Today's gleanings";

// The node with *targetId* in *node*'s subtree (its serialized
// children), or null.
function findInSubtree(node, targetId) {
  if (!targetId) return null;
  for (const child of node.children || []) {
    if (child.id === targetId) return child;
    const found = findInSubtree(child, targetId);
    if (found) return found;
  }
  return null;
}

// Recursive component to render children nodes.
function RenderChildTree({ nodes, onBubbleClick, buildActions, parentPrivacy, privateNoteFor }) {
  return (
    <div>
      {nodes.map((child, index) => {
        const containerStyle = (nodes.length > 1)
          ? { marginLeft: "20px", paddingLeft: "10px", borderLeft: "2px solid var(--border)" }
          : { marginLeft: "0px" };

        return (
          <div key={child.id}>
            <div style={containerStyle}>
              <Bubble
                node={child}
                onClick={onBubbleClick}
                leftAlign={true}
                actions={buildActions ? buildActions(child) : null}
                privateNote={!!privateNoteFor && privateNoteFor(child, parentPrivacy)}
              />
              {child.children && child.children.length > 0 &&
                <RenderChildTree
                  nodes={child.children}
                  onBubbleClick={onBubbleClick}
                  buildActions={buildActions}
                  parentPrivacy={child.privacy_level}
                  privateNoteFor={privateNoteFor}
                />
              }
            </div>
            {index < nodes.length - 1 && (
              <hr style={{ borderColor: "var(--border)", marginLeft: containerStyle.marginLeft }} />
            )}
          </div>
        );
      })}
    </div>
  );
}

// A reply's text while it is written (#367), as it can be shown before
// the final render: quote markers become cards only once the reply is
// complete (their quotes are resolved from the stored content), and share
// fences only turn into a card then — until then the piece shows as text.
const SHARE_FENCE_LINE_RE = /^:::(?:share(?:[ \t]+[A-Za-z]+)?)?[ \t]*\r?$/i;
const partialReplyText = (text) => (text || '')
  .replace(/\{quote(?:_ext)?:\d+\}/g, '')
  .split('\n')
  .filter(line => !SHARE_FENCE_LINE_RE.test(line))
  .join('\n');

// History state for a move from a node to its own pending reply: the
// entry before this one is the reply's parent. A reply that fails then
// goes back to it instead of adding it to the history a second time.
const FROM_PARENT = { fromParent: true };

// A glean's reply (#435), pending or done: its live marker, a glean-again
// marker, or the read prompt right above it.
const isGleaningNode = (node) => {
  const meta = Array.isArray(node?.tool_calls_meta) ? node.tool_calls_meta : [];
  const parent = node?.ancestors?.[node.ancestors.length - 1];
  return !!node?.read_reply
    || meta.some(tc => ['_live', '_read'].includes(tc?.name))
    || ['read', 'read_thread'].includes(parent?.prompt_key);
};

// The browser tab's title for a node: its first line, or a state word
// while an AI reply is still being generated.
const tabTitleFor = (node) => {
  const pending = (node?.node_type === 'llm' || !!node?.llm_model)
    && (node?.llm_task_status === 'pending' || node?.llm_task_status === 'processing');
  if (pending) {
    const meta = Array.isArray(node?.tool_calls_meta) ? node.tool_calls_meta : [];
    const batch = meta.some(tc => tc?.name === '_batch'
                                  && ['submitted', 'cancelling'].includes(tc.status));
    const glean = isGleaningNode(node);
    return `${batch ? 'Processing' : (glean ? 'Gleaning' : 'Thinking')}… — Loore`;
  }
  const firstLine = (node?.content || '')
    .trim().split('\n')[0].replace(/^[#>\s]+/, '').slice(0, 120);
  return firstLine ? `${firstLine} — Loore` : 'Loore';
};

// `nodeId`, `openNode` and `moving` come from NodeDetailWrapper: the id is
// the node this page shows, which stays put while the address has moved on
// to a node that is still loading; `openNode(id, go)` fetches a node before
// `go` changes the address (useNodePrefetch); `moving` is true while another
// node loads, and the billed buttons wait (a second press would start a
// second reply or read).
function NodeDetail({ nodeId: id, openNode, moving }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user: currentUser, setUser, markHasOwnEntries } = useUser();
  const { addToast } = useToast();
  const craftMode = !!currentUser?.craft_mode;
  // Opened from another node: its data was fetched before this page opened
  // (useNodePrefetch), so the page renders at once instead of loading.
  const [node, setNode] = useState(() => peekPrefetchedNode(id));
  const [loading, setLoading] = useState(node == null);
  const [error, setError] = useState("");
  // The fetch answered 404 (or 403): an entry this account may not open,
  // or none at all; the server never says which (#704).
  const [notShared, setNotShared] = useState(false);
  const [showEditOverlay, setShowEditOverlay] = useState(false);
  // The model the LLM Response picker shows: the account's until the
  // picker fills in the thread's (ModelSelector).
  const [selectedModel, setSelectedModel] = useState(currentUser?.preferred_model || null);
  // The model the person picked in that picker on this page, else null.
  const [pickedModel, setPickedModel] = useState(null);
  const handleModelChange = useCallback((model, { picked = false } = {}) => {
    setSelectedModel(model);
    if (picked) setPickedModel(model);
  }, []);
  // The model a reply asked for on this page names (#791): the one picked
  // here, while the picker still shows it. Otherwise none, and the server
  // continues on the thread's model (resolve_chat_model), the account's in
  // a thread with no AI reply yet. The account's model sent unpicked moved
  // the thread to it, and that turn read the whole thread uncached.
  const chatModel = pickedModel && pickedModel === selectedModel ? pickedModel : null;
  // The Read button's own model: reads run only on the read models
  // (#355), so it never shares the LLM Response picker's choice. Null
  // until its picker loads; the backend then picks (resolve_read_model).
  const [readModel, setReadModel] = useState(null);
  // The read model the person picked in a Glean picker on this page, else
  // null. A Glean names a model only while the picker still shows that
  // pick, and says it was picked (`model_picked`); otherwise it names none
  // and the server takes the default at that moment (resolve_read_model),
  // which follows the both-providers answer, also one given after the
  // page opened (second review of PR 960; LLM Response does the same,
  // #791).
  const [pickedReadModel, setPickedReadModel] = useState(null);
  const handleReadModelChange = useCallback((model, { picked = false } = {}) => {
    setReadModel(model);
    if (picked) setPickedReadModel(model);
  }, []);
  const gleanModel = pickedReadModel && pickedReadModel === readModel ? pickedReadModel : null;
  // The picker asks for its default again when the both-providers answer
  // or the account's own provider changes (an answer given in the dialog
  // over this page, or on the Account page).
  const gleanDefaultKey = [
    currentUser?.profile_both_providers, currentUser?.profile_both_providers_answered_at,
    currentUser?.profile_provider,
  ].join('|');
  const [llmTaskNodeId, setLlmTaskNodeId] = useState(null);
  // True from the click until POST /nodes/:id/llm answers: the spinner is
  // otherwise driven by the returned node id, so the round trip (a cold
  // dev server can take seconds) showed a button that ignored the click.
  const [llmRequesting, setLlmRequesting] = useState(false);
  const [quotes, setQuotes] = useState({});
  const [externalQuotes, setExternalQuotes] = useState({});
  // Bumped when another bubble in the thread is edited or deleted: the
  // focal content (and so its quote markers) is unchanged, but a quoted
  // node may be that bubble, so the resolved quotes must be refetched.
  const [quotesVersion, setQuotesVersion] = useState(0);
  // How many edits were saved here: the reply form follows each (parentEdits).
  const [editsSaved, setEditsSaved] = useState(0);
  const [pinLoading, setPinLoading] = useState(false);
  const [voiceLoading, setVoiceLoading] = useState(false);
  const [readLoading, setReadLoading] = useState(false);
  // The Glean source chosen in a Glean group's list on this page
  // (NEWS_GLEAN_V1); it is remembered on the server too. Null: the
  // group's own default (the reply's source, else the user's choice).
  const [pickedSource, setPickedSource] = useState(null);
  useEffect(() => { setPickedSource(null); }, [id]);
  const [toolActionsExpanded, setToolActionsExpanded] = useState(false);
  const [showPromptEditConfirm, setShowPromptEditConfirm] = useState(false);
  // Per-bubble action targets. The kebab on any rendered Bubble (focal,
  // ancestor, child) sets exactly one of these via setExclusiveTarget.
  const [replyTarget, setReplyTarget] = useState(null);
  const [editTarget, setEditTarget] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  // A confirmed delete that would leave a text/voice session with only
  // its system prompt: { targetId, withDescendants }. The follow-up
  // dialog asks whether to delete the prompt as well.
  const [pendingPromptDelete, setPendingPromptDelete] = useState(null);
  const setExclusiveTarget = useCallback((slot, value) => {
    setReplyTarget(slot === 'reply' ? value : null);
    setEditTarget(slot === 'edit' ? value : null);
    setDeleteTarget(slot === 'delete' ? value : null);
  }, []);
  // Edit opens on the entry as it is now, not on the page's copy (#799
  // review): after a refused Save the page still shows the older text, and
  // a form opened on it would write into the older edit's draft. The entry
  // is read first; the page's copy is the fallback (its Save is still
  // checked against the stored text). The focal entry's text on the page
  // follows.
  const openEdit = useCallback(async (target) => {
    let current = target;
    try {
      const fresh = (await api.get(`/nodes/${target.id}`)).data;
      if (fresh && fresh.id === target.id) {
        current = { ...target, ...fresh };
        setNode((prev) => (prev && prev.id === fresh.id && prev.content !== fresh.content
          ? { ...prev, content: fresh.content, interrupted: fresh.interrupted } : prev));
      }
    } catch (err) {
      console.error('Could not read the entry before editing:', err);
    }
    setExclusiveTarget('edit', current);
  }, [setExclusiveTarget]);
  // autoGenerate is shared across the whole text-mode experience — the
  // NodeDetailWrapper uses `key={id}` which remounts NodeDetail on every
  // node navigation, so local useState would reset the toggle. Persist to
  // localStorage so it survives the remount.
  const [autoGenerate, setAutoGenerateState] = useState(() => {
    const stored = localStorage.getItem('loore_auto_generate');
    return stored === null ? true : stored === 'true';
  });
  const setAutoGenerate = useCallback((next) => {
    setAutoGenerateState(prev => {
      const resolved = typeof next === 'function' ? next(prev) : next;
      localStorage.setItem('loore_auto_generate', String(resolved));
      return resolved;
    });
  }, []);
  const highlightedNodeRef = useRef(null);
  // The AI's calls that change the user's data and wait for their
  // approval (Peter, 2026-11-12): the server's pending_approvals for this
  // thread. The dialog shows one reply's calls at a time, opens by itself
  // when calls are found, and closing it decides nothing.
  const approvals = useToolApprovals();
  const {
    pending: pendingApprovals, open: approvalsOpen, setOpen: setApprovalsOpen,
    show: showApprovals, refresh: refreshThreadApprovals,
  } = approvals;
  const refreshApprovals = useCallback(() => {
    refreshThreadApprovals(id);
  }, [id, refreshThreadApprovals]);

  // `autoGenerate` is the single source of truth. Defaults to true on
  // a fresh install (see useState initializer) and persists across
  // remounts via localStorage. The toggle is only visible in Craft
  // mode, but the stored preference governs behavior in both modes so
  // the UI state always matches observed behavior.
  //
  // PUBLIC threads (#228) are the exception: generation there is always a
  // deliberate act — auto-generate is forced off (and its toggle hidden),
  // and the explicit LLM Response bar shows for the node's owner instead.
  // The same holds for a node shared with circles (Peter, 2026-11-12:
  // "autogenerate is off in public threads and circles and can't be
  // turned on"); there the toggle shows, off and disabled.
  const isPublicThread = node?.privacy_level === 'public';
  // A SHARED thread (Circles): an AI reply is generated the way it is in
  // a private thread. Any member, the author or a reader, can press LLM
  // Response under their own nodes of the thread, as in a public thread
  // (Peter, 2026-11-12: "public rule"); the reply is written by that
  // member's own AI and carries their name. Like every
  // AI reply it is created private (Peter, 2026-11-12): only its
  // requester reads it until they share it with the thread through Edit.
  // Auto-generate is off in the thread, for the author too, as in a
  // public thread.
  const audience = node?.audience || null;
  const isSharedThread = !!audience;
  // The user's own Only-me node in a shared thread (their AI reply kept
  // to themselves, or a node of their Only-me branch): an AI reply under
  // it is an Only-me reply in that thread, and the server says what it
  // reads of the user's data and the key the request must carry
  // ({ entry_id, ai_reads, ai_reads_key }).
  const threadReads = (!audience && node?.thread_ai_reads) || null;
  const isForeignShared = isSharedThread && !audience.is_author;
  const autoGenerateLocked = isSharedPrivacy(node?.privacy_level);
  const autoGenerateActive = autoGenerateLocked ? false : autoGenerate;
  // The "Generate an AI reply?" dialog while it is open:
  // { resolve, reads, ack, store }: the list it shows, what to send as
  // ai_reads_ack once the user agrees, and what "Don't ask again" stores.
  const [aiReplyDialog, setAiReplyDialog] = useState(null);
  // What the server last said an AI reply here reads of the requester's
  // data, when a request was refused because it had changed (409
  // circle_ai_reads_changed): { ai_reads, ai_reads_key }. It replaces
  // the values the page was loaded with.
  const [aiReadsChanged, setAiReadsChanged] = useState(null);

  // LLM completion polling - enabled automatically when llmTaskNodeId is set
  // Batch stage ({ca_tweets}): the synchronous part is done and the turn
  // is queued at the provider (minutes, up to 24 h). Poll slowly and
  // don't time out at the hook's 30-minute default.
  const batchMeta = Array.isArray(node?.tool_calls_meta)
    ? node.tool_calls_meta.find(tc => tc?.name === '_batch'
                                     && ['submitted', 'cancelling'].includes(tc.status))
    : null;
  // (Only the pending node's own meta counts here: on the parent page the
  // batch stage triggers a navigation to that node — see the completion
  // effect — so the slow cadence is needed there, not before.)
  const isBatchWait = !!batchMeta;
  const {
    status: llmStatus,
    data: llmData,
    error: llmError
  } = useAsyncTaskPolling(
    llmTaskNodeId ? `/nodes/${llmTaskNodeId}/llm-status` : null,
    {
      enabled: !!llmTaskNodeId,  // Auto-start when llmTaskNodeId is set
      interval: isBatchWait ? 15000 : 2000,
      maxDuration: isBatchWait ? 25 * 60 * 60 * 1000 : 30 * 60 * 1000,
      // A finished Read reply counts as opened (FeedRender.opened_at) only
      // for a poll from a visible tab; this page polls in the background
      // too (batch reads take up to 25 h).
      reportVisible: true,
    }
  );

  // #367: a pending reply's text while the model writes it. The node
  // fetch carries the text so far; the stream brings the rest. (A batch
  // read is never streamed.)
  const replyStreaming = !!node && (node.node_type === 'llm' || !!node.llm_model)
    && (node.llm_task_status === 'pending' || node.llm_task_status === 'processing')
    && !isBatchWait;
  const { text: streamText } = useLlmTextStream(
    replyStreaming ? node.id : null,
    { enabled: replyStreaming, initialText: node?.streaming_content || '' },
  );

  // Loads once per node: NodeDetailWrapper keys this component by id, so
  // `loading` starts true unless the node came with the click.
  useEffect(() => {
    setError("");
    setQuotes({}); // Reset quotes when node changes
    setExternalQuotes({});
    // Opened from another node: the request made before this page opened
    // (settled, or still in flight after a slow answer), not a second one.
    (takePrefetchedNode(id) || api.get(`/nodes/${id}`))
      .then((response) => {
        setNode(response.data);
        setLoading(false);
        showApprovals(response.data?.pending_approvals);
        // /node/<id> is server-rendered: a private node arrives in the
        // "Not found" shell (404 for private-or-missing alike, so ids can't
        // be probed), so the tab title has to be set here once the
        // logged-in fetch succeeds — same first-line rule PublicThreadPage
        // uses. Reset on unmount below.
        document.title = tabTitleFor(response.data);
        // Human-readable address (#228): when the node has a permalink and
        // we arrived via /node/<id>, show the pretty URL instead. Display
        // only — router state is untouched, and revisiting the pretty URL
        // resolves through the permalink route.
        if (response.data.permalink
            && window.location.pathname === `/node/${id}`) {
          window.history.replaceState(null, '', response.data.permalink);
        }
      })
      .catch((err) => {
        console.error(err);
        // 404 covers missing, deleted and not-shared-with-you alike (the
        // backend never says which), so the message has to as well.
        if (err.response && (err.response.status === 404 || err.response.status === 403)) {
          setNotShared(true);
        } else {
          setError("Error fetching node details.");
        }
        setLoading(false);
      });
    return () => {
      document.title = 'Loore';
    };
  }, [id, showApprovals]);

  // In a thread of two Home has no line about what stands on this page.
  useThreadShown(node);

  // Keep the tab title with the content: a pending reply loads as its
  // placeholder text and is patched in place when the batch lands, so
  // the title set on fetch would otherwise stay "[LLM response generation
  // pending...]" for the finished reply.
  useEffect(() => {
    if (node) document.title = tabTitleFor(node);
  }, [node]);

  // Fetch quote data when node loads (if content contains {quote:ID} /
  // {quote_ext:ID} placeholders). Keyed on the markers themselves, not the
  // node object: a checklist toggle or an in-place patch replaces the
  // object without changing which quotes the content holds (#321).
  const quoteMarkers = (node?.content?.match(/\{quote(?:_ext)?:\d+\}/g) || []).join(',');
  useEffect(() => {
    if (!quoteMarkers) return;

    // Fetch quotes for this node
    api
      .get(`/nodes/${id}/resolve-quotes`)
      .then((response) => {
        if (response.data.has_quotes && response.data.quotes) {
          setQuotes(response.data.quotes);
        }
        if (response.data.has_quotes && response.data.external_quotes) {
          setExternalQuotes(response.data.external_quotes);
        }
      })
      .catch((err) => {
        console.error("Error fetching quotes:", err);
        // Don't show error to user - quotes will just not render
      });
  }, [id, quoteMarkers, quotesVersion]);

  // Scroll to the focal node once, after its thread loads. Keyed on the
  // id: checklist toggles, the "+" insert, edits and in-place LLM patches
  // all replace the node object, and each of those used to scroll the page
  // back to the top of the focal node (#321).
  const focalId = node?.id;
  const scrolledToIdRef = useRef(null);
  // A shared entry opened by its reader starts with who can read it.
  const startsWithReaders = isForeignShared && !node?.ancestors?.length;
  useEffect(() => {
    if (loading || focalId == null || !highlightedNodeRef.current) return;
    if (scrolledToIdRef.current === focalId) return;
    scrolledToIdRef.current = focalId;
    if (startsWithReaders) {
      window.scrollTo(0, 0);
      return;
    }
    highlightedNodeRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [loading, focalId, startsWithReaders]);

  // If we arrived with ?awaitLlm=NID (e.g. from WritePage), pick up the
  // pending LLM task and poll it here.
  // Re-runs when `id` changes so internal navigations to another node
  // with ?awaitLlm= also take effect (react-router reuses the component).
  // An entry that arrives with its reply pending (?awaitLlm= another
  // node) goes on to that reply at once (#367): it shows the model
  // thinking, then the text as it is written. The entry keeps its own
  // history step (the param is dropped first, so a back press lands on
  // the entry and stays there). Handled once: StrictMode runs this twice
  // in development, and a second hand-off would push the reply again.
  const awaitLlmHandledRef = useRef(null);
  useEffect(() => {
    const awaitLlm = searchParams.get('awaitLlm');
    if (awaitLlm && awaitLlmHandledRef.current !== awaitLlm) {
      awaitLlmHandledRef.current = awaitLlm;
      const next = new URLSearchParams(searchParams);
      next.delete('awaitLlm');
      setSearchParams(next, { replace: true, state: location.state });
      if (String(awaitLlm) === String(id)) {
        setLlmTaskNodeId(parseInt(awaitLlm, 10));
      } else {
        navigate(`/node/${awaitLlm}?awaitLlm=${awaitLlm}`,
                 { state: FROM_PARENT });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Opening a pending LLM node directly (the batch wait parks the view
  // there) resumes polling on it, so the reply patches in when it lands.
  useEffect(() => {
    if (!node || llmTaskNodeId) return;
    const pending = (node.node_type === 'llm' || !!node.llm_model)
      && (node.llm_task_status === 'pending' || node.llm_task_status === 'processing');
    if (pending && String(node.id) === String(id)) {
      setLlmTaskNodeId(node.id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node?.id, node?.llm_task_status]);

  // editTarget drives Edit's two-path branch: prompt-rooted nodes show
  // a confirmation first; everything else opens the edit overlay
  // directly. Both paths route through editTarget.id, so focal and
  // non-focal edits share one code path.
  useEffect(() => {
    if (!editTarget) return;
    if (editTarget.context_artifacts?.prompt) {
      setShowPromptEditConfirm(true);
    } else {
      setShowEditOverlay(true);
    }
  }, [editTarget]);

  // Handle LLM completion. Both branches require llmTaskNodeId: after it
  // is cleared, this effect re-runs once (llmTaskNodeId is a dep) while
  // llmStatus/llmData are still stale — the polling hook resets them a
  // render later — and without the guard that stale pass acts twice
  // (duplicate toast / duplicate navigation). While another node loads
  // (`moving`), this page may be on its way out (a back press, a click):
  // it acts on the result only if it stays (the move is undone).
  useEffect(() => {
    if (!llmTaskNodeId || moving) return;
    if (llmStatus === 'completed' && llmData) {
      // Prefer the id of the node returned in payload; fall back to the
      // polled node id (llmTaskNodeId).
      const completedId = llmData.node?.id || llmTaskNodeId;
      // Within-turn retrieval (#158): an interim node carries a
      // continuation_node_id pointing at the node that holds (or will hold)
      // the answer. Follow the chain — view the continuation and keep polling
      // it — so the interim retrieval step renders as its own bubble and the
      // final answer arrives in the next. Repeats for each retrieval round.
      if (llmData.continuation_node_id) {
        const contId = llmData.continuation_node_id;
        // This turn's own text is done: shown as finished, should the
        // page stay (a back press while the continuation loads).
        if (String(completedId) === String(id)) {
          setNode(prev => prev ? {
            ...prev,
            content: llmData.content ?? prev.content,
            interrupted: llmData.interrupted,
            tool_calls_meta: llmData.tool_calls_meta ?? prev.tool_calls_meta,
            llm_task_status: 'completed',
          } : prev);
        }
        // Navigate WITH ?awaitLlm so polling re-establishes on the
        // continuation node — NodeDetail remounts on :id change, so bare
        // llmTaskNodeId state would be lost (this matches WritePage's
        // handoff). The awaitLlm effect picks it up after the remount.
        setLlmTaskNodeId(null);
        navigate(`/node/${contId}?awaitLlm=${contId}`, { state: FROM_PARENT });
        return;
      }
      if (completedId && String(completedId) === String(id)) {
        // We're already viewing the pending LLM node — patch its state
        // in place so the rendered content switches from "Thinking…" to
        // the final response without a navigation jump.
        setNode(prev => prev ? {
          ...prev,
          content: llmData.content ?? prev.content,
          interrupted: llmData.interrupted,
          tool_calls_meta: llmData.tool_calls_meta ?? prev.tool_calls_meta,
          feed_picks_count: llmData.feed_picks_count ?? prev.feed_picks_count,
          llm_task_status: 'completed',
          // How long the thread is with this reply in it (#648): the
          // notice or the limit shows on this turn, not the next.
          thread_length: llmData.thread_length !== undefined
            ? llmData.thread_length : prev.thread_length,
          thread_length_message: llmData.thread_length !== undefined
            ? (llmData.thread_length_message || null)
            : prev.thread_length_message,
        } : prev);
        // Calls the reply made that wait for the user's approval.
        refreshApprovals();
        // A finished gleaning also has its render now (which day it read,
        // how many tweets: the window line and the empty day's count),
        // which the poll does not carry: fetch the node once more.
        if (isGleaningNode(node)) {
          api.get(`/nodes/${id}`)
            .then((res) => {
              if (res.data?.llm_task_status === 'completed') setNode(res.data);
            })
            .catch(() => {});
        }
      } else if (completedId) {
        navigate(`/node/${completedId}`);
      }
      setLlmTaskNodeId(null);
    } else if (llmData?.stage === 'batch'
               && String(llmTaskNodeId) !== String(id)) {
      // The turn is queued in a provider batch: the generate button's job
      // is done. Hand the wait to the pending node itself (it shows
      // "Processing" and keeps polling slowly via the effect above).
      setLlmTaskNodeId(null);
      navigate(`/node/${llmTaskNodeId}`);
    } else if (llmStatus === 'cancelled') {
      // A read withdrawn before it ran (the spend cap was reached while
      // it was queued): nothing was billed. The node's text says only
      // that it was cancelled; the error, sent to the owner only, says
      // why, here as a toast and under the text (ReadCancelledLine).
      addToast(llmData?.error || 'Read cancelled', 8000);
      if (String(llmTaskNodeId) === String(id)) {
        setNode(prev => prev ? {
          ...prev,
          content: llmData?.content ?? prev.content,
          tool_calls_meta: llmData?.tool_calls_meta ?? prev.tool_calls_meta,
          llm_task_status: 'cancelled',
          llm_task_error: llmData?.error ?? prev.llm_task_error,
        } : prev);
      }
      setLlmTaskNodeId(null);
    } else if (llmStatus === 'failed') {
      const lengthRefusal = llmData?.error_code === THREAD_TOO_LONG_CODE;
      // A Glean refused for the thread's length (#746): its refusal never
      // counts as the thread's length (#717), so the entry this page goes
      // back to shows no limit. The toast gives the server's sentence.
      if (lengthRefusal && String(llmTaskNodeId) === String(id)
          && isGleaningNode(node)) {
        addToast(llmData?.error || THREAD_LIMIT_TEXT, 8000);
      } else if (lengthRefusal) {
        // Refused for the thread's length (#648): the reply form of the
        // entry says so, with the way to a new thread, instead of a toast.
        if (String(llmTaskNodeId) !== String(id)) {
          setNode(prev => (prev ? {
            ...prev, thread_length: 'limit',
            thread_length_message: llmError || null,
          } : prev));
        }
      } else {
        // Toast, never setError — setError replaces the entire thread view
        // with the raw failure text, hiding the thread and the inline form.
        addToast(llmError || 'LLM response generation failed', 8000);
      }
      // awaitLlm flows can park the view on the pending LLM node itself;
      // on failure that's an empty dead node — hop to its parent (the
      // user's entry). Arrived from the parent: go back to it. Otherwise
      // replace the dead history entry, so a back press walks real nodes.
      if (String(llmTaskNodeId) === String(id)) {
        const parent = node?.ancestors?.[node.ancestors.length - 1];
        const letterCode = currentUser?.cohort?.code;
        if (parent && !parent.deleted && letterCode
            && parent.prompt_key === REFLECTION_PROMPT_KEY) {
          navigate(letterPath(letterCode), { replace: true });
        } else if (parent && !parent.deleted) {
          if (location.state?.fromParent) {
            navigate(-1);
          } else {
            navigate(`/node/${parent.id}`, { replace: true });
          }
        }
      }
      setLlmTaskNodeId(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [llmStatus, llmData, llmError, navigate, id, llmTaskNodeId, moving]);

  // While the reply this page shows is pending, its tool_calls_meta
  // follows the poll (#386). A read is fetched as soon as it starts,
  // before the worker has submitted its batch, and only the poll then
  // reports the "_batch" entry. With it on the node the page says
  // "Processing…", polls at the batch cadence (15 s, for up to 25 h)
  // and closes the text stream (a batch is never streamed). Without it
  // the page said "Thinking…" until a refresh, and its 30-minute poll
  // could end long before the batch did.
  const polledMeta = llmData?.tool_calls_meta;
  useEffect(() => {
    if (!llmTaskNodeId || String(llmTaskNodeId) !== String(id)) return;
    if (llmStatus !== 'pending' && llmStatus !== 'processing') return;
    if (!Array.isArray(polledMeta)) return;
    setNode(prev => (
      prev && JSON.stringify(prev.tool_calls_meta) !== JSON.stringify(polledMeta)
        ? { ...prev, tool_calls_meta: polledMeta }
        : prev
    ));
  }, [llmTaskNodeId, id, llmStatus, polledMeta]);

  // Ticks and the row "+" in the entry's checklists (#795): shown at once,
  // saved only over the text the page shows (base_content), one after the
  // other; refused when the entry changed elsewhere, then undone with a
  // toast that asks for a reload.
  const nodeRef = useRef(node);
  nodeRef.current = node;
  const applyChecklistEdit = useChecklistEdits({
    getContent: (key) => (nodeRef.current && nodeRef.current.id === key ? nodeRef.current.content : null),
    setContent: (key, content) => setNode(prev => (prev && prev.id === key ? { ...prev, content } : prev)),
    save: (key, content, base) => api.put(`/nodes/${key}`, { content, base_content: base }),
    newerMessage: NEWER_ENTRY_MESSAGE,
    notify: addToast,
  });
  // `occurrence` of `count`: which of the lines with this text was clicked,
  // so equal lines are not ticked together (MarkdownBody, toggleCheckbox).
  const handleCheckboxToggle = useCallback((itemText, checked, occurrence, count) => applyChecklistEdit(
    nodeRef.current?.id, tickEdit(itemText, checked, occurrence, count), "Couldn't save change",
  ), [applyChecklistEdit]);
  const handleTaskInsert = useCallback((afterItemText, newText, occurrence, count) => applyChecklistEdit(
    nodeRef.current?.id, insertEdit(afterItemText, newText, occurrence, count), "Couldn't add task",
  ), [applyChecklistEdit]);

  // The action row: [LLM Response | model] [Read further | model]. When
  // the second group wraps onto a line of its own (a phone), the row
  // becomes a two-column grid, buttons in one column and pickers in the
  // other, so the two button/picker divides line up. Back to one line when
  // there is room again (the width both groups took side by side is kept
  // from when the wrap was seen).
  const [actionsStacked, setActionsStacked] = useState(false);
  const actionRowEl = useRef(null);
  const actionRowObserver = useRef(null);
  const actionsFlatWidth = useRef(0);
  const checkActionsStacked = useCallback(() => {
    const row = actionRowEl.current;
    if (!row) return;
    const groups = row.querySelectorAll('[data-action-group]');
    if (groups.length < 2) {
      setActionsStacked(false);
      return;
    }
    const style = window.getComputedStyle(row);
    if (style.display === 'grid') {
      if (row.clientWidth >= actionsFlatWidth.current) setActionsStacked(false);
      return;
    }
    const [first, second] = groups;
    if (second.offsetTop > first.offsetTop) {
      actionsFlatWidth.current = first.offsetWidth + second.offsetWidth
        + (parseFloat(style.columnGap) || 0);
      setActionsStacked(true);
    }
  }, []);
  const actionRowRef = useCallback((el) => {
    actionRowObserver.current?.disconnect();
    actionRowObserver.current = null;
    actionRowEl.current = el;
    if (el && typeof ResizeObserver !== 'undefined') {
      actionRowObserver.current = new ResizeObserver(() => checkActionsStacked());
      actionRowObserver.current.observe(el);
    }
  }, [checkActionsStacked]);
  // After every render: a new model label can change the widths.
  useLayoutEffect(() => { checkActionsStacked(); });

  // First letters: in an invited person's private reflection only, the
  // reading record's "a text draft started" (the reply form's first input).
  const onReflectionDraft = useReflectionSignals({
    nodeId: node?.id, isReflection: isReflectionThread(node),
  });
  // The first reflection's limit before the free period starts (#849):
  // the reply form gives way to a button that opens the dialog. Asked
  // again on each node of the thread (each reply moves the page on).
  const reflectionClosed = useFirstReflectionLimit(
    currentUser, isReflectionThread(node), node?.id);
  // After the free period ended without a subscription (#849): the
  // thread is read, and the reply form gives way to the way to subscribe.
  // Only while the account is not let in (subscription state "none"), when
  // the server refuses a new turn: one that subscribed since, and also one
  // whose subscription then ended ("lapsed"), writes as before.
  const reflectionEnded = notLetIn(currentUser) && freePeriodEnded(currentUser)
    && isReflectionThread(node);

  if (loading) return <div style={{ color: "var(--text-muted)", padding: "20px" }}>Loading node...</div>;
  if (notShared) return <NotSharedNotice />;
  if (error) return <div style={{ color: "var(--accent)", padding: "20px" }}>{error}</div>;
  if (!node) return <div style={{ color: "var(--text-muted)", padding: "20px" }}>No node found.</div>;

  const handleBubbleClick = (nodeId, e) => {
    if (e && (e.metaKey || e.ctrlKey)) {
      window.open(`/node/${nodeId}`, '_blank');
    } else {
      openNode(nodeId, () => navigate(`/node/${nodeId}`));
    }
  };

  // Mirror the focal isOwner derivation (same as NodeDetail.js:216) for
  // any ancestor or child node, using the user_id / parent_user_id
  // fields added in the matching backend change.
  // An AI reply in a shared thread (Circles) names who asked for it
  // (human_owner_username): there the reply is that person's, whoever
  // wrote the node it stands under.
  const ownedByMe = (n) => !!currentUser && (
    n.user_id === currentUser.id
    || (n.node_type === "llm" && (n.human_owner_username
      ? n.human_owner_username === currentUser.username
      : n.parent_user_id === currentUser.id))
  );

  // "Glean for this reflection" (#435): in a thread NOT started from the
  // Glean card, the way to glean is the entry's menu, at any time, days
  // later too. Not on a system prompt (no reflection there) nor on a
  // reply still being written or kept away from AI.
  // Glean's sources (NEWS_GLEAN_V1): the ones the menus offer; without
  // the experiment the one source is People while Glean is on, so this
  // is the glean_enabled test it replaces.
  const gleanSources = gleanSourcesOf(currentUser);
  const gleanKeys = gleanSources.map((s) => s.key);
  // The user's own source: the one chosen on this page, else the one
  // remembered for them. "Glean for this reflection" gleans it.
  const userSource = pickedSource && gleanKeys.includes(pickedSource)
    ? pickedSource : chosenSource(currentUser, gleanSources);
  // The account's Default AI usage is None: nothing is sent to a model,
  // whatever an entry is marked (Peter, 2026-12-14), so no control here
  // starts a request (LLM Response, Try again, Glean, Auto-generate).
  const accountOff = accountAiOff(currentUser);
  const gleanFromMenu = (n, owned = ownedByMe(n)) => gleanSources.length > 0
    && !node?.glean_thread && owned && !n.deleted && !n.is_system_prompt
    && n.ai_usage !== 'none' && !accountOff
    && !['pending', 'processing'].includes(n.llm_task_status);
  // A failed reply is never read (#435 review): a glean asked for on one,
  // from its menu or with the Glean button under it, starts from its
  // parent. The server applies the same rule.
  const gleanTargetOf = (n) => {
    if (!(n.node_type === 'llm' || n.llm_model) || n.llm_task_status !== 'failed') return n.id;
    const ancestors = node.ancestors || [];
    if (n.id === node.id) return ancestors.length ? ancestors[ancestors.length - 1].id : n.id;
    const i = ancestors.findIndex((a) => a.id === n.id);
    if (i > 0) return ancestors[i - 1].id;
    const parentIn = (kids, parentId) => {
      for (const c of kids || []) {
        if (c.id === n.id) return parentId;
        const found = parentIn(c.children, c.id);
        if (found) return found;
      }
      return null;
    };
    return parentIn(node.children, node.id) ?? n.id;
  };
  const gleanMenuItem = (n) => ({
    label: GLEAN_MENU_LABEL,
    action: () => handleReadFromNode(gleanTargetOf(n), userSource),
    color: 'var(--text-primary)',
  });

  // "Is there something in this to give?": an entry the viewer wrote, that
  // nobody else reads and AI may read. The server says why when it can't.
  const givableFromMenu = (n) => ownedByMe(n) && !!currentUser?.share_suggest_available
    && n.node_type === 'user' && !n.llm_model && !n.is_system_prompt && !n.deleted && !accountOff
    && n.privacy_level === 'private' && n.ai_usage !== 'none';
  const giftMenuItem = (n) => ({
    label: ENTRY_LABEL,
    action: () => lookForGift(n.id),
    color: 'var(--text-primary)',
  });
  const lookForGift = async (nodeId) => {
    try {
      await api.post('/share-suggestions/looks', { node_id: nodeId });
      navigate('/share');
    } catch (err) {
      addToast(errorOf(err), 8000);
    }
  };

  const buildActions = (n) => {
    // `kind` is the stable identifier — Bubble pulls the reply action
    // out of this list to wire the comment-icon click. The label is
    // free to change without breaking that coupling.
    const actions = [{
      kind: 'reply',
      label: 'Reply',
      action: () => setExclusiveTarget('reply', n),
      color: 'var(--text-primary)',
    }];
    if (ownedByMe(n)) {
      actions.push({
        label: 'Edit',
        action: () => openEdit(n),
        color: 'var(--text-primary)',
      });
      actions.push({
        label: 'Delete',
        action: () => setExclusiveTarget('delete', n),
        color: 'var(--accent)',
      });
      if (gleanFromMenu(n)) actions.push(gleanMenuItem(n));
      if (givableFromMenu(n)) actions.push(giftMenuItem(n));
    }
    return actions;
  };

  // For user-typed nodes: owner must match current user
  // For LLM nodes: parent node's owner must match current user (they requested the response)
  // (In a shared thread the server names the requester of an AI reply,
  // human_owner_username; see ownedByMe.)
  // "No other user sees this reply": the viewer's own AI reply, private, under
  // a node other people can read (public, or shared with circles).
  const privateNoteFor = (n, parentPrivacy) => onlyYouSeeReply(
    n, parentPrivacy, ownedByMe(n));

  const isOwner = node.user && currentUser && (
    node.user.id === currentUser.id ||
    (node.node_type === "llm" && (node.human_owner_username
      ? node.human_owner_username === currentUser.username
      : node.parent_user_id === currentUser.id))
  );

  const canPin = isOwner && node.privacy_level !== "private";
  const isPinned = !!node.pinned_at;

  const handlePin = async () => {
    if (pinLoading) return;
    setPinLoading(true);
    try {
      if (isPinned) {
        await api.delete(`/nodes/${id}/pin`);
        setNode({ ...node, pinned_at: null });
      } else {
        const res = await api.post(`/nodes/${id}/pin`);
        setNode({ ...node, pinned_at: res.data.pinned_at });
      }
    } catch (err) {
      console.error("Error toggling pin:", err);
      setError(err.response?.data?.error || "Error toggling pin.");
    }
    setPinLoading(false);
  };

  // The thread's root as this page knows it: the topmost ancestor the
  // viewer can see, else the node itself. The orphaned-prompt check, the
  // prompt dialog's copy and the landing once the session is gone all
  // read this one node, so the dialog's "leaves your public page" and
  // the page the delete lands on agree in a mixed-privacy thread too.
  const threadRoot = node.ancestors?.length ? node.ancestors[0] : node;

  const handleConfirmDelete = ({ withDescendants }) => {
    if (!deleteTarget) return;
    const targetId = deleteTarget.id;
    setDeleteTarget(null);
    // Would this leave the session with only its system prompt? The
    // root would stay alive and the Log would show a card whose title
    // and preview are the prompt text. Ask before that happens. Only a
    // system-prompt thread can end up there, and the root is already on
    // the page, so other threads skip the round trip. The check is
    // advisory: if it fails, the delete goes ahead as asked.
    if (!threadRoot.is_system_prompt || targetId === threadRoot.id) {
      performDelete(targetId, withDescendants, false);
      return;
    }
    api
      .get(`/nodes/${targetId}/delete-impact`, { params: { delete_descendants: withDescendants } })
      .then((r) => (r.data && r.data.orphaned_system_prompt_id) || null)
      .catch(() => null)
      .then((promptRootId) => {
        if (promptRootId) {
          setPendingPromptDelete({ targetId, withDescendants });
        } else {
          performDelete(targetId, withDescendants, false);
        }
      });
  };

  const handleConfirmPromptDelete = ({ includePrompt }) => {
    if (!pendingPromptDelete) return;
    const { targetId, withDescendants } = pendingPromptDelete;
    setPendingPromptDelete(null);
    // One request either way: the answer rides along as a flag and the
    // server re-checks under the root's lock that nothing else is left,
    // so an entry that arrived since the check (another device, the
    // Voice chain) keeps the session.
    performDelete(targetId, withDescendants, includePrompt);
  };

  const performDelete = (targetId, withDescendants, includePrompt) => {
    const wasFocal = targetId === node.id;
    api
      .delete(`/nodes/${targetId}`, {
        params: {
          delete_descendants: withDescendants,
          delete_orphaned_prompt: includePrompt,
        },
      })
      .then((response) => {
        const data = response.data || {};
        const n = data.scheduled || 1;
        addToast(
          `Deleted ${n} node${n === 1 ? "" : "s"}`,
          3000,
        );
        // Where to land when nothing of this thread is left to show:
        // public roots live in the Commons, everything else in the Log.
        // `listed` is the node whose privacy says which of the two.
        const leaveThread = (listed) => {
          if (listed.privacy_level === "public"
              && currentUser?.share_v1_enabled) {
            navigate("/commons");
          } else {
            navigate("/log");
          }
        };
        // The session root went with the target: nothing of ours is
        // alive in the thread any more (the server took the root only
        // because nothing was left), so there is no node to refetch or
        // walk up to — the page being viewed is the root, the target,
        // or something under them. The root is what was listed, and
        // what the prompt dialog's copy was written from.
        if (data.orphaned_prompt_deleted) {
          leaveThread(threadRoot);
          return undefined;
        }
        // If the cascade swept the focal node away (target is an
        // ancestor of focal AND descendants were included), refetching
        // focal would 404. Treat this like a focal-target delete and
        // walk up to the closest alive ancestor of the deleted target.
        const ancestorIdx = (!wasFocal && withDescendants && node.ancestors)
          ? node.ancestors.findIndex((a) => a.id === targetId)
          : -1;
        const focalCascaded = ancestorIdx !== -1;
        if (!wasFocal && !focalCascaded) {
          // Non-focal target: refetch the focal node so the just-deleted
          // ancestor/child surfaces as a tombstone preview in place.
          return api.get(`/nodes/${id}`).then((r) => {
            setNode(r.data);
            setQuotesVersion((v) => v + 1);
          });
        }
        // Walk up to the closest alive ancestor. For the focal-target
        // case, that's everything in node.ancestors; for the cascade
        // case, it's everything strictly above the deleted target. The
        // immediate parent may itself be a tombstone (chained "this
        // only"), and the surviving ancestor's view shows the just-
        // deleted node as a tombstoned child preview — so the tombstone
        // stays visible without dropping the user on a 404.
        const upperBound = focalCascaded ? ancestorIdx : (node.ancestors?.length ?? 0);
        if (node.ancestors) {
          for (let i = upperBound - 1; i >= 0; i -= 1) {
            if (!node.ancestors[i].deleted) {
              navigate(`/node/${node.ancestors[i].id}`);
              return;
            }
          }
        }
        // No alive ancestor (deleted a root).
        leaveThread(node);
        return undefined;
      })
      .catch((err) => {
        console.error(err);
        setError("Error deleting node.");
      });
  };

  // What an AI reply here reads of the requester's own data, and the
  // key of exactly that list (audience.ai_reads / ai_reads_key; "" when
  // no prompt someone else wrote fills in the requester's data or turns
  // tools on).
  const aiReads = aiReadsChanged
    ? aiReadsChanged.ai_reads : (audience || threadReads)?.ai_reads;
  const aiReadsKey = (aiReadsChanged
    ? aiReadsChanged.ai_reads_key
    : (audience || threadReads)?.ai_reads_key) || '';
  // The prompt is an older version of Loore's own default: the dialog
  // says so (Peter, 2026-11-12).
  const aiReadsOlder = !!(aiReadsChanged
    ? aiReadsChanged.ai_reads_older_default
    : (audience || threadReads)?.ai_reads_older_default);
  // The shared entry whose thread the next AI reply is written in, for
  // what "Don't ask again in this thread" stores.
  const aiReplyEntryId = audience?.entry_id ?? threadReads?.entry_id;

  // Before an AI reply is generated in a shared thread whose prompt
  // someone else wrote reads the requester's data or turns tools on, the
  // dialog says what the reply reads ("Generate an AI reply?", in the
  // private wording: every AI reply is created private, Peter
  // 2026-11-12). With no such prompt (no key) nothing is asked: the reply
  // is the requester's alone. "Don't ask again in this thread" holds for
  // exactly the list it was ticked for: the stored value must carry the
  // key (an agreement stored for a shared reply, the bare key, counts
  // too).
  // `changed` is the server's new list after a refused request: the
  // dialog is then shown whatever is stored.
  // Resolves false when the user cancels, else { ack }: the key the user
  // agreed to (to send as ai_reads_ack), or null when there is none.
  const confirmAiReply = (changed = null) => new Promise((resolve) => {
    const reads = changed ? changed.ai_reads : aiReads;
    const older = changed ? !!changed.ai_reads_older_default : aiReadsOlder;
    const key = (changed ? changed.ai_reads_key : aiReadsKey) || '';
    if ((!isSharedThread && !threadReads) || !key) {
      resolve({ ack: null });
      return;
    }
    const stored = localStorage.getItem(
      aiReplyAckKey(aiReplyEntryId, currentUser?.id)) || '';
    const privateAck = `private:${key}`;
    if (!changed && (stored === privateAck || stored === key)) {
      resolve({ ack: stored });
      return;
    }
    setAiReplyDialog({ resolve, reads, older, ack: privateAck, store: privateAck });
  });

  // *auto*: the request auto-generate makes after an entry, which the
  // server refuses under a node other people can read (409
  // auto_generate_off); LLM Response is the user's own request.
  // *ack*: the key of the list the user agreed to (confirmAiReply).
  const requestLlmFor = async (parentNodeId, { sourceMode = 'textmode', auto = false, ack = null } = {}) => {
    // The same request in every thread. The model is the one picked on
    // this page (chatModel, #791), else none: the server continues on the
    // thread's model, and in someone else's shared thread on the
    // requester's own (resolve_chat_model: no reply made for another
    // person sets it).
    const response = await api.post(`/nodes/${parentNodeId}/llm`, {
      ...(chatModel && { model: chatModel }),
      source_mode: sourceMode,
      ...(auto && { auto_generate: true }),
      ...(ack && { ai_reads_ack: ack }),
    });
    const newNodeId = response.data.node_id;
    if (!newNodeId) throw new Error("Failed to get a task ID for the new LLM node.");
    return newNodeId;
  };

  // Ask the user (when needed), then request the reply. When the server
  // answers that what the reply reads has changed since the user agreed
  // (409 circle_ai_reads_changed), the dialog is shown again with the
  // server's new list and the request repeated with its key. Returns the
  // new node's id, or null when the user cancels.
  // The request is repeated at most once after such a refusal: refused
  // again, for whatever reason, the server's message is shown (the
  // caller's error handling) and nothing more is sent.
  const requestConfirmedLlmFor = async (parentNodeId, { auto = false } = {}) => {
    let agreed = await confirmAiReply();
    let retried = false;
    while (agreed) {
      try {
        return await requestLlmFor(parentNodeId, { ack: agreed.ack, auto });
      } catch (err) {
        const data = err?.response?.data;
        if (retried || err?.response?.status !== 409
            || data?.code !== 'circle_ai_reads_changed') {
          throw err;
        }
        const changed = {
          ai_reads: data.ai_reads || [],
          ai_reads_key: data.ai_reads_key || '',
          ai_reads_older_default: !!data.ai_reads_older_default,
        };
        // The server refused the very key it now names (or names none):
        // asking again would send the same request again. The refusal
        // is shown instead.
        if (changed.ai_reads_key === (agreed.ack || '').replace(/^private:/, '')) throw err;
        retried = true;
        setAiReadsChanged(changed);
        agreed = await confirmAiReply(changed);
      }
    }
    return null;
  };

  // Shared handling for a failed LLM-request (the /nodes/:id/llm POST),
  // used by the explicit button and the auto-generate-on-submit/edit paths.
  // - 402 (monthly spend cap): surfaced globally by SpendCapBanner — return
  //   silently so the thread stays exactly where the user was.
  // - otherwise: toast (llmRequestErrorToast, which Write New Entry uses
  //   too). Never setError() here — that replaces the whole node view
  //   (thread, inline form and all) with the failure text and strands the
  //   user on a dead end.
  const handleLlmRequestError = (err) => {
    console.error(err);
    // The thread is too long for another reply (#648): the reply form
    // says so, with the way to a new thread, in place of LLM Response.
    if (isThreadTooLong(err)) {
      markThreadTooLong(err.response.data?.error);
      return;
    }
    const message = llmRequestErrorToast(err);
    if (message) addToast(message, 8000);
  };

  // The server refused a reply for the thread's length: the page shows the
  // limit as if the thread had come with `thread_length: "limit"`.
  const markThreadTooLong = (message) => {
    setNode((prev) => (prev ? {
      ...prev, thread_length: 'limit', thread_length_message: message || null,
    } : prev));
  };

  // The reply is watched on its own node from the start (#367): the
  // model thinking, then the text as it is written.
  // Approve or reject one waiting call; then the reply's Actions taken
  // say what happened.
  const decideApproval = (item, approve) => approvals.decide(item, approve, () => {
    api.get(`/nodes/${id}`).then((r) => setNode(r.data)).catch(() => {});
  });

  const handleLLMResponse = () => {
    setError("");
    setLlmRequesting(true);
    requestConfirmedLlmFor(id)
      .then((newNodeId) => {
        if (newNodeId) {
          navigate(`/node/${newNodeId}?awaitLlm=${newNodeId}`, { state: FROM_PARENT });
        }
      })
      .catch(handleLlmRequestError)
      .finally(() => setLlmRequesting(false));
  };

  // Gate + fire a child LLM generation under `parentNodeId`. Returns the
  // new pending LLM node id, or null if auto-generate is off or the
  // ancestry blocks AI. Re-checks context at submit time (not just on
  // mount): if ANY node in `chainNodes` has `ai_usage` outside {chat,
  // train}, auto-generate silently skips and toasts the user. Prevents
  // firing an LLM call that would omit parts of the thread from context
  // and produce partial / confusing replies.
  // *privacyLevel* is the new entry's: a public (or circles) entry gets
  // no automatic reply, whatever the page it was written on (Peter,
  // 2026-11-12).
  const tryAutoGenerateFor = async (parentNodeId, chainNodes, privacyLevel) => {
    if (!autoGenerateActive) return null;
    if (isSharedPrivacy(privacyLevel)) return null;
    // Too long for another reply already (#648): the entry is written, no
    // reply is asked for (the server would refuse it).
    if (chainNodes?.[0]?.thread_length === 'limit') return null;
    if (!contextAllowsAi(chainNodes)) {
      setAutoGenerate(false);
      addToast(
        'Turning off auto-generate. AI usage on some nodes is turned off.',
        8000,
      );
      return null;
    }
    // Under the user's own Only-me node in a shared thread the automatic
    // reply asks first too, when the thread's prompt reads their data.
    try {
      return await requestConfirmedLlmFor(parentNodeId, { auto: true });
    } catch (err) {
      if (isAutoGenerateOff(err)) return null;
      throw err;
    }
  };

  // The inline form saved an entry; asks for its automatic reply. `data` is
  // the newly-created child node from the backend. A long entry is saved as
  // a chain of parts, `tip_id` the last: the reply is asked under it, so it
  // reads the whole entry, and the page opens there.
  const askForInlineReply = (data, sendKey) => {
    // An answer to an uninvited person's first question is their first
    // entry: Home is the everyday one from now on.
    if (markHasOwnEntries) markHasOwnEntries();
    const newNodeId = data.tip_id || data.id;
    const chain = [node, ...(node.ancestors || [])];
    return askOnce(sendKey, newNodeId, () => tryAutoGenerateFor(
      newNodeId, chain, data.privacy_level));
  };

  // Called by NodeForm after it successfully POSTs /nodes/.
  const handleInlineSuccess = async (data, sendKey) => {
    const newNodeId = data?.tip_id || data?.id;
    if (!newNodeId) return;
    setError("");
    try {
      const llmNodeId = await askForInlineReply(data, sendKey);
      if (llmNodeId) {
        // Through the NEW USER node so it gets its own URL/history step
        // (a back press then walks the actual entries); ?awaitLlm takes
        // the view on from there to the pending response.
        navigate(`/node/${newNodeId}?awaitLlm=${llmNodeId}`);
      } else {
        navigate(`/node/${newNodeId}`);
      }
    } catch (err) {
      // The user's node WAS created; only the LLM request failed. Always
      // land on the new node so it shows, gets its history entry, and the
      // input resets — then surface the failure (402's banner fires
      // globally; the rest toast via handleLlmRequestError).
      navigate(`/node/${newNodeId}`);
      handleLlmRequestError(err);
    }
  };
  // The same when more was typed after Send (#1014): the reply is asked for,
  // the page stays with the form.
  const handleInlineSavedMeanwhile = (data, sendKey) =>
    askForInlineReply(data, sendKey).catch(handleLlmRequestError);

  // A reply typed or recorded under a read reply is a Text-mode message
  // (#323): the backend attaches the textmode prompt under the read reply
  // when no agentic prompt sits above it, so the conversation about the
  // picks runs with the assistant's tools and what the user says there
  // can move their intentions and memory. The read itself never runs
  // under that prompt (the task strips it on read turns). Auto-generate
  // is honoured like Text mode's own entry, and the reply fires
  // server-side, so there is no /nodes/<id>/llm follow-up here.
  // The form's AI usage goes along (a recording carries it on its draft):
  // it defaults to the thread's, not the read reply's 'chat' (#362).
  const submitReadReplyMessage = async ({
    content, privacy_level, ai_usage, streaming_session_id, send_key,
    form_key, revision,
  }) => {
    if (streaming_session_id) {
      // The form's settings as they are now; with AI usage None the
      // recording is a plain note, as a typed one is below.
      const res = await api.post(
        `/drafts/streaming/${streaming_session_id}/save-as-node`,
        {
          content, privacy_level, ai_usage, send_key, parent_id: parseInt(id, 10),
          form_key, revision,
          ...(ai_usage !== 'none' && !accountOff && {
            agentic: true, auto_generate: autoGenerateActive,
            ...(chatModel && { model: chatModel }),
          }),
        },
      );
      return res.data;
    }
    if (ai_usage === 'none' || accountOff) {
      // Kept away from AI: a plain note, no Text-mode prompt and no reply
      // (Text mode requires 'chat' or 'train'). With the account at None
      // the note keeps the thread's setting, for when it allows AI again.
      const res = await api.post('/nodes/', {
        content, parent_id: parseInt(id, 10), privacy_level, ai_usage, send_key,
      });
      return res.data;
    }
    const res = await api.post(`/textmode/from-node/${id}`, {
      content, privacy_level, ai_usage, ...(chatModel && { model: chatModel }),
      auto_generate: autoGenerateActive, send_key,
    });
    return res.data;
  };
  const handleReadReplySuccess = (data) => {
    const userNodeId = data?.user_node_id || data?.id;
    if (!userNodeId) return;
    const suffix = data?.llm_node_id ? `?awaitLlm=${data.llm_node_id}` : '';
    navigate(`/node/${userNodeId}${suffix}`);
  };

  // Shows a saved edit on this page; returns the focal node when that is
  // the one that was edited. Alone when more was typed after Save (#1014):
  // the overlay stays open, and the reply is asked for when that is saved.
  const showEdit = async (data) => {
    const wasFocal = editTarget?.id === node.id;

    // Privacy / AI usage cascaded to the user's replies as well.
    const cascaded = data?.descendants_updated || 0;
    if (cascaded) {
      addToast(
        `Applied to ${cascaded} repl${cascaded === 1 ? "y" : "ies"} too`,
        3000,
      );
    }
    // Replies written from posts fetched from X stay off Train (#689), and
    // those written from what an errand found (A.240).
    const keptNote = keptFromTrainRepliesNote(
      data?.kept_from_train, data?.kept_from_train_message);
    if (keptNote) addToast(keptNote, 8000);

    if (!wasFocal) {
      // Non-focal edit: refetch the focal node so the edited
      // ancestor/child reflects new content. No auto-LLM trigger —
      // the user is in a different conversation context.
      try {
        const refreshed = await api.get(`/nodes/${id}`).then((r) => r.data);
        setNode(refreshed);
        setEditsSaved((n) => n + 1);
        setQuotesVersion((v) => v + 1);
      } catch (err) {
        console.error(err);
      }
      return null;
    }

    // PUT returns the node's own fields only (no ancestors/children —
    // re-serializing the thread on every save was the slow part); the
    // tree we already hold is unchanged by an edit, so merge.
    let updated = data.node ? { ...node, ...data.node } : { ...node, content: data.content };
    if (cascaded) {
      // The replies' settings changed too — the tree we hold is stale.
      try {
        updated = await api.get(`/nodes/${id}`).then((r) => r.data);
      } catch (err) {
        console.error(err);
      }
    }
    setNode(updated);
    setEditsSaved((n) => n + 1);
    return updated;
  };

  // Called after NodeForm successfully PUTs /nodes/<id>. Updates local
  // state, closes the overlay, and — if the edited node is user-authored
  // — fires a fresh LLM child off it. Re-running on a node that already
  // has an LLM child produces a new sibling, i.e. a new branch off the
  // edit. Editing an LLM node never triggers generation: nothing for it
  // to reply to.
  const handleEditSuccess = async (data) => {
    setShowEditOverlay(false);
    setEditTarget(null);
    const updated = await showEdit(data);
    if (!updated || updated.node_type === "llm" || updated.llm_model) return;
    try {
      const chain = [updated, ...(updated.ancestors || [])];
      const llmNodeId = await tryAutoGenerateFor(
        updated.id, chain, updated.privacy_level);
      // The edited node keeps its history entry; the response is watched
      // on its own node from the start (#367).
      if (llmNodeId) {
        navigate(`/node/${llmNodeId}?awaitLlm=${llmNodeId}`,
                 { state: FROM_PARENT });
      }
    } catch (err) {
      handleLlmRequestError(err);
    }
  };

  const handleSessionFromNode = (sessionType) => {
    setVoiceLoading(true);
    setError("");
    api
      // No model: Voice continues on the thread's model (#784); the LLM
      // Response picker's choice is for LLM Response.
      .post(`/${sessionType}/from-node/${id}`, {})
      .then((response) => {
        const { mode, llm_node_id, parent_id, fresh } = response.data;
        // A thread started from the Glean card keeps its Glean button
        // on the Voice screen too (#435).
        const glean = (sessionType === 'voice' && node?.glean_thread
          && currentUser?.glean_enabled) ? '&glean=1' : '';
        if (mode === "processing") {
          let url = `/voice?resume=${llm_node_id}`;
          if (parent_id) url += `&parent=${parent_id}`;
          if (fresh) url += `&fresh=1`;
          navigate(url + glean);
        } else {
          navigate(`/voice?parent=${parent_id}${glean}`);
        }
      })
      .catch((err) => {
        console.error(err);
        setVoiceLoading(false);
        // 402 = spend cap, surfaced globally by SpendCapBanner; don't echo
        // the raw error code into the view.
        if (err?.response?.status === 402) return;
        // AI usage keeps this thread away from AI, or it is too long for
        // another reply (#648): the Voice screen says so, and what to do,
        // in place of the record button.
        if (sessionType === 'voice'
            && (isAiUsageRefusedError(err) || isThreadTooLong(err))) {
          navigate(`/voice?parent=${id}`);
          return;
        }
        // 410: this node was deleted after the page opened (#480). A toast,
        // as for the LLM Response button: setError() would replace the
        // whole thread with the message and leave the user nowhere to go.
        if (err?.response?.status === 410) {
          addToast(err.response.data?.error || 'This node has been deleted.', 8000);
          return;
        }
        setError(err.response?.data?.error || `Error starting ${sessionType} session.`);
      });
  };

  // Glean (#435): the 'read_thread' prompt is attached under the node by
  // reference and the reply under it, a live call; we land on the pending
  // gleaning, which this page polls until the picks arrive. Inside a
  // thread that has gleaned already the same call gleans again (no
  // prompt, a read turn under the node). The click is the request, so
  // auto-generate does not apply. *targetId* is the node whose menu
  // asked ("Glean for this reflection"), else this page's node.
  // *source* (NEWS_GLEAN_V1) is what it gleans: People (the tweets, as
  // above), News or World risks, each by its own route.
  const handleReadFromNode = (targetId = id, source = PEOPLE) => {
    setReadLoading(true);
    setError("");
    api
      .post(gleanPath(source, targetId), gleanModel
        // The model the person picked beside the Glean button; without a
        // pick none, and the server takes the default.
        ? { model: gleanModel, model_picked: true }
        : {})
      .then((response) => {
        const { llm_node_id, prompt_node_id } = response.data;
        navigate(`/node/${llm_node_id || prompt_node_id}`);
      })
      .catch((err) => {
        setReadLoading(false);
        if (err?.response?.status === 402) return;
        // A glean reads the thread too: refused when it is too long for
        // another reply (#648). The reply form says so.
        if (isThreadTooLong(err) && String(targetId) === String(id)) {
          markThreadTooLong(err.response?.data?.error);
          return;
        }
        const msg = err.response?.data?.error || 'Could not start the glean.';
        addToast(msg, 6000);
      });
  };

  // Ancestors section rendered as a list of bubbles.
  const ancestorsSection = node.ancestors && node.ancestors.length > 0 && (
    <div style={{ display: "flex", flexDirection: "column", marginBottom: "10px" }}>
      {node.ancestors.map((ancestor, i) => (
        <Bubble
          key={ancestor.id}
          node={ancestor}
          onClick={handleBubbleClick}
          leftAlign={true}
          actions={buildActions(ancestor)}
          privateNote={privateNoteFor(ancestor, node.ancestors[i - 1]?.privacy_level)}
        />
      ))}
    </div>
  );

  // Highlighted node section
  const highlightedTextStyle = {
    boxSizing: "border-box",
    padding: "1.8rem 2rem",
    margin: "18px 0 10px 0",
    backgroundColor: "var(--bg-card)",
    border: "1px solid var(--border)",
    borderLeft: "3px solid var(--accent)",
    borderRadius: "10px",
    // Reserve right-side space for the always-outside kebab so the
    // visible gap to the right of the icon matches the gap between
    // bubble and icon (~14px). Drops the 95% scaling — maxWidth still
    // caps the bubble on wide viewports.
    width: "calc(100% - 50px)",
    maxWidth: "1500px",
    marginLeft: "20px",
    position: "relative",
  };

  const actionContainerStyle = {
    marginLeft: "20px",
    marginBottom: "10px"
  };

  // Compute children count for the highlighted node.
  const highlightedChildrenCount = typeof node.child_count !== "undefined"
    ? node.child_count
    : (node.children ? node.children.length : 0);

  // Determine humanOwnerUsername for LLM nodes in NodeDetail
  // node.parent_user_id is the human owner's user_id for LLM nodes
  const humanOwnerUsername = node.human_owner_username
    || (node.node_type === "llm" && node.parent_user_id
    ? (node.ancestors && node.ancestors.length > 0
      ? (() => {
          // Walk ancestors to find the human owner username
          for (let i = node.ancestors.length - 1; i >= 0; i--) {
            const a = node.ancestors[i];
            if (a.node_type !== "llm") return a.username;
          }
          return null;
        })()
      : null)
    : null);

  // The artifacts a node's placeholders are filled from, as the server
  // sends them. For the owner they are the versions pinned to the node.
  // For a reader of a prompt shared in a circle the server sends the
  // READER's own latest artifacts (no version numbers), never the
  // author's; an artifact the reader does not have is absent, and its
  // placeholder is then shown as written ({user_memory}).
  const shownContextArtifacts = node.context_artifacts || null;
  const isLlmNode = node.node_type === "llm" || !!node.llm_model;
  const isLlmPending = isLlmNode && (
    node.llm_task_status === 'pending'
    || node.llm_task_status === 'processing'
  );
  // A read reply: it carries (or carried) a batch, a glean's marker, or
  // hangs under one of the read prompts.
  const parentAncestor = node.ancestors?.[node.ancestors.length - 1];
  const isReadReply = isLlmNode && (
    !!node.read_reply
    || (Array.isArray(node.tool_calls_meta)
      && node.tool_calls_meta.some(tc => ['_batch', '_read', '_live'].includes(tc?.name)))
    || ['read', 'read_thread'].includes(parentAncestor?.prompt_key)
  );
  // A reply typed or recorded under a read reply is a Text-mode message
  // (#323, submitReadReplyMessage). Under someone else's Glean shared
  // with a circle the reader replies as under any node of that shared
  // thread: the plain reply path (POST /nodes/, save-as-node), which
  // holds the reply to the thread's rules.
  const readReplyMessage = isReadReply
    && (isOwner || node.privacy_level !== 'circles');
  // A read reply's picks are its {quote_ext:ID} markers. Their read state
  // and good / bad verdicts live in externalQuotes, kept in step by the
  // bubbles' own controls and the tail's "Mark all as read", so the
  // tail's "n unread" is always the list as shown.
  const pickIds = isReadReply
    ? Array.from(new Set(((node.content || '').match(/\{quote_ext:(\d+)\}/g) || [])
        .map(m => m.match(/\d+/)[0])))
    : [];
  const picksLoaded = pickIds.every(pid => pid in externalQuotes);
  const picksUnread = pickIds.filter(pid => externalQuotes[pid] && !externalQuotes[pid].read_at).length;
  const handleExternalReadChange = (itemId, readAt) => setExternalQuotes(prev => (
    prev[itemId] ? { ...prev, [itemId]: { ...prev[itemId], read_at: readAt } } : prev
  ));
  const handleExternalFeedbackChange = (itemId, feedback) => setExternalQuotes(prev => (
    prev[itemId]
      ? { ...prev, [itemId]: { ...prev[itemId], feedback, feedback_shared: false } }
      : prev
  ));
  // A gleaning pick's other verdict, on Loore's intro to it (#502).
  const handleExternalIntroVerdictChange = (itemId, verdict) => setExternalQuotes(prev => (
    prev[itemId] ? { ...prev, [itemId]: { ...prev[itemId], intro_verdict: verdict } } : prev
  ));
  const handlePicksMarkedAll = (readAt) => setExternalQuotes(prev => {
    const next = { ...prev };
    Object.entries(readAt).forEach(([itemId, ts]) => {
      if (next[itemId]) next[itemId] = { ...next[itemId], read_at: ts };
    });
    return next;
  });
  // Inside a read thread the Glean button gleans again: /read/from-node
  // makes a read turn under this node with the whole thread in view, no
  // second prompt. The backend says which it is (in_read_thread: a read
  // prompt above, by key or by the {ca_tweets} placeholder in a PoC-era
  // prompt's text), the same test the route applies; a read reply is one
  // by definition.
  const inReadThread = !!node.in_read_thread || isReadReply;
  // Has the thread gleaned already? The button's label stays "Glean"; its
  // tooltip says what the next press does.
  const readReplyAbove = !!node.read_reply_above || isReadReply;
  // The Glean group's source on this page: one chosen in its list here,
  // else this node's own when it is a glean's reply or entry ("Glean
  // again" repeats it), else the user's.
  const nodeSource = node.glean_source || (node.is_system_prompt
    ? SOURCE_OF_PROMPT_KEY[node.prompt_key] : null);
  const groupSource = (pickedSource && gleanKeys.includes(pickedSource) && pickedSource)
    || (gleanKeys.includes(nodeSource) ? nodeSource : null)
    || userSource;
  const chooseGleanSource = (key) => {
    setPickedSource(key);
    saveGleanSource(key, setUser);
  };
  const readTitle = groupSource === PEOPLE || !groupSource
    ? (readReplyAbove ? GLEAN_AGAIN_TITLE : GLEAN_TITLE)
    : GLEAN_TITLES[groupSource];
  // Who sees Glean at all (#435): the rollout gate and the user's own
  // switch, both in glean_enabled. A thread started from the Glean card
  // offers the Glean button; any other thread "Glean for this
  // reflection" in the entry's menu.
  const gleanEnabled = gleanSources.length > 0;
  const gleanThread = !!node.glean_thread;
  // The gleaning's own head (#435): "Today's gleanings", how many picks,
  // or the empty day. Old replies that kept their picks in rows only
  // (FeedPicks below) are not empty.
  const gleaningDone = isReadReply && node.llm_task_status === 'completed';
  const gleaningEmpty = gleaningDone && !!node.read_window
    && pickIds.length === 0 && !(node.feed_picks_count > 0);
  const tweetsRead = Number(node.read_window?.tweets || 0);
  const gleaningFailed = isReadReply && node.llm_task_status === 'failed';
  // An offer of an errand (A.240) stands under the reply, not in its text.
  const hasErrandOffer = isLlmNode && !isLlmPending && !!errandOffer(node.tool_calls_meta)
    && !!splitErrandOffer(node.content).line;
  const errandResult = isOwner ? errandOfResult(node.tool_calls_meta) : null;
  // Of what an errand brought back the answer stands here; Loore's words on
  // it and the rest follow in ErrandUnderResult.
  const errandParts = errandResult ? errandResultParts(node.tool_calls_meta, node.content) : null;
  const replyText = hasErrandOffer ? splitErrandOffer(node.content).rest
    : (errandParts ? errandParts.lead : node.content);
  const showProposal = !!node.content && !isLlmPending && (
    (isLlmNode && hasProposalSections(node.content))
    // User-authored nodes: the owner can write/paste fenced :::share
    // blocks directly (e.g. after splitting one proposed post into two
    // nodes) — same card + Save flow as LLM proposals. Fence syntax only
    // (legacy ### Share headings stay LLM-only), and gated on the user's
    // sharing opt-in so no Save button appears that would 404.
    || (!isLlmNode && isOwner && !!currentUser?.share_v1_enabled
        && hasShareBlocks(node.content))
  );
  // When a proposal is present, the lead-in renders above the card and any
  // trailing commentary below it (proposalAfter). Otherwise show full content.
  const proposalShareOnly = showProposal && !isLlmNode;
  const proposalSplit = showProposal
    ? splitProposalText(replyText, { shareOnly: proposalShareOnly })
    : null;
  const displayContent = showProposal ? proposalSplit.before : replyText;
  const proposalAfter = showProposal ? proposalSplit.after : '';
  // A tick above the card edits the whole entry, so it counts the lines
  // with its text over the whole entry (also those below the card and in
  // the card's blocks). The text above the card is the entry's first lines,
  // trimmed, so it is found in the entry where its first non-blank starts.
  const displayOffset = (showProposal || hasErrandOffer || errandParts) && displayContent
    ? node.content.indexOf(displayContent) : -1;
  const displayChecklist = displayOffset >= 0
    ? { checklistText: node.content, checklistOffset: displayOffset }
    : {};
  // The entry's finished text, or a part of it, with its quotes and picks.
  const answerText = (text, extra = {}) => (
    <QuotedContent
      content={text}
      quotes={quotes}
      externalQuotes={externalQuotes}
      nodeId={node.id}
      onExternalReadChange={handleExternalReadChange}
      onExternalFeedbackChange={handleExternalFeedbackChange}
      onExternalIntroVerdictChange={handleExternalIntroVerdictChange}
      showRecommendationFeedback={isLlmNode}
      referenceBackLabel={isReadReply ? GLEANINGS_TITLE : undefined}
      contextArtifacts={shownContextArtifacts}
      barePlaceholders={!isOwner && !!audience}
      onQuoteClick={handleBubbleClick}
      {...extra}
    />
  );
  // Inline input is always available to any viewer (reply + branch from
  // someone else's public node → new thread owned by the replier). The
  // only way to add a child text node since "Add Text" was removed. On
  // `ai_usage='none'` nodes the submit path skips the LLM request.
  // Ownership gates apply elsewhere: Voice Mode (backend 403s non-owners
  // via /voice/from-node), Craft-bar LLM Response + ModelSelector, and
  // the kebab Edit/Delete menu.
  const showInlineInput = !!currentUser;
  // A long entry is saved as a chain of parts, and its reply stands under
  // the last part: on an earlier part (split_tip_id) the check below looks
  // there.
  const entryEnd = findInSubtree(node, node.split_tip_id) || node;
  // Auto-generate hides LLM Response because it already asked for the
  // reply when the node was sent. It hides it only while a reply stands
  // under the node: when none was created (spend cap reached, the request
  // failed) or the reply failed or was cancelled, the user must be able to
  // ask again (#416), so the choices show. In a read thread an audio
  // upload under the picks is saved without a reply by design, because
  // auto-generate can't know whether the user wants to talk about it
  // (LLM Response) or get more picks (Read further) (#387).
  // A top-level audio upload is a placeholder until transcription
  // finishes: no reply is offered to it before then, nor after its
  // transcription failed (the placeholder would go to the model).
  const awaitsReply = !isLlmNode
    && !['pending', 'processing', 'failed'].includes(node.transcription_status)
    && !(entryEnd.children || []).some(c => !c.deleted
      && !['failed', 'cancelled'].includes(c.llm_task_status));
  // In a shared thread (Circles) LLM Response follows the public rule
  // (Peter, 2026-11-12): only under the member's own nodes; under someone
  // else's a member writes their own reply first and asks under it. It
  // shows without Craft mode, as in a public thread: auto-generate is off
  // there, so it is the only way to get an AI reply, for the author too.
  // Where no AI may read the entry, or the account's own AI usage is None,
  // the control stays there, disabled, with the reason next to it
  // (aiOffReason).
  const aiOffReason = aiReplyOffReason(audience, node, currentUser);
  const showCraftBar = isOwner
    && (craftMode || autoGenerateLocked)
    && (!autoGenerateActive || awaitsReply)
    && (isSharedThread || (node.ai_usage !== 'none' && !accountOff)) && !isLlmPending;
  // In a thread started from the Glean card (#435) the action row under
  // every node carries the Glean button, next to LLM Response — the
  // conversation can get long and nothing is pinned to the viewport
  // (small screens), so the action travels with the node the user is on.
  // It shows whenever the owner could act, not only in craft mode; LLM
  // Response keeps the craft-bar rule. Any other thread has no Glean
  // button: "Glean for this reflection" is in the entry's menu. Beside
  // the button sits the model picker, for everyone who gleans (Peter,
  // 2026-10-09: the same read models as admins, other providers'
  // included); its default is the glean model set for the user's provider
  // (/suggested-model?purpose=read). Directly under a finished gleaning LLM
  // Response is disabled: a reply asked for there is another glean (the
  // task's parent rule), and the way to talk about the picks is a
  // comment first, whose own row then offers LLM Response again.
  const underReadReply = isReadReply && node.llm_task_status === 'completed';
  // The Glean entry (the read prompt a glean attaches, shown as "Glean")
  // carries Glean and its picker too (Peter, 2026-10-09), in any thread:
  // it is Glean's own entry, and after a failed gleaning it is where the
  // page lands, so it is where the user tries again. Any other system
  // prompt has no reflection to glean from. A news or World risks entry
  // counts only while its source is one the user has (NEWS_GLEAN_V1): with
  // the experiment off it is an ordinary prompt, as on main.
  const isGleanEntry = !!node.is_system_prompt
    && gleanKeys.includes(SOURCE_OF_PROMPT_KEY[node.prompt_key]);
  // How long the next AI reply's prompt would be (#648): "notice" from 90 %
  // of the limit, "limit" at it, where no AI reply is offered (LLM
  // Response, Try again, Glean); writing an entry still works. The server
  // sends it to the node's owner only.
  const threadLength = isOwner ? node.thread_length : null;
  const atThreadLimit = threadLength === 'limit';
  const readActions = isOwner && gleanEnabled
    && (gleanThread || isGleanEntry)
    && node.ai_usage !== 'none' && !accountOff && !isLlmPending
    && (!node.is_system_prompt || isGleanEntry) && !atThreadLimit;
  // Before the first picks (the read prompt itself, or a note typed
  // under it) a reply asked for here would be that first read, so the
  // generic LLM Response is not offered at all: the row is "Read" and
  // its model picker.
  const showLlmResponse = showCraftBar && !(inReadThread && !readReplyAbove)
    && !atThreadLimit;
  // An AI reply in a shared thread is its requester's alone until they
  // share it (Peter, 2026-11-12): there is no choice of who reads it
  // before it is generated. What it reads of the requester's data is
  // named in the dialog before it (confirmAiReply).
  // Without craft mode there is no LLM Response, so an entry whose
  // automatic reply failed left the user no way to ask again. Everyone
  // gets a plain Try again there (Peter, 2026-11-10): the same request
  // LLM Response sends, without a model picker, so like the automatic
  // reply it names no model and runs on the thread's (#791). Only where
  // a reply was attempted and did not succeed: a failed or cancelled
  // reply stands under the entry (or its last part) and no other reply
  // does (awaitsReply, which also keeps it away from an upload whose
  // transcription is unfinished or failed). A reply whose job could not
  // be queued is saved as a failed reply too (#554). An entry with no
  // reply at all (an import, an old entry, one written with auto-generate
  // off, a recording in which no words were heard) had no attempt, so
  // "Try again" would not be true there. A public thread already shows
  // the owner LLM Response, and with auto-generate off no automatic reply
  // was asked for, so neither gets Try again.
  const replyAttemptFailed = (entryEnd.children || []).some(c => !c.deleted
    && (c.node_type === 'llm' || !!c.llm_model)
    && ['failed', 'cancelled'].includes(c.llm_task_status));
  const showTryAgain = isOwner && !craftMode && autoGenerateActive
    && awaitsReply && replyAttemptFailed
    && node.ai_usage !== 'none' && !accountOff && !aiOffReason && !isLlmPending
    && !(inReadThread && !readReplyAbove) && !atThreadLimit;
  // While the reply is being requested or written, both buttons say so.
  const llmBusyLabel = (llmRequesting || llmTaskNodeId) ? (
    <>
      <FaSpinner className="spin" aria-hidden="true" />
      {llmRequesting ? 'Requesting…'
        : llmStatus === 'pending' ? 'Waiting for AI…' : 'Generating…'}
    </>
  ) : null;
  // Each action carries its own model picker, joined to its right edge:
  // [LLM Response | Opus 4.6 v]  [Read further | GPT-6 Luna v] (#355).
  // Stacked (see actionsStacked), a group lends its button and picker to
  // the row's grid; each then fills its column, label centred, chevron at
  // the right edge.
  const actionGroupStyle = actionsStacked
    ? { display: 'contents' }
    : { display: 'inline-flex', alignItems: 'stretch' };
  const joinedButtonStyle = {
    borderTopRightRadius: 0, borderBottomRightRadius: 0, borderRight: 'none',
    justifyContent: 'center',
  };
  const joinedPickerStyle = {
    borderTopLeftRadius: 0, borderBottomLeftRadius: 0,
    flex: 1, justifyContent: 'space-between',
  };
  const readBusy = readLoading || llmRequesting || !!llmTaskNodeId || moving;
  // [Glean: News ▾ | model ▾] (NEWS_GLEAN_V1): with one source it is the
  // Glean button and its picker, as before. Under a failed reply the next
  // one starts where it did (its parent), so the failed reply is not part
  // of what is read.
  const readButton = (
    <GleanSourceGroup
      sources={gleanSources}
      source={groupSource}
      onSourceChange={chooseGleanSource}
      onGlean={() => handleReadFromNode(gleanTargetOf(node), groupSource)}
      busy={readBusy}
      starting={readLoading}
      title={readTitle}
      nodeId={node.id}
      readModel={readModel}
      onReadModelChange={handleReadModelChange}
      readDefaultKey={gleanDefaultKey}
      groupStyle={actionGroupStyle}
      buttonStyle={{ ...joinedButtonStyle, flex: 1 }}
      pickerStyle={joinedPickerStyle}
    />
  );
  const llmResponseTitle = underReadReply
    ? `To chat about the gleaning, send your reply first.${readActions ? ' To glean again, use Glean.' : ''}`
    : (inReadThread ? "Chat about the picks" : undefined);

  // Shared shell for the top-right controls. Voice Mode + Auto-generate
  // share padding/border/typography; Auto-generate uses `space-between`
  // (label left, pill right) to match the Craft-mode toggle in the
  // NavBar overflow menu. They sit side-by-side in a single row so the
  // fixed strip stays above the Thread / ancestor hr separator.
  const topRightButtonStyle = {
    background: 'none',
    border: '1px solid var(--border)',
    borderRadius: '6px',
    padding: '0 12px',
    color: 'var(--text-muted)',
    fontFamily: 'var(--sans)',
    fontSize: '0.78rem',
    fontWeight: 300,
    cursor: 'pointer',
    display: 'inline-flex',
    alignItems: 'center',
    width: '172px',
    height: '32px',
    boxSizing: 'border-box',
  };


  // Top-right controls (Voice Mode + Auto-generate). Rendered in the
  // same flex row as the Thread heading so they align vertically and
  // scroll away with content (no absolute positioning / viewport
  // anchoring). Voice Mode shows on a node AI may not read too: the
  // Voice screen explains there instead of recording. Auto-generate
  // needs AI and stays hidden on it. In a Glean-card thread Glean is in the
  // action row; in any other thread it is here and in the entry's menu.
  // Glean in a Reflect thread (voice review, Peter, 2026-10-13): a Glean
  // button next to Voice Mode that does what "Glean for this reflection"
  // does on the user's own newest entry of the thread (same route, same
  // refusals, same failed-gleaning display). Hidden when the thread has
  // no entry of theirs yet. The newest is by created_at; entries without
  // one keep thread order (ancestors, this node, then its descendants).
  const newestOwnEntry = (() => {
    if (!gleanEnabled || node.glean_thread) return null;
    const flat = [];
    const walk = (kids) => (kids || []).forEach((c) => { flat.push(c); walk(c.children); });
    walk(node.ancestors);
    flat.push(node);
    walk(node.children);
    let best = null;
    flat.forEach((n) => {
      // The focal node has `user: {id}` and no user_id; the rest have user_id.
      if (n.node_type === 'llm' || (n.user_id ?? n.user?.id) !== currentUser.id) return;
      if (!gleanFromMenu(n, true)) return;
      if (!best || !n.created_at || !best.created_at || n.created_at >= best.created_at) best = n;
    });
    return best;
  })();
  // Beside the Glean button sits the model picker (Peter, 2026-10-09), the
  // same control and state as in a Glean-card thread; the group is the
  // other top-right buttons' 172px wide, so it lines up with them, and
  // in their font size. 66px holds "Starting…"; the picker's 106px holds
  // "GPT-5.6 Luna", the default glean model, and its arrow (a longer
  // name ends in "…").
  const topGleanBusy = readLoading || llmRequesting || !!llmTaskNodeId || moving;
  // Not on the Glean entry itself: its action row already has Glean and its picker.
  // With more than one source (NEWS_GLEAN_V1) the name carries the
  // source and a caret, so the group grows past 172px; with one it is
  // exactly the old Glean button and picker.
  const topSeveral = gleanSources.length > 1;
  const topGleanButton = newestOwnEntry && !readActions && (
    <GleanSourceGroup
      sources={gleanSources}
      source={groupSource}
      onSourceChange={chooseGleanSource}
      onGlean={() => handleReadFromNode(gleanTargetOf(newestOwnEntry), groupSource)}
      busy={topGleanBusy}
      starting={readLoading}
      title={groupSource === PEOPLE || !groupSource ? GLEAN_TITLE : GLEAN_TITLES[groupSource]}
      nodeId={newestOwnEntry.id}
      readModel={readModel}
      onReadModelChange={handleReadModelChange}
      readDefaultKey={gleanDefaultKey}
      inActionRow={false}
      groupStyle={{
        display: 'inline-flex', alignItems: 'stretch', height: '32px',
        ...(topSeveral ? { maxWidth: '100%' } : { width: '172px' }),
      }}
      buttonStyle={{
        ...topRightButtonStyle, ...joinedButtonStyle,
        ...(topSeveral ? { width: 'auto', padding: '0 10px' } : { width: '66px', padding: '0 6px' }),
      }}
      caretStyle={{
        background: 'none', border: '1px solid var(--border)', borderLeft: 'none',
        borderRight: 'none', color: 'var(--text-muted)', height: '32px', boxSizing: 'border-box',
      }}
      pickerStyle={{
        ...joinedPickerStyle, width: '106px', height: '32px', boxSizing: 'border-box',
        padding: '0 8px', gap: '4px', fontSize: topRightButtonStyle.fontSize,
      }}
    />
  );
  const nodeAllowsAi = node.ai_usage !== 'none' && !accountOff;
  // Payments on (#438): an account without Voice mode (free, or its
  // subscription ended) still plays its own recordings; no new speech.
  const ownRecording = !!(currentUser?.payments_enabled && node.has_original_audio
    && node.user && node.user.id === currentUser.id);
  // With several sources the Glean group is wider than 172px, so the
  // other two controls take its width: all three share both edges.
  const topWide = !!topGleanButton && topSeveral;
  const topWideStyle = topWide ? { width: '100%', minWidth: '172px' } : null;
  const topRightControls = isOwner && !isPublicThread && !isForeignShared && (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: topWide ? 'stretch' : 'flex-end',
      gap: '6px',
    }}>
      <button
        onClick={() => handleSessionFromNode('voice')}
        disabled={voiceLoading}
        style={{ ...topRightButtonStyle, justifyContent: 'space-between', ...topWideStyle }}
        title="Continue this conversation by voice"
      >
        <span>{voiceLoading ? 'Starting…' : 'Voice Mode'}</span>
        <span style={{
          width: '32px',
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          lineHeight: 0,
        }}>
          <FaMicrophone size={12} />
        </span>
      </button>
      {topGleanButton}
      {craftMode && nodeAllowsAi && (
        <button
          type="button"
          onClick={() => setAutoGenerate(v => !v)}
          disabled={autoGenerateLocked}
          aria-pressed={autoGenerateActive}
          title={autoGenerateLocked ? AUTO_GENERATE_OFF_HINT
            : autoGenerate ? 'Auto-generate is on — click to turn off' : 'Auto-generate is off — click to turn on'}
          style={{
            ...topRightButtonStyle, justifyContent: 'space-between', ...topWideStyle,
            ...(autoGenerateLocked && { opacity: 0.5, cursor: 'not-allowed' }),
          }}
        >
          <span>Auto-generate</span>
          <span style={{
            width: '32px',
            height: '18px',
            borderRadius: '9px',
            background: autoGenerateActive ? 'var(--accent)' : 'var(--border)',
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
              left: autoGenerateActive ? '16px' : '2px',
              transition: 'left 0.2s ease',
            }} />
          </span>
        </button>
      )}
    </div>
  );

  const highlightedNodeSection = (
    <div ref={highlightedNodeRef} style={{ position: 'relative' }}>
      <hr style={{ borderColor: "var(--border)", margin: 0 }} />
      <div style={highlightedTextStyle}>
        {isOwner && (
          <BubbleKebabMenu
            visible={true}
            items={[
              {
                label: 'Edit',
                action: () => openEdit(node),
                color: 'var(--text-primary)',
              },
              {
                label: 'Delete',
                action: () => setExclusiveTarget('delete', node),
                color: 'var(--accent)',
              },
              ...(gleanFromMenu(node, isOwner) && !readLoading && !moving
                ? [gleanMenuItem(node)] : []),
              ...(givableFromMenu(node) ? [giftMenuItem(node)] : []),
            ]}
          />
        )}
        {node.is_system_prompt && node.prompt_title && (
          <div style={{
            fontFamily: "var(--sans)",
            fontSize: "0.8rem",
            fontWeight: 300,
            color: "var(--text-muted)",
            marginBottom: "0.6rem",
            display: "flex",
            alignItems: "center",
            gap: "0.5em",
          }}>
            <span>{node.prompt_title}{node.prompt_version_number ? ` v${node.prompt_version_number}` : ''}</span>
            {shownContextArtifacts?.profile?.version_number && (
              <span style={{ opacity: 0.7 }}>
                {'\u00B7'} Profile v{shownContextArtifacts.profile.version_number}
              </span>
            )}
            {shownContextArtifacts?.todo?.version_number && (
              <span style={{ opacity: 0.7 }}>
                {'\u00B7'} TODO v{shownContextArtifacts.todo.version_number}
              </span>
            )}
          </div>
        )}
        {isReadReply && (
          <div className="gleanings-head">
            <h3 className="gleanings-title">{GLEANINGS_TITLE}</h3>
            {gleaningDone && pickIds.length > 0 && (
              <p className="gleanings-sub">
                {gleaningsSubline(pickIds.length, node.glean_source)}
              </p>
            )}
          </div>
        )}
        {gleaningEmpty && (
          <div className="gleanings-empty">
            <p className="gleanings-empty-big">Nothing worth your time today.</p>
            <p className="gleanings-empty-small">
              {tweetsRead > 0
                ? `Loore read all ${tweetsRead.toLocaleString('en-US')} of today's tweets in the archive.`
                : 'The archive had no new tweets today.'}
            </p>
          </div>
        )}
        {isReadReply && node.read_window && (
          <ReadWindowLine window={node.read_window} />
        )}
        {node.news_window && <NewsWindowLine window={node.news_window} />}
        {node.world_risks_window && <WorldRisksWindowLine window={node.world_risks_window} />}
        {isLlmPending && partialReplyText(streamText).trim() ? (
          // #367: the reply as far as it's written, then the same pulsing
          // dots — the text is still coming.
          <div>
            <QuotedContent
              content={partialReplyText(streamText)}
              quotes={{}}
              externalQuotes={{}}
              nodeId={node.id}
              contextArtifacts={shownContextArtifacts}
              barePlaceholders={!isOwner && !!audience}
              onQuoteClick={handleBubbleClick}
            />
            <span aria-label="Still writing" style={{
              display: 'inline-flex', gap: '3px', padding: '6px 0',
            }}>
              {[0, 1, 2].map(i => (
                <span key={i} style={{
                  width: '5px', height: '5px', borderRadius: '50%',
                  background: 'var(--text-muted)',
                  animation: `wopPulseDot 1.2s ease-in-out ${i * 0.15}s infinite`,
                }} />
              ))}
            </span>
            <style>{`
              @keyframes wopPulseDot {
                0%, 60%, 100% { opacity: 0.3; transform: translateY(0); }
                30% { opacity: 1; transform: translateY(-2px); }
              }
            `}</style>
          </div>
        ) : isLlmPending ? (
          <div style={{
            display: 'flex', alignItems: 'center', gap: '10px',
            color: 'var(--text-muted)',
            fontFamily: 'var(--sans)', fontSize: '0.95rem', fontWeight: 300,
            fontStyle: 'italic',
            padding: '8px 0',
          }}>
            <span>{batchMeta ? 'Processing' : (isReadReply ? 'Gleaning' : 'Thinking')}</span>
            <span style={{ display: 'inline-flex', gap: '3px' }}>
              {[0, 1, 2].map(i => (
                <span key={i} style={{
                  width: '5px', height: '5px', borderRadius: '50%',
                  background: 'var(--text-muted)',
                  animation: `wopPulseDot 1.2s ease-in-out ${i * 0.15}s infinite`,
                }} />
              ))}
            </span>
            <style>{`
              @keyframes wopPulseDot {
                0%, 60%, 100% { opacity: 0.3; transform: translateY(0); }
                30% { opacity: 1; transform: translateY(-2px); }
              }
            `}</style>
          </div>
        ) : gleaningFailed ? (
          // A failed gleaning keeps the placeholder text as its content;
          // say what happened instead, and where to try again (#435).
          <div className="gleaning-failed" role="status">
            <p className="gleaning-failed-big">This gleaning didn't come through.</p>
            {node.llm_task_error && (
              <p className="gleaning-failed-small">{node.llm_task_error}</p>
            )}
            {isOwner && gleanEnabled && (
              <p className="gleaning-failed-small">
                {readActions
                  ? 'Press Glean below to try again.'
                  : `To try again, choose “${GLEAN_MENU_LABEL}” in your entry's ⋯ menu.`}
              </p>
            )}
          </div>
        ) : (
          (!showProposal || displayContent) && (
            <div className={isReadReply ? 'read-reply-body' : undefined}>
              {node.interrupted && !showProposal ? (
                // The person spoke over this answer. Its two parts are
                // texts of their own, so nothing in them is ticked.
                <InterruptedAnswer
                  parts={node.interrupted}
                  render={(text) => answerText(text)}
                />
              ) : answerText(displayContent, {
                onCheckboxToggle: isOwner ? handleCheckboxToggle : undefined,
                onAddTask: isOwner ? handleTaskInsert : undefined,
                ...displayChecklist,
              })}
            </div>
          )
        )}
        {showProposal && (
          <ProposalInline
            content={node.content}
            nodeId={node.id}
            toolCallsMeta={node.tool_calls_meta}
            shareOnly={proposalShareOnly}
            canAct={!!isOwner}
            onContentChange={isOwner
              ? (newContent) => setNode(prev => prev ? { ...prev, content: newContent } : prev)
              : undefined}
            onApplied={(toolName, updates) => setNode(prev => {
              if (!prev || !Array.isArray(prev.tool_calls_meta)) return prev;
              return {
                ...prev,
                tool_calls_meta: prev.tool_calls_meta.map(tc =>
                  tc.name === toolName ? { ...tc, ...updates } : tc),
              };
            })}
            onError={(msg, ms) => addToast(msg, ms)}
          />
        )}
        {showProposal && proposalAfter && (
          <div style={{ marginTop: '20px' }}>
            {answerText(proposalAfter)}
          </div>
        )}
        {hasErrandOffer && (
          <ErrandOffer nodeId={node.id} content={node.content} toolCallsMeta={node.tool_calls_meta} />
        )}
        {errandResult && <ErrandUnderResult errandId={errandResult} sections={errandParts?.sections} />}
        {isReadReply && node.llm_task_status === 'cancelled' && (
          // The server sends the reason to the reply's owner only. A
          // failed gleaning says its reason in its own block above
          // (gleaningFailed); a cancelled read keeps its text.
          <ReadCancelledLine reason={node.llm_task_error} />
        )}
        {/* Replies from before 2026-09-16 kept their picks in rows only;
            since then the reply text quotes each pick ({quote_ext:ID}),
            so the list is rendered by QuotedContent above. */}
        {!isLlmPending && isOwner && node.feed_picks_count > 0
          && !/\{quote_ext:\d+\}/.test(node.content || '') && (
          <FeedPicks nodeId={node.id} />
        )}
        {!isLlmPending && isOwner && isReadReply
          && node.llm_task_status === 'completed' && (
          <ReadReplyTail
            nodeId={node.id}
            unread={picksUnread}
            total={pickIds.length}
            loaded={picksLoaded}
            onMarkedAll={handlePicksMarkedAll}
          />
        )}
        <ToolActionsTaken
          toolCallsMeta={node.tool_calls_meta}
          detailed={!!isOwner}
          expanded={toolActionsExpanded}
          onToggle={() => setToolActionsExpanded(!toolActionsExpanded)}
        />
        {onlyYouSeeReply(
          node, node.ancestors?.[node.ancestors.length - 1]?.privacy_level,
          isOwner) && (
          <div style={{
            marginTop: '10px', fontFamily: 'var(--sans)', fontSize: '0.75rem',
            fontWeight: 300, color: 'var(--text-muted)',
          }}>
            🔒 {ONLY_YOU_SEE_REPLY}
          </div>
        )}
        {pendingApprovals.length > 0 && !approvalsOpen && (
          <button
            type="button"
            onClick={() => setApprovalsOpen(true)}
            style={{
              marginTop: '10px', background: 'none', border: 'none', padding: 0,
              cursor: 'pointer', fontFamily: 'var(--sans)', fontSize: '0.8rem',
              fontWeight: 300, color: 'var(--accent)', textAlign: 'left',
            }}
          >
            {pendingApprovals.length === 1
              ? '1 change waits for your approval'
              : `${pendingApprovals.length} changes wait for your approval`}
            {' · Review'}
          </button>
        )}
      </div>
      <div style={actionContainerStyle}>
        <NodeFooter
          username={node.user.username}
          createdAt={node.created_at}
          childrenCount={highlightedChildrenCount}
          humanOwnerUsername={humanOwnerUsername}
          llmModel={node.llm_model}
          llmLabel={node.llm_label}
          byLoore={!!node.by_loore}
          origin={node.origin}
          publicPage={node.privacy_level === 'public'}
          audience={audience}
        >
          <button
            onClick={canPin ? handlePin : undefined}
            disabled={!canPin || pinLoading}
            title={
              !isOwner ? "Only the owner can pin"
              : node.privacy_level === "private" ? "Cannot pin a private node"
              : isPinned ? "Unpin from your public page"
              : "Pin to the top of your public page"
            }
            style={{
              background: "none",
              border: "none",
              cursor: canPin ? "pointer" : "not-allowed",
              padding: 0,
              opacity: canPin ? 1 : 0.35,
              color: isPinned ? "var(--accent)" : "inherit",
              display: "flex",
              alignItems: "center",
            }}
          >
            <FaThumbtack />
          </button>
          {/* Payments on (#438): the owner always plays their own recording.
              A reply in a thread where a change waits: its audio may be
              followed by the spoken announcement (asked when it plays). */}
          <SpeakerIcon
            nodeId={node.id} content={node.content} isPublic={node.privacy_level === 'public'} aiUsage={node.ai_usage}
            hasTts={!!node.has_tts} hasRecording={!!node.has_original_audio}
            onTtsGenerated={() => setNode(prev => prev ? { ...prev, has_tts: true } : prev)}
            ownRecording={ownRecording}
            announce={pendingApprovals.length > 0 && (node.node_type === 'llm' || !!node.llm_model)}
          />
          <DownloadAudioIcon
            nodeId={node.id} isPublic={node.privacy_level === 'public'} aiUsage={node.ai_usage}
            hasTts={!!node.has_tts} hasRecording={!!node.has_original_audio} ownRecording={ownRecording}
          />
        </NodeFooter>
        {(showLlmResponse || showTryAgain || readActions) && (
          <div
            ref={actionRowRef}
            style={actionsStacked
              ? {
                marginTop: "8px", display: 'grid', rowGap: '8px',
                gridTemplateColumns: 'max-content max-content', justifyContent: 'start',
              }
              : { marginTop: "8px", display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}
          >
            {showLlmResponse && (
              /* The group span carries the tooltip, for the button and its
                 model picker alike (they are one control, disabled
                 together): a disabled button or select gets no hover
                 events in some browsers. */
              <span data-action-group title={llmResponseTitle} style={actionGroupStyle}>
                <button
                  onClick={handleLLMResponse}
                  disabled={llmRequesting || !!llmTaskNodeId || underReadReply || moving || !!aiOffReason}
                  aria-disabled={underReadReply || !!aiOffReason || undefined}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', ...joinedButtonStyle }}
                >
                  {llmBusyLabel || 'LLM Response'}
                </button>
                <ModelSelector
                  nodeId={node.id}
                  selectedModel={selectedModel}
                  onModelChange={handleModelChange}
                  disabled={llmRequesting || !!llmTaskNodeId || underReadReply || moving || !!aiOffReason}
                  style={joinedPickerStyle}
                />
              </span>
            )}
            {/* Shared thread: why no AI reply can be generated here. */}
            {showLlmResponse && aiOffReason && (
              <span style={{
                gridColumn: '1 / -1',
                fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
                lineHeight: 1.5, color: 'var(--text-secondary)',
              }}>
                {aiOffReason}
              </span>
            )}
            {/* A lone button, not an action group: it has no picker, so
                it takes no part in the stacked two-column grid. */}
            {showTryAgain && (
              <button
                onClick={handleLLMResponse}
                disabled={llmRequesting || !!llmTaskNodeId || moving}
                style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}
              >
                {llmBusyLabel || 'Try again'}
              </button>
            )}
            {/* Before the first picks "Read" stands alone, where LLM
                Response usually is: the response action users know, under
                its own name. After them "Read further" sits to the right
                of the (disabled or live) LLM Response. */}
            {readActions && readButton}
          </div>
        )}
        {llmTaskNodeId && !showLlmResponse && !showTryAgain && !isLlmPending && (
          <div style={{
            marginTop: '8px',
            display: 'flex', alignItems: 'center', gap: '8px',
            fontFamily: 'var(--sans)', fontSize: '0.78rem', fontWeight: 300,
            color: 'var(--text-muted)',
          }}>
            <FaSpinner className="spin" aria-hidden="true" />
            {llmStatus === 'pending' ? 'Waiting for AI…' : 'Generating…'}
          </div>
        )}
      </div>
      {isForeignShared && !isLlmPending && (
        <div style={{
          width: '95%', maxWidth: '1500px', marginLeft: '20px',
          marginTop: '10px',
          fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
          lineHeight: 1.5, color: 'var(--text-secondary)',
        }}>
          {isOwner
            ? 'Before your reply is sent, Loore names the people who will '
              + 'see it. An AI reply is generated here only when you press '
              + 'LLM Response, and no other user sees it until you share it.'
            : 'Before your reply is sent, Loore names the people who will '
              + 'see it. To ask your AI, write your reply first and press '
              + 'LLM Response under it. No other user sees the AI reply '
              + 'until you share it.'}
        </div>
      )}
      {showInlineInput && (
        <div onInputCapture={onReflectionDraft} style={{
          width: '95%',
          maxWidth: '1500px',
          marginLeft: '20px',
          marginRight: 'auto',
          marginTop: '4px',
          marginBottom: '12px',
        }}>
          {threadLength && (
            <ThreadLengthNotice
              state={threadLength}
              message={node.thread_length_message}
            />
          )}
          {reflectionEnded ? (
            <FirstReflectionEnded />
          ) : reflectionClosed ? (
            <FirstReflectionClosed />
          ) : (
          <NodeForm
            key={`inline-${id}`}
            parentId={parseInt(id, 10)}
            parentPrivacyLevel={node.privacy_level}
            parentReplyAiUsage={node.reply_ai_usage}
            parentEdits={editsSaved}
            parentOwnedByViewer={!!isOwner}
            hidePowerFeatures={!craftMode}
            hideAudioUpload={!craftMode}
            compact
            placeholder={readReplyMessage
              ? "Ask about these picks, or say what you make of them…"
              : "Type what's on your mind…"}
            onSubmitOverride={readReplyMessage ? submitReadReplyMessage : undefined}
            onSuccess={readReplyMessage ? handleReadReplySuccess : handleInlineSuccess}
            onSavedMeanwhile={readReplyMessage ? undefined : handleInlineSavedMeanwhile}
          />
          )}
        </div>
      )}
      <hr style={{ borderColor: "var(--border)" }} />
    </div>
  );

  // Render the child nodes recursively.
  const childrenSection = (
    <div>
      {node.children && node.children.length > 0 && (
        <RenderChildTree
          nodes={node.children}
          parentPrivacy={node.privacy_level}
          privateNoteFor={privateNoteFor}
          onBubbleClick={handleBubbleClick}
          buildActions={buildActions}
        />
      )}
    </div>
  );

  return (
    <div style={{ padding: "8px 12px 12px" }}>
      <div style={{
        display: "flex",
        justifyContent: "space-between",
        // The controls column is three rows tall; the heading sits at
        // the row's foot, on the rule below, rather than floating at
        // the column's middle.
        alignItems: "flex-end",
        gap: "16px",
        marginBottom: "12px",
      }}>
        <h2 style={{
          fontFamily: "var(--serif)",
          fontWeight: 300,
          fontSize: "1.8rem",
          color: "var(--text-primary)",
          margin: 0,
        }}>Thread</h2>
        {topRightControls}
      </div>
      {isForeignShared && (
        <div role="note" style={{
          display: 'flex', gap: '12px', alignItems: 'flex-start',
          border: '1px solid var(--border-hover)', borderRadius: '8px',
          padding: '14px 16px', background: 'var(--bg-surface)',
          marginBottom: '14px',
        }}>
          <SharedMark />
          <div style={{
            flex: 1,
            fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.875rem',
            lineHeight: 1.55, color: 'var(--text-primary)',
          }}>
            {sharedBannerText(audience)}
            {hasTellsSwitch(audience) && (
              <ThreadTellsSwitch key={audience.entry_id} audience={audience} />
            )}
          </div>
          {/* The thread closes to the reader once they leave. */}
          <LeaveThreadButton
            entryId={audience.entry_id}
            onLeft={() => navigate('/shared', { replace: true })}
          />
        </div>
      )}
      {ancestorsSection}
      {highlightedNodeSection}
      {childrenSection}

      <CircleReplyDialog
        open={!!aiReplyDialog}
        ai
        aiReads={aiReplyDialog?.reads}
        olderDefault={!!aiReplyDialog?.older}
        onClose={() => {
          aiReplyDialog?.resolve(false);
          setAiReplyDialog(null);
        }}
        onConfirm={(dontAskAgain) => {
          // "Don't ask again" holds for the list that was shown, and for
          // the kind of reply the dialog was about (see confirmAiReply).
          if (dontAskAgain && aiReplyEntryId != null && aiReplyDialog) {
            localStorage.setItem(
              aiReplyAckKey(aiReplyEntryId, currentUser?.id),
              aiReplyDialog.store);
          }
          aiReplyDialog?.resolve({ ack: aiReplyDialog?.ack || null });
          setAiReplyDialog(null);
        }}
      />
      {showPromptEditConfirm && (
        <div
          onClick={() => { setShowPromptEditConfirm(false); setEditTarget(null); }}
          style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            backgroundColor: 'rgba(0,0,0,0.7)',
            backdropFilter: 'blur(8px)',
            WebkitBackdropFilter: 'blur(8px)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            zIndex: 1000,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              background: 'var(--bg-card)', border: '1px solid var(--border)',
              borderRadius: '12px', padding: '2rem', maxWidth: '440px', width: '90vw',
            }}
          >
            <h3 style={{
              fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.15rem',
              color: 'var(--text-primary)', margin: '0 0 12px 0',
            }}>Edit prompt for this thread only?</h3>
            <p style={{
              fontFamily: 'var(--sans)', fontSize: '0.88rem', fontWeight: 300,
              color: 'var(--text-secondary)', lineHeight: 1.6, margin: '0 0 16px 0',
            }}>
              This changes the system prompt in this conversation only. Future threads
              won't be affected, and updates to your prompt template won't reach this
              thread anymore.
            </p>
            <p style={{
              fontFamily: 'var(--sans)', fontSize: '0.82rem', fontWeight: 300,
              color: 'var(--text-muted)', lineHeight: 1.5, margin: '0 0 20px 0',
            }}>
              To edit the template for all future threads, go to{' '}
              <a href="/prompts" style={{ color: 'var(--accent)', textDecoration: 'underline' }}>Prompts</a>.
            </p>
            <div style={{ display: 'flex', gap: '12px', justifyContent: 'center' }}>
              <button
                onClick={() => { setShowPromptEditConfirm(false); setEditTarget(null); }}
                style={{
                  padding: '8px 20px', background: 'none',
                  border: '1px solid var(--border)', borderRadius: '6px',
                  color: 'var(--text-secondary)', fontFamily: 'var(--sans)',
                  fontSize: '0.85rem', cursor: 'pointer',
                }}
              >Cancel</button>
              <button
                onClick={() => {
                  setShowPromptEditConfirm(false);
                  setShowEditOverlay(true);
                }}
                style={{
                  padding: '8px 20px', background: 'none',
                  border: '1px solid var(--accent)', borderRadius: '6px',
                  color: 'var(--accent)', fontFamily: 'var(--sans)',
                  fontSize: '0.85rem', cursor: 'pointer',
                }}
              >Edit for this thread</button>
            </div>
          </div>
        </div>
      )}

      {showEditOverlay && editTarget && (
        <NodeFormModal
          title="Edit Text"
          onClose={() => { setShowEditOverlay(false); setEditTarget(null); }}
          nodeFormProps={{
            editMode: true,
            nodeId: editTarget.id,
            // With the marks of other languages (<lang cs>…</lang>), which
            // the page doesn't show; null when the entry has none.
            initialContent: editTarget.raw_content ?? editTarget.content,
            initialPrivacyLevel: editTarget.privacy_level,
            initialAiUsage: editTarget.ai_usage,
            // Fetched through the X API: no Train (#689).
            trainRefused: !!editTarget.train_refused,
            detachPrompt: !!editTarget.context_artifacts?.prompt,
            hasGeneratedTts: !!editTarget.has_tts,
            // An AI reply in a shared thread: Only me or the thread's
            // people, never Everyone.
            aiReply: editTarget.node_type === "llm" || !!editTarget.llm_model,
            // Drives the "apply to replies too?" choice on a privacy /
            // AI-usage change (same test as the delete dialog).
            hasChildren: !!(
              editTarget.child_count > 0
              || (editTarget.children && editTarget.children.length > 0)
            ),
            onSuccess: handleEditSuccess,
            onSavedMeanwhile: showEdit,
          }}
        />
      )}
      <ToolApprovalDialog
        open={approvalsOpen && approvals.groups.length > 0}
        items={approvals.groups[0]}
        busy={approvals.busy}
        errors={approvals.errors}
        onDecide={decideApproval}
        onClose={() => setApprovalsOpen(false)}
      />
      <DeleteConfirmDialog
        open={!!deleteTarget}
        mode="single"
        hasChildren={!!(deleteTarget && (
          deleteTarget.child_count > 0
          || (deleteTarget.children && deleteTarget.children.length > 0)
        ))}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleConfirmDelete}
      />
      <DeleteConfirmDialog
        open={!!pendingPromptDelete}
        mode="prompt"
        listedIn={
          threadRoot.privacy_level === "public" ? "your public page" : "your Log"
        }
        onClose={() => setPendingPromptDelete(null)}
        onConfirm={handleConfirmPromptDelete}
      />
      {replyTarget && (
        <NodeFormModal
          title="Reply"
          onClose={() => setReplyTarget(null)}
          nodeFormProps={{
            parentId: replyTarget.id,
            // Until the form's own request for the entry answers. The
            // entry's own AI usage stands in for reply_ai_usage, which only
            // the page's entry has.
            parentPrivacyLevel: replyTarget.privacy_level,
            parentReplyAiUsage: replyTarget.reply_ai_usage || replyTarget.ai_usage,
            parentOwnedByViewer: ownedByMe(replyTarget),
            hidePowerFeatures: !craftMode,
            onSuccess: (data) => {
              setReplyTarget(null);
              navigate(`/node/${data.id}`);
            },
          }}
        />
      )}
    </div>
  );
}

export default NodeDetail;
