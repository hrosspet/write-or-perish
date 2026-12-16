import React, { useState, useRef, useCallback } from 'react';
import { useEffect } from 'react';
import { FaVolumeUp, FaSpinner } from 'react-icons/fa';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { useAudio } from '../contexts/AudioContext';
import { useAsyncTaskPolling } from '../hooks/useAsyncTaskPolling';
import { useTTSStreamSSE } from '../hooks/useSSE';
import { useToast } from '../contexts/ToastContext';
import { playErrorSound } from '../utils/errorSound';
import { isAiAllowed } from '../utils/aiUsage';

// The server's refusals of new speech (backend/utils/privacy.py; the
// iPhone app has the same words): the account's Default AI usage is None
// (SPEECH_REFUSED_ACCOUNT_MESSAGE), or the entry's, reply's or profile
// version's own AI usage is (SPEECH_REFUSED_MESSAGE).
export const ACCOUNT_SPEECH_REFUSED_TEXT =
  'Your Default AI usage is set to None, so no speech can be generated. '
  + 'You can change it in Account settings.';
export const REFERENCE_SPEECH_REFUSED_TEXT = ACCOUNT_SPEECH_REFUSED_TEXT;
export const ROW_SPEECH_REFUSED_TEXT =
  'AI usage is set to none here, so no speech can be generated.';

/**
 * Extracts the first markdown header from content
 */
const extractMarkdownHeader = (content) => {
  if (!content) return null;
  const lines = content.split('\n');
  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('#')) {
      // Remove all # characters and trim
      return trimmed.replace(/^#+\s*/, '').trim();
    }
  }
  return null;
};

/**
 * SpeakerIcon component fetches and plays audio for a node, a profile or
 * a saved reference (itemId). Shows loading spinner, play/pause state.
 * `hasTts`: speech of it is stored; `hasRecording` (nodes): the person's
 * own recording is. Either plays whatever the AI usage (Peter, 2026-12-14:
 * "Already created AI content should be able to be viewed / heard").
 * `buttonStyle` overrides the button's own style (its spacing, where a
 * row needs a larger tap target).
 * `announce`: the node may be a Voice reply whose changes wait for the
 * user's approval; its audio is then followed by the spoken announcement
 * while they wait (asked when it plays).
 */
