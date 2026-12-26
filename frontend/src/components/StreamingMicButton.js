import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useStreamingTranscription } from '../hooks/useStreamingTranscription';
import { useLongRecordingWarning } from '../hooks/useLongRecordingWarning';
import { useOnlineStatus } from '../hooks/useOnlineStatus';
import { isSpendBlocked, notifySpendBlocked, spendCapToastMessage } from '../utils/spendCap';
import { useToast } from '../contexts/ToastContext';
import RecordingNotice from './RecordingNotice';

/**
 * StreamingMicButton - A microphone button that supports real-time streaming transcription.
 *
 * When recording, audio chunks are sent to the server every 5 minutes (configurable)
 * and transcribed in real-time. Transcript text appears in the draft while still recording.
 *
 * Props:
 * @param {number} parentId - Parent node ID (optional)
 * @param {string} privacyLevel - Privacy level for the node
 * @param {string} aiUsage - AI usage setting
 * @param {string} label - What the recording is for, when it isn't an entry (optional)
 * @param {Function} onRecordingStart - Called when recording starts (before streaming init)
 * @param {Function} onSession - Called with the session's id once the server has given it
 * @param {Function} onTranscriptUpdate - Called with updated transcript text
 * @param {Function} onComplete - Called when recording and transcription is complete
 * @param {Function} onError - Called on errors, also on one of a single part while the recording goes on
 * @param {Function} onStateChange - Called with the recorder's state: 'idle', 'initializing', 'recording',
 *   'finalizing', 'complete' or 'error'
 * @param {boolean} disabled - Whether no recording can be started; one that runs can
 *   always be stopped
 */
