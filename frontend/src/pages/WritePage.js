import React, { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import NodeForm from '../components/NodeForm';
import NodeOpeningSpinner from '../components/NodeOpeningSpinner';
import useNodePrefetch from '../hooks/useNodePrefetch';
import { useUser } from '../contexts/UserContext';
import { useToast } from '../contexts/ToastContext';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff, isAiAllowed } from '../utils/aiUsage';
import api from '../api';
import { isSharedPrivacy } from "../utils/sharedThread";
import { entryQuestion } from '../utils/entryPrompt';
import { ELSEWHERE as INTRODUCTIONS } from '../utils/introductionsPlace';
import { whenShown } from '../utils/whenOpened';
import { GLEAN_QUESTION, chosenSource, gleanLine } from '../utils/gleanSources';

const AttachedIntroduction = whenShown(() => import('../components/introductions/AttachedIntroduction'));

export default function WritePage() {
  const navigate = useNavigate();
  const { user, markHasOwnEntries } = useUser();
  const { addToast } = useToast();
  const craftMode = !!user?.craft_mode;
  // Opened from the Glean card (#435): the new thread is marked as a
  // Glean thread, so every turn of it offers the Glean button.
  const [searchParams] = useSearchParams();
  const glean = searchParams.get('glean') === '1' && !!user?.glean_enabled;
  const entry = glean ? { entry: 'glean' } : {};
  // Opened from an introduction ("Think about it in Loore", docs/
  // INTRODUCTIONS.md): the entry is private and the introduction goes with
  // it as a reference, which is made when the entry is sent.
  const about = user?.introductions_available ? searchParams.get('introduction') : null;
  const introduction = /^\d+$/.test(about || '') ? Number(about) : null;
  const [introductionGone, setIntroductionGone] = useState(false);
  const withIntroduction = async (content) => {
    if (introduction === null || introductionGone) return content;
    try {
      const res = await api.post(`/introductions/${introduction}/think`);
      return `${content}\n\n{quote_ext:${res.data.id}}`;
    } catch (err) {
      if (![404, 409].includes(err.response?.status)) throw err;
      // Taken back, or over: what was written can still be sent.
      setIntroductionGone(true);
      throw new Error(INTRODUCTIONS.thinkGone);
    }
  };
  // The entry's page opens once its node is in, with a spinner here
  // meanwhile, instead of a "Loading node..." page.
  const { pending: openingNode, openNode } = useNodePrefetch();
  const openAt = (id, url) => openNode(id, () => navigate(url));

  // Text mode is agentic: every entry that starts here gets the textmode
  // system prompt and honours the auto-generate preference — typed
  // (`/textmode/start`) and recorded alike. A recorded entry arrives with
  // `streaming_session_id`: its transcript and audio live in a streaming
  // draft, so it is saved through save-as-node with the same two
  // decisions (`agentic`, `auto_generate`) instead of the bare node it
  // used to become.
  const handleSubmit = async ({
    content: written, privacy_level, ai_usage, streaming_session_id, send_key,
    form_key, revision,
  }) => {
    const content = await withIntroduction(written);
    // Auto-generate requires AI-allowed ai_usage. Craft-mode users who
    // switch ai_usage to 'none' (or anything outside AI_ALLOWED) get a
    // graceful fallback to a plain entry instead of the agentic flow —
    // no LLM fires, the note is saved, user lands on the new node.
    if (!isAiAllowed(ai_usage) || accountAiOff(user)) {
      addToast(
        accountAiOff(user) ? ACCOUNT_AI_OFF_TEXT
          : 'Turning off auto-generate. AI usage on some nodes is turned off.',
        8000,
      );
      const res = streaming_session_id
        ? await api.post(`/drafts/streaming/${streaming_session_id}/save-as-node`, {
          content, privacy_level, ai_usage, send_key, form_key, revision,
        })
        : await api.post('/nodes/', { content, privacy_level, ai_usage, send_key });
      return { id: res.data.id, audience_set: res.data.audience_set };
    }
    // Respect the user's auto-generate preference from the very first
    // turn (#134). Shares the `loore_auto_generate` key with NodeDetail's
    // inline toggle and NodeForm's craft-mode toggle, so there's one
    // "auto-generate after submit" preference across the app. Default
    // true on a fresh install (matches the backend default). When off,
    // the thread is created without firing an LLM reply.
    const stored = localStorage.getItem('loore_auto_generate');
    // A public (or circles) entry gets no automatic reply (Peter,
    // 2026-11-12); the stored preference stays for private entries.
    const autoGenerate = (stored === null ? true : stored === 'true')
      && !isSharedPrivacy(privacy_level);
    if (streaming_session_id) {
      const res = await api.post(
        `/drafts/streaming/${streaming_session_id}/save-as-node`,
        {
          content, privacy_level, ai_usage, agentic: true,
          auto_generate: autoGenerate, ...entry, send_key, form_key, revision,
        },
      );
      return res.data;
    }
    const res = await api.post('/textmode/start', {
      content, privacy_level, ai_usage, auto_generate: autoGenerate, ...entry,
      send_key,
    });
    return res.data;
  };

  // An uploaded audio file skips handleSubmit (NodeForm uploads it and
  // polls the transcription), so the form asks for the same two decisions
  // here and sends them with the upload (#342). Same fallback as above
  // when AI usage is off.
  const uploadReplyOptions = ({ ai_usage, privacy_level }) => {
    if (!isAiAllowed(ai_usage) || accountAiOff(user)) {
      addToast(
        accountAiOff(user) ? ACCOUNT_AI_OFF_TEXT
          : 'Turning off auto-generate. AI usage on some nodes is turned off.',
        8000,
      );
      return {};
    }
    const stored = localStorage.getItem('loore_auto_generate');
    const autoGenerate = (stored === null ? true : stored === 'true')
      && !isSharedPrivacy(privacy_level);
    return { agentic: true, ...(autoGenerate && { auto_generate: true }), ...entry };
  };

  const handleSuccess = (data) => {
    // Every path here (typed, recorded, uploaded) saved an entry.
    markHasOwnEntries();
    const llmNodeId = data?.llm_node_id;
    if (llmNodeId && data?.user_node_id) {
      // Through the user's entry so it gets its own URL/history step;
      // NodeDetail takes ?awaitLlm on to the pending LLM response.
      openAt(data.user_node_id, `/node/${data.user_node_id}?awaitLlm=${llmNodeId}`);
    } else if (llmNodeId) {
      openAt(llmNodeId, `/node/${llmNodeId}?awaitLlm=${llmNodeId}`);
    } else if (data?.user_node_id) {
      // Auto-generate off (#134): no LLM reply was created — land on the
      // user's own entry. /textmode/start returns user_node_id (not id).
      openAt(data.user_node_id, `/node/${data.user_node_id}`);
    } else if (data?.id) {
      // Fallback path (ai_usage not chat/train) — navigate to the plain
      // entry without the awaitLlm query param.
      openAt(data.id, `/node/${data.id}`);
    }
  };

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'flex-start',
      minHeight: 'calc(100vh - 120px)',
      padding: '60px 24px 40px',
      background: 'radial-gradient(ellipse at 50% 30%, rgba(196,149,106,0.05) 0%, transparent 70%)',
    }}>
      <h1 style={{
        fontFamily: 'var(--serif)',
        fontSize: 'clamp(1.6rem, 3.5vw, 2.2rem)',
        fontWeight: 300,
        color: 'var(--text-primary)',
        margin: introduction !== null ? '0 0 14px 0' : glean ? '0 0 12px 0' : '0 0 32px 0',
        maxWidth: '760px',
        textAlign: 'center',
      }}>
        {introduction !== null ? INTRODUCTIONS.thinkTitle : glean ? GLEAN_QUESTION : entryQuestion(user)}
      </h1>
      {introduction !== null && (
        <p style={{
          margin: '0 0 28px 0', maxWidth: '38rem', textAlign: 'center', textWrap: 'balance',
          fontFamily: 'var(--sans)', fontWeight: 300, lineHeight: 1.6, color: 'var(--text-secondary)',
        }}>
          {accountAiOff(user) ? INTRODUCTIONS.thinkNoteAiOff : INTRODUCTIONS.thinkNote}
        </p>
      )}
      {introduction === null && glean && (
        <p style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          lineHeight: 1.6,
          margin: '0 0 32px 0',
          maxWidth: '560px',
          textAlign: 'center',
        }}>
          {gleanLine(chosenSource(user))}
        </p>
      )}

      <div style={{ width: '1170px', maxWidth: '90vw' }}>
        <NodeForm
          parentId={null}
          hidePowerFeatures={!craftMode}
          hideAudioUpload={!craftMode || introduction !== null}
          initialPrivacyLevel={introduction === null ? undefined : 'private'}
          placeholder={introduction === null ? "Type what's on your mind…" : INTRODUCTIONS.thinkPlaceholder}
          onSubmitOverride={handleSubmit}
          uploadReplyOptions={uploadReplyOptions}
          onSuccess={handleSuccess}
          onSavedMeanwhile={() => markHasOwnEntries()}
        />
        {introduction !== null && <AttachedIntroduction id={introduction} gone={introductionGone} />}
      </div>
      {openingNode && <NodeOpeningSpinner />}
    </div>
  );
}