const SpeakerIcon = ({ nodeId, profileId, itemId, content, isPublic, aiUsage, hasTts = false, hasRecording = false, onTtsGenerated, buttonStyle, ownRecording, announce = false }) => {
  const { user } = useUser();
  const { loadAudio, loadAudioQueue, updateChapters, appendChunkToQueue, appendAnnouncement, setGeneratingTTS, currentAudio, isPlaying, warmup, waitingForChunks, queueFinishedCount } = useAudio();
  const { addToast } = useToast();
  const [loading, setLoading] = useState(false);
  const [audioSrc, setAudioSrc] = useState(null);
  const [audioChunks, setAudioChunks] = useState(null); // For chunked playback
  const [audioChunkDurations, setAudioChunkDurations] = useState(null); // Server-provided durations
  const [ttsTaskActive, setTtsTaskActive] = useState(false);
  const [sseActive, setSseActive] = useState(false);
  const sseChunkCountRef = useRef(0);
  // Chapters determined for the currently-cached audio (#145). Held in a
  // ref so the in-session replay short-circuits below (cached audioSrc /
  // audioChunks) reuse the same chapter list the player was first loaded
  // with, instead of dropping the dropdown on a second click. Empty for
  // recorded-original or unstructured audio.
  const chaptersRef = useRef([]);
  // Last section_index seen on the SSE stream — used to refresh chapter
  // start times once per chapter as streaming crosses section boundaries.
  const lastSectionRef = useRef(null);

  const isNode = nodeId != null;
  const isItem = !isNode && itemId != null;
  const id = isNode ? nodeId : (isItem ? itemId : profileId);
  const entityType = isNode ? 'node' : (isItem ? 'item' : 'profile');
  const baseUrl = isNode ? `/nodes/${id}`
    : isItem ? `/external/items/${id}` : `/profile/${id}`;

  // Extract header from content if available. The "Node N" form is a
  // fallback only — when the content has a title, show just the title.
  const header = extractMarkdownHeader(content);
  const baseTitle = isNode ? `Node ${id}` : (isItem ? `Reference ${id}` : `Profile ${id}`);
  const fullTitle = header || baseTitle;

  // Chapter list for TTS playback (#145) — empty for unstructured text.
  const fetchChapters = useCallback(async () => {
    try {
      const res = await api.get(`${baseUrl}/tts-chapters`, {
        validateStatus: (s) => s === 200 || s === 404,
      });
      return res.status === 200 ? (res.data.chapters || []) : [];
    } catch (e) {
      return [];
    }
  }, [baseUrl]);

  // The approval announcement (Peter, 2026-11-12: "the announcement should
  // be TTSed as a separate chunk and appended to the queue. So that when
  // it's not pending, it's not voiced out anymore"): asked each time the
  // reply plays, so a replay after the user decided has none. null when
  // none is due (or the clip can't be had).
  const fetchAnnouncement = useCallback(async () => {
    if (!announce || !isNode) return null;
    try {
      const res = await api.get('/voice/approval-announcement', { params: { node: id } });
      if (!res?.data?.url) return null;
      const url = res.data.url.startsWith('http')
        ? res.data.url
        : `${process.env.REACT_APP_BACKEND_URL || ''}${res.data.url}`;
      return { url, duration: res.data.duration };
    } catch (e) {
      return null;
    }
  }, [announce, isNode, id]);

  // Play one audio file, followed by the announcement when it is due. With
  // it the file plays as a queue of two; its chapters keep their start
  // times (not chunk positions, which the clip would shift).
  const playFile = useCallback(async (url, chapters) => {
    const announcement = await fetchAnnouncement();
    if (!announcement) {
      await loadAudio({ url, title: fullTitle, id, type: entityType, chapters });
      return;
    }
    const byTime = (chapters || []).map(({ chunk_index: _chunk, ...rest }) => rest);
    await loadAudioQueue([url], { title: fullTitle, id, type: entityType, chapters: byTime }, null);
    await appendAnnouncement(announcement.url, announcement.duration, id);
  }, [fetchAnnouncement, loadAudio, loadAudioQueue, appendAnnouncement, fullTitle, id, entityType]);

  // SSE streaming for TTS chunks
  const handleChunkReady = useCallback((data) => {
    const chunkUrl = data.audio_url.startsWith('http')
      ? data.audio_url
      : `${process.env.REACT_APP_BACKEND_URL}${data.audio_url}`;
    const chunkDuration = data.duration != null ? data.duration : null;

    sseChunkCountRef.current += 1;
    const section = data.section_index != null ? data.section_index : null;

    if (sseChunkCountRef.current === 1) {
      // First chunk: start playback now, the chapters follow. The queue
      // must exist before the next chunk_ready: a stream whose TTS is
      // already complete sends every chunk at once, and chunks appended
      // while this waited for the chapters were dropped when it loaded.
      setLoading(false);
      lastSectionRef.current = section;
      chaptersRef.current = [];
      loadAudioQueue(
        [chunkUrl],
        { title: fullTitle, id, type: entityType, chapters: [] },
        chunkDuration != null ? [chunkDuration] : null
      );
      fetchChapters().then((chapters) => {
        chaptersRef.current = chapters;
        updateChapters(id, entityType, chapters);
      });
    } else {
      // Subsequent chunks: append to the active queue
      appendChunkToQueue(chunkUrl, chunkDuration);
      // When a chunk from a NEW section arrives, every earlier chunk is
      // already generated — so that chapter's cumulative start time is now
      // final. Refresh the chapter list so the indicator/seek are correct
      // progressively during streaming, one chapter at a time, rather than
      // only at completion (#145). The completion handler re-fetches once
      // more as a final backstop.
      if (section != null && section !== lastSectionRef.current) {
        lastSectionRef.current = section;
        fetchChapters().then((chapters) => {
          chaptersRef.current = chapters;
          updateChapters(id, entityType, chapters);
        });
      }
    }
  }, [fullTitle, id, entityType, loadAudioQueue, appendChunkToQueue, fetchChapters, updateChapters]);

  const handleAllComplete = useCallback((data) => {
    setSseActive(false);
    sseChunkCountRef.current = 0;
    // The queue ends once the announcement is in (or not due).
    if (announce && isNode) {
      fetchAnnouncement()
        .then((a) => (a ? appendAnnouncement(a.url, a.duration, id) : null))
        .finally(() => setGeneratingTTS(false));
    } else {
      setGeneratingTTS(false);
    }

    // Cache the final TTS URL for future replay
    if (data.tts_url) {
      const finalUrl = data.tts_url.startsWith('http')
        ? data.tts_url
        : `${process.env.REACT_APP_BACKEND_URL}${data.tts_url}`;
      setAudioSrc(finalUrl);
    }
    // The chapters fetched on the first streamed chunk were computed from
    // chunk durations that weren't all generated yet, so later chapters'
    // start times clustered together (wrong indicator + wrong seek). Now
    // that every chunk is generated, re-fetch the final chapters and swap
    // them into both the live player and the replay cache (#145).
    fetchChapters().then((chapters) => {
      chaptersRef.current = chapters;
      updateChapters(id, entityType, chapters);
    });
    // Fresh generation completes via this SSE path (the tts-status poll is
    // only a fallback), so tell the parent the entry now has TTS — this is
    // what makes the edit "regenerate audio?" prompt (#66) fire without a
    // page refresh.
    if (onTtsGenerated) onTtsGenerated();
  }, [setGeneratingTTS, onTtsGenerated, fetchChapters, updateChapters, id, entityType, announce, isNode, fetchAnnouncement, appendAnnouncement]);

  // A failed generation is announced as a failed voice reply is (#504):
  // the error sound, here with a toast, after the audio that did arrive
  // has played. Holds { finishedCount } while it waits for that audio.
  const failureAfterQueueRef = useRef(null);
  const announceTtsFailure = useCallback((partial) => {
    playErrorSound();
    addToast(partial
      ? "Loore couldn't read the rest aloud. Tap the speaker to try again from the start."
      : "Loore couldn't read this aloud. Tap the speaker to try again.", 6000);
  }, [addToast]);

  // A speech request the server refused is said the same way, never
  // silently: in the server's own sentence when its refusal carries a code
  // (the question an uninvited person's thread opens with has one audio
  // file for everyone; without it, 409 `question_audio_missing`, "This
  // question has no audio yet."), or when it is a 403 the page could not
  // foresee (another person's account set to None, a setting changed
  // elsewhere; PR 917), else in the failure's words. A 402 is already said
  // by the app's own banner or dialog (api.js).
  const announceTtsRefused = useCallback((err) => {
    const res = err && err.response;
    if (res && res.status === 402) return;
    const data = res && res.data;
    if (data && (data.code || res.status === 403)
        && typeof data.error === 'string' && data.error) {
      playErrorSound();
      addToast(data.error, 6000);
      return;
    }
    announceTtsFailure(false);
  }, [addToast, announceTtsFailure]);

  // The server's `error` event: generation failed. Turning the stream off
  // ends the reconnects (the server refuses a failed entry's stream); the
  // chunks already queued keep playing.
  const handleStreamError = useCallback(() => {
    const partial = sseChunkCountRef.current > 0;
    setSseActive(false);
    setGeneratingTTS(false);
    setLoading(false);
    sseChunkCountRef.current = 0;
    const ours = currentAudio && currentAudio.id === id && currentAudio.type === entityType;
    if (!partial || (ours && waitingForChunks)) {
      announceTtsFailure(partial);
    } else if (ours) {
      failureAfterQueueRef.current = { finishedCount: queueFinishedCount };
    }
    // Otherwise other audio has replaced this one: nothing to announce.
  }, [setGeneratingTTS, currentAudio, id, entityType, waitingForChunks, queueFinishedCount, announceTtsFailure]);

  useEffect(() => {
    const waiting = failureAfterQueueRef.current;
    if (!waiting) return;
    const ours = currentAudio && currentAudio.id === id && currentAudio.type === entityType;
    if (!ours) {
      failureAfterQueueRef.current = null;
    } else if (queueFinishedCount !== waiting.finishedCount) {
      failureAfterQueueRef.current = null;
      announceTtsFailure(true);
    }
  }, [currentAudio, id, entityType, queueFinishedCount, announceTtsFailure]);

  const { disconnect: disconnectSSE } = useTTSStreamSSE(id, {
    enabled: sseActive,
    entityType,
    onChunkReady: handleChunkReady,
    onAllComplete: handleAllComplete,
    onError: handleStreamError,
  });

  // TTS generation polling - fallback when SSE isn't used (profiles, or SSE failure)
  const {
    status: ttsStatus,
    data: ttsData,
    error: ttsError
  } = useAsyncTaskPolling(
    ttsTaskActive ? `${baseUrl}/tts-status` : null,
    { enabled: ttsTaskActive }
  );

  // Reset cached audio when the node/profile changes OR its content is
  // edited. Without the `content` dependency, editing a node and choosing
  // "regenerate" cleared the server-side audio but this component kept its
  // cached audioSrc/chunks, so the next play replayed the stale clip
  // instead of regenerating (#66). Content only changes on a real edit, so
  // this correctly invalidates the cache exactly then.
  useEffect(() => {
    setAudioSrc(null);
    setAudioChunks(null);
    setAudioChunkDurations(null);
    setLoading(false);
    setTtsTaskActive(false);
    setSseActive(false);
    sseChunkCountRef.current = 0;
    chaptersRef.current = [];
    lastSectionRef.current = null;
    failureAfterQueueRef.current = null;
  }, [nodeId, profileId, itemId, content]);

  // Clean up SSE on unmount
  useEffect(() => {
    return () => {
      if (sseActive) {
        disconnectSSE();
        setGeneratingTTS(false);
      }
    };
  }, [sseActive, disconnectSSE, setGeneratingTTS]);

  // Handle TTS completion (polling fallback)
  useEffect(() => {
    if (ttsStatus === 'completed' && ttsData) {
      const ttsUrl = (ttsData.node || ttsData.item || ttsData.profile || {}).audio_tts_url;
      if (ttsUrl) {
        // Build absolute URL
        const srcUrl = ttsUrl.startsWith('http')
          ? ttsUrl
          : `${process.env.REACT_APP_BACKEND_URL}${ttsUrl}`;
        setAudioSrc(srcUrl);
        // Add a small delay to ensure file is available on server before loading
        setTimeout(() => {
          loadAudio({ url: srcUrl, title: fullTitle, id, type: entityType });
        }, 500);
        // Tell the parent this entry now has generated TTS, so its cached
        // node/profile object updates without a page refresh — otherwise the
        // edit flow's "regenerate audio?" prompt (#66) wouldn't fire until
        // the page is reloaded.
        if (onTtsGenerated) onTtsGenerated();
      }
      setTtsTaskActive(false);
      setLoading(false);
    } else if (ttsStatus === 'failed') {
      console.error('TTS generation failed:', ttsError);
      setTtsTaskActive(false);
      setLoading(false);
    }
  }, [ttsStatus, ttsData, ttsError, entityType, id, loadAudio, fullTitle, onTtsGenerated]);

  // Show for voice-mode users, or for any authenticated user on public posts
  if (!user || (!user.voice_mode_enabled && !isPublic && !ownRecording)) {
    return null;
  }

  // New speech sends the text to a model, so none is asked for where the
  // entry's, reply's or profile version's own AI usage is 'none', nor
  // while the account's Default AI usage is None (a saved reference has
  // no setting of its own; the server refuses both: privacy.speech_allowed;
  // Peter, 2026-12-14: "account ai usage None means no AI requests go
  // out"). Speech or a recording already stored still plays: playing a
  // file sends nothing to a provider. The speaker is off only where
  // nothing is stored. A user object without the setting leaves the
  // account's part to the server.
  const accountAiOff = user.default_ai_usage != null
    && !isAiAllowed(user.default_ai_usage);
  const rowAiOff = !isItem && aiUsage === 'none';
  const newSpeechOff = rowAiOff || accountAiOff;
  const noAiAccess = newSpeechOff && !hasTts && !hasRecording;

  const handleClick = async () => {
    if (noAiAccess || loading || ttsTaskActive || sseActive) return;
    warmup(); // Unlock audio on Safari during user gesture

    try {
      // If we already have audio chunks cached, play them (carry the
      // chapters from the first load so a same-session replay keeps the
      // dropdown — #145)
      if (audioChunks && audioChunks.length > 0) {
        await loadAudioQueue(audioChunks, { title: fullTitle, id, type: entityType, chapters: chaptersRef.current }, audioChunkDurations);
        return;
      }

      // If we already have a single audio source, play it (same: preserve
      // the cached chapters on replay — #145)
      if (audioSrc) {
        await playFile(audioSrc, chaptersRef.current);
        return;
      }

      setLoading(true);

      // Attempt to fetch existing audio URLs
      let original_url = null;
      let tts_url = null;
      let has_audio_chunks = false;
      try {
        const res = await api.get(`${baseUrl}/audio`, {
          validateStatus: (status) => status === 200 || status === 404
        });
        if (res.status === 200) {
          original_url = res.data.original_url;
          tts_url = res.data.tts_url;
          has_audio_chunks = res.data.has_audio_chunks || false;
        }
        // If status is 404, both remain null (no audio exists yet)
      } catch (getErr) {
        // Handle any other errors
        console.error('Error checking for audio:', getErr);
      }

      // Prefer original recording (including audio chunks) over TTS
      // If audio chunks exist, try loading them before falling back to TTS
      if (has_audio_chunks && isNode) {
        try {
          const chunksRes = await api.get(`${baseUrl}/audio-chunks`, {
            validateStatus: (status) => status === 200 || status === 404
          });
          if (chunksRes.status === 200 && chunksRes.data.chunks?.length > 0) {
            const chunksData = chunksRes.data.chunks;
            const chunkUrls = chunksData.map(chunk => {
              const url = typeof chunk === 'string' ? chunk : chunk.url;
              return url.startsWith('http') ? url : `${process.env.REACT_APP_BACKEND_URL}${url}`;
            });
            const chunkDurations = chunksData.map(chunk =>
              typeof chunk === 'object' && chunk.duration != null ? chunk.duration : null
            );
            setAudioChunks(chunkUrls);
            setAudioChunkDurations(chunkDurations);
            setLoading(false);
            await loadAudioQueue(chunkUrls, { title: fullTitle, id, type: 'node' }, chunkDurations);
            return;
          }
        } catch (chunksErr) {
          console.error('Error loading audio chunks:', chunksErr);
        }
      }

      let urlPath = original_url || tts_url;

      if (!urlPath && isNode) {
        // No single audio file - check for audio chunks (streaming transcription nodes)
        try {
          const chunksRes = await api.get(`${baseUrl}/audio-chunks`, {
            validateStatus: (status) => status === 200 || status === 404
          });
          if (chunksRes.status === 200 && chunksRes.data.chunks?.length > 0) {
            // Backend returns [{url, duration}, ...] with accurate durations from ffprobe
            const chunksData = chunksRes.data.chunks;
            const chunkUrls = chunksData.map(chunk => {
              const url = typeof chunk === 'string' ? chunk : chunk.url;
              return url.startsWith('http') ? url : `${process.env.REACT_APP_BACKEND_URL}${url}`;
            });
            // Extract server-provided durations (accurate via ffprobe)
            const chunkDurations = chunksData.map(chunk =>
              typeof chunk === 'object' && chunk.duration != null ? chunk.duration : null
            );
            setAudioChunks(chunkUrls);
            setAudioChunkDurations(chunkDurations);
            setLoading(false);
            await loadAudioQueue(chunkUrls, { title: fullTitle, id, type: 'node' }, chunkDurations);
            return;
          }
        } catch (chunksErr) {
          console.error('Error checking for audio chunks:', chunksErr);
        }
      }

      if (!urlPath) {
        // No audio exists — only voice-mode users may generate TTS
        if (!user.voice_mode_enabled) {
          setLoading(false);
          return;
        }
        // No new speech here (the stored speech is gone, or only part of
        // a run was made): nothing is sent, and the server's reason is
        // said. Parts of an unfinished run are not played on their own.
        if (newSpeechOff) {
          setLoading(false);
          addToast(rowAiOff ? ROW_SPEECH_REFUSED_TEXT : ACCOUNT_SPEECH_REFUSED_TEXT, 6000);
          return;
        }
        // Start async TTS generation (an earlier failure's announcement
        // no longer applies)
        failureAfterQueueRef.current = null;
        try {
          await api.post(`${baseUrl}/tts`);
        } catch (ttsErr) {
          console.error('Speech request refused:', ttsErr);
          setLoading(false);
          announceTtsRefused(ttsErr);
          return;
        }

        // Use SSE for streaming playback (nodes and profiles)
        sseChunkCountRef.current = 0;
        setSseActive(true);
        setGeneratingTTS(true);
        // loading stays true until first chunk arrives
        return;
      }

      const srcUrl = urlPath.startsWith('http')
        ? urlPath
        : `${process.env.REACT_APP_BACKEND_URL}${urlPath}`;
      setAudioSrc(srcUrl);

      // Load audio into global player (chapters only for TTS audio —
      // recorded-original playback has no section structure, #145)
      const chapters = (!original_url && tts_url) ? await fetchChapters() : [];
      chaptersRef.current = chapters;
      if (original_url) {
        await loadAudio({ url: srcUrl, title: fullTitle, id, type: entityType, chapters });
      } else {
        await playFile(srcUrl, chapters);
      }
      setLoading(false);
    } catch (err) {
      console.error('Error playing audio:', err);
      // A refusal the page could not foresee (another person's account
      // set to None, a setting changed elsewhere): the server's words.
      if (err?.response?.status === 403 && err.response.data?.error) {
        addToast(err.response.data.error, 6000);
      }
      setLoading(false);
      setTtsTaskActive(false);
      setSseActive(false);
      setGeneratingTTS(false);
    }
  };

  // Check if this is the currently playing audio
  const isCurrentlyPlaying = currentAudio &&
    currentAudio.id === id &&
    currentAudio.type === entityType &&
    isPlaying;

  const isActive = loading || ttsTaskActive || sseActive;

  return (
    <button onClick={handleClick} title={noAiAccess ? 'TTS disabled — No AI access' : isActive ? 'Generating audio...' : 'Play audio'}
        disabled={noAiAccess}
        style={{ background: 'none', border: 'none', cursor: noAiAccess ? 'not-allowed' : 'pointer', padding: 0, marginLeft: '8px', opacity: noAiAccess ? 0.35 : 1, ...buttonStyle }}>
      {isActive ? <FaSpinner className="spin" /> : <FaVolumeUp color={isCurrentlyPlaying ? 'var(--accent)' : 'inherit'} />}
    </button>
  );
};

export default SpeakerIcon;