export default function StreamingMicButton({
  parentId = null,
  privacyLevel = 'private',
  aiUsage = 'none',
  label = null,
  onRecordingStart = null,
  onSession = null,
  onTranscriptUpdate = null,
  onComplete = null,
  onError = null,
  onStateChange = null,
  disabled = false,
  disabledReason = '',
}) {
  // The server took no more of the recording (past what one recording may
  // hold): stop as on Stop, so it is finalized with the chunks it took.
  const stopRef = useRef(null);
  const {
    sessionState,
    sessionId,
    duration,
    textEnded,
    textLate,
    mediaBlob,
    notice,
    isInterrupted,
    interruptionLine,
    startStreaming,
    stopStreaming,
    resumeRecording,
    cancelStreaming,
    getPartialBlob,
  } = useStreamingTranscription({
    parentId,
    privacyLevel,
    aiUsage,
    label,
    chunkIntervalMs: 15 * 1000, // 15 seconds — frequent uploads for safety
    onTranscriptUpdate,
    onComplete,
    onError,
    onLimitReached: () => stopRef.current?.(),
  });
  stopRef.current = stopStreaming;
  useEffect(() => {
    if (onStateChange) onStateChange(sessionState);
  }, [sessionState, onStateChange]);

  const onSessionRef = useRef(onSession);
  onSessionRef.current = onSession;
  useEffect(() => {
    if (sessionId) onSessionRef.current?.(sessionId);
  }, [sessionId]);

  // #127: at 59 minutes, say that one recording is turned into text up to
  // two hours (useLongRecordingWarning). Fires once per recording, with a
  // sound as well as a toast — these sessions often run with the screen off,
  // so a visual-only warning would go unnoticed.
  const { armAlertContext } = useLongRecordingWarning(
    duration, !['idle', 'complete', 'error'].includes(sessionState), textEnded, textLate);

  const { addToast } = useToast();
  const isOnline = useOnlineStatus();
  const isIdleOffline = !isOnline && sessionState === 'idle';
  const cannotStart = disabled && ['idle', 'complete'].includes(sessionState);

  // Preserve the recorded blob so the download button stays visible after auto-reset
  const [lastMediaBlob, setLastMediaBlob] = useState(null);

  // Capture blob when recording completes, before auto-reset clears it
  useEffect(() => {
    if (sessionState === 'complete' && mediaBlob) {
      setLastMediaBlob(mediaBlob);
    }
  }, [sessionState, mediaBlob]);

  // Clear preserved blob when starting a new recording
  useEffect(() => {
    if (sessionState === 'initializing') {
      setLastMediaBlob(null);
    }
  }, [sessionState]);

  // Auto-reset to idle after completion (no need for "Done - Click to reset" step)
  useEffect(() => {
    if (sessionState === 'complete') {
      // Small delay to ensure onComplete has finished
      const timer = setTimeout(() => {
        cancelStreaming();
      }, 100);
      return () => clearTimeout(timer);
    }
  }, [sessionState, cancelStreaming]);

  const handleDownload = useCallback(() => {
    const blob = mediaBlob || getPartialBlob() || lastMediaBlob;
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `recording-${new Date().toISOString().slice(0, 19).replace(/:/g, '-')}.webm`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }, [mediaBlob, getPartialBlob, lastMediaBlob]);

  const showDownload = useMemo(() => {
    return ['recording', 'finalizing', 'complete', 'error'].includes(sessionState) || lastMediaBlob != null;
  }, [sessionState, lastMediaBlob]);

  const handleClick = useCallback(() => {
    if (sessionState === 'idle') {
      // Block before any recording starts — a long recording stopped only at
      // the end would be lost work (issue #85).
      if (isSpendBlocked()) {
        notifySpendBlocked();
        addToast(spendCapToastMessage('record'), 8000);
        return;
      }
      // Create the alert context HERE, inside the user gesture — that
      // activation is what lets the 59-min chime start while backgrounded.
      armAlertContext();
      // Call onRecordingStart before starting to capture pre-existing content
      if (onRecordingStart) {
        onRecordingStart();
      }
      startStreaming();
    } else if (sessionState === 'recording') {
      // #245: after a mic interruption the primary action is Resume (which
      // re-acquires the mic); a dedicated Stop button appears alongside.
      if (isInterrupted) {
        resumeRecording();
      } else {
        stopStreaming();
      }
    } else if (sessionState === 'error') {
      cancelStreaming();
    }
  }, [sessionState, isInterrupted, startStreaming, stopStreaming, resumeRecording, cancelStreaming, onRecordingStart, armAlertContext, addToast]);

  // Format duration as MM:SS
  const formatDuration = (seconds) => {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  };

  // Determine button content based on state
  const getButtonContent = () => {
    switch (sessionState) {
      case 'idle':
        return (
          <>
            <MicIcon />
            <span>{isIdleOffline ? 'Offline' : 'Record'}</span>
          </>
        );
      case 'initializing':
        return (
          <>
            <MicIcon />
            <span>Record</span>
          </>
        );
      case 'recording':
        if (isInterrupted) {
          return (
            <>
              <PlayIcon />
              <span>Resume</span>
            </>
          );
        }
        return (
          <>
            <StopIcon />
            <span>{formatDuration(duration)}</span>
          </>
        );
      case 'finalizing':
        return (
          <>
            <LoadingIcon />
            <span>Finalizing...</span>
          </>
        );
      case 'complete':
        // Auto-reset will kick in, but just in case show idle state
        return (
          <>
            <MicIcon />
            <span>Record</span>
          </>
        );
      case 'error':
        return (
          <>
            <ErrorIcon />
            <span>Error - Retry</span>
          </>
        );
      default:
        return (
          <>
            <MicIcon />
            <span>Record</span>
          </>
        );
    }
  };

  return (
    <div style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-start', gap: '4px' }}>
      {notice && (
        <div role="status" style={{
          padding: '4px 10px',
          backgroundColor: 'var(--bg-card)',
          color: 'var(--accent)',
          border: '1px solid var(--accent)',
          borderRadius: '6px',
          fontSize: '12px',
          fontFamily: 'var(--sans)',
          fontWeight: 300,
          lineHeight: '1.4',
        }}>
          <RecordingNotice notice={notice} />
        </div>
      )}
      {isInterrupted && sessionState === 'recording' && (
        <div style={{
          padding: '4px 10px',
          backgroundColor: 'var(--bg-card)',
          color: 'var(--error)',
          border: '1px solid var(--error)',
          borderRadius: '6px',
          fontSize: '12px',
          fontFamily: 'var(--sans)',
          fontWeight: 300,
          lineHeight: '1.4',
        }}>
          {interruptionLine || 'Recording paused — another app took the microphone. '
            + 'Audio up to the interruption is saved.'}
        </div>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
        {/* The tooltip lives on this wrapper span, NOT the button: browsers
            suppress pointer events (and thus the native title tooltip) on
            disabled elements, so a title on the disabled button never shows.
            The span isn't disabled, so it receives hover and shows it (#62). */}
        <span
          title={
            (cannotStart && disabledReason)
              ? disabledReason
              : isIdleOffline
              ? "You're offline — reconnect to record audio."
              : undefined
          }
          style={{
            display: 'inline-flex',
            cursor: cannotStart || isIdleOffline || sessionState === 'initializing' || sessionState === 'finalizing' ? 'not-allowed' : 'default',
          }}
        >
          <button
            type="button"
            onClick={handleClick}
            disabled={cannotStart || isIdleOffline || sessionState === 'initializing' || sessionState === 'finalizing'}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              padding: '8px 16px',
              cursor: cannotStart || isIdleOffline || sessionState === 'initializing' || sessionState === 'finalizing' ? 'not-allowed' : 'pointer',
              opacity: cannotStart || isIdleOffline ? 0.35 : 1,
              // Let hover events reach the wrapper span when disabled so the
              // tooltip can show.
              pointerEvents: cannotStart || isIdleOffline ? 'none' : 'auto',
            }}
          >
            {getButtonContent()}
          </button>
        </span>
        {isInterrupted && sessionState === 'recording' && (
          <button
            type="button"
            onClick={() => stopStreaming()}
            title="Stop and save what was recorded so far"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '4px',
              padding: '8px 12px',
              cursor: 'pointer',
              fontSize: '12px',
            }}
          >
            <StopIcon />
            <span>Stop &amp; save</span>
          </button>
        )}
        {showDownload && (
          <button
            type="button"
            onClick={handleDownload}
            title="Download recording"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '4px',
              padding: '8px 12px',
              cursor: 'pointer',
              fontSize: '12px',
            }}
          >
            <DownloadIcon />
            <span>Save audio</span>
          </button>
        )}
      </div>
    </div>
  );
}

// Icon components
const MicIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
    <path d="M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3z" />
    <path d="M17 11c0 2.76-2.24 5-5 5s-5-2.24-5-5H5c0 3.53 2.61 6.43 6 6.92V21h2v-3.08c3.39-.49 6-3.39 6-6.92h-2z" />
  </svg>
);

const StopIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" style={{ fill: 'var(--error)' }}>
    <rect x="6" y="6" width="12" height="12" />
  </svg>
);

const PlayIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" style={{ fill: 'var(--accent)' }}>
    <path d="M8 5v14l11-7z" />
  </svg>
);

const LoadingIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" style={{ animation: 'spin 1s linear infinite' }}>
    <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8z" opacity="0.3" />
    <path d="M12 2v4c3.31 0 6 2.69 6 6h4c0-5.52-4.48-10-10-10z" />
    <style>{`@keyframes spin { 100% { transform: rotate(360deg); } }`}</style>
  </svg>
);

const ErrorIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" style={{ fill: 'var(--error)' }}>
    <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z" />
  </svg>
);

const DownloadIcon = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
    <path d="M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z" />
  </svg>
);
