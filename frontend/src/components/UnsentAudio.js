import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTheme } from '../contexts/ThemeContext';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import { forgetCohortOnSignOut } from '../utils/cohort';
import { onPageReturn } from '../utils/pageReturn';
import { NO_ANSWER } from '../utils/recordingPiece';
import {
  AUDIO_LEFT, deleteUnsentAudio, dropEnded, holdsUnsentAudio, sendKept, unreadableAudio,
} from '../utils/unsentAudio';
import {
  buttonsStyle, cardStyle, notNowStyle, overlayStyle, startStyle, textStyle, titleStyle,
} from './FreePeriodDialog';

// INTRODUCED HEURISTIC: audio that found no answer is tried again after a
// minute, besides when the connection or the person comes back.
const TRY_AGAIN_MS = 60000;
const UNTIL_CLICKED_MS = 24 * 3600 * 1000;

// Voice itself has the two buttons on its page.
const arrivedText = () => (window.location.pathname === '/voice'
  ? 'The rest of your recording has reached Loore.'
  : 'The rest of your recording has reached Loore: open Voice to continue or discard it.');

/**
 * The recorded audio an earlier page of this browser could not send
 * (utils/unsentAudio): sends it for the signed-in account and says when it
 * has arrived; what the server can't read is offered as a file. And, as on
 * the phones (#763), a sign-out asks first while there is some: it deletes
 * that audio.
 */
export default function UnsentAudio() {
  const { user, loading } = useUser();
  const { addToast } = useToast();
  const userId = user?.id;
  const [signOutLink, setSignOutLink] = useState(null);
  const offeredRef = useRef(new Set());

  useEffect(() => { if (!loading) dropEnded(userId); }, [userId, loading]);

  useEffect(() => {
    if (!userId) return undefined;
    let over = false;
    let timer = null;
    const offer = async (sessionId) => {
      if (offeredRef.current.has(sessionId)) return;
      offeredRef.current.add(sessionId);
      const { blob, forget } = await unreadableAudio(sessionId);
      const linkStyle = { color: 'var(--accent)' };
      addToast(
        <>
          Loore couldn't read part of a recording. This browser still has it:{' '}
          <a
            href={URL.createObjectURL(blob)}
            download={blob.type.startsWith('audio/mp4') ? 'recording.m4a' : 'recording.webm'}
            // The browser doesn't tell whether it has saved the file: the audio
            // stays, and this message with it, until Discard.
            onClick={(event) => event.stopPropagation()}
            style={linkStyle}
          >
            Save the audio
          </a>
          {' · '}
          <a href="#discard" onClick={(event) => { event.preventDefault(); forget(); }} style={linkStyle}>
            Discard
          </a>
        </>,
        UNTIL_CLICKED_MS,
      );
    };
    const send = async () => {
      clearTimeout(timer);
      const { arrived, unreadable, waits } = await sendKept(userId);
      if (over) return;
      if (waits?.reason === NO_ANSWER) timer = setTimeout(send, TRY_AGAIN_MS);
      new Set(arrived.map((message) => message || arrivedText()))
        .forEach((text) => addToast(text, 10000));
      unreadable.forEach(offer);
    };
    send();
    window.addEventListener(AUDIO_LEFT, send);
    const offReturn = onPageReturn(send);
    return () => {
      over = true;
      clearTimeout(timer);
      window.removeEventListener(AUDIO_LEFT, send);
      offReturn();
    };
  }, [userId, addToast]);

  // Every sign-out of the web app is a link to /auth/logout, on many pages.
  const goingOnRef = useRef(null);
  const signOut = useCallback((link) => {
    if (link.isConnected) {
      goingOnRef.current = link;
      link.click();
      goingOnRef.current = null;
    } else {
      // The menu it stood in has closed.
      forgetCohortOnSignOut();
      window.location.assign(link.href);
    }
  }, []);
  useEffect(() => {
    if (!userId) return undefined;
    const onClick = async (event) => {
      const link = event.target.closest?.('a[href*="/auth/logout"]');
      if (!link || link === goingOnRef.current) return;
      event.preventDefault();
      event.stopPropagation();
      if (await holdsUnsentAudio(userId)) setSignOutLink(link);
      else signOut(link);
    };
    // Captured on the way down: before React's own listeners.
    document.addEventListener('click', onClick, true);
    return () => document.removeEventListener('click', onClick, true);
  }, [userId, signOut]);

  if (!signOutLink) return null;
  return (
    <SignOutQuestion
      onStay={() => setSignOutLink(null)}
      onSignOut={async () => {
        await deleteUnsentAudio(userId);
        setSignOutLink(null);
        signOut(signOutLink);
      }}
    />
  );
}

// The phones' question (SignOutQuestion), in their words.
function SignOutQuestion({ onStay, onSignOut }) {
  const { theme } = useTheme();
  const stayRef = useRef(null);
  useEffect(() => {
    stayRef.current.focus();
    const onKey = (event) => { if (event.key === 'Escape') onStay(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onStay]);
  return (
    <div className="loore-free-period-veil" style={overlayStyle(theme === 'light')} onClick={onStay}>
      <div
        className="loore-free-period-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="unsent-audio-title"
        style={cardStyle}
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="unsent-audio-title" style={titleStyle}>Sign out of Loore?</h2>
        <p style={textStyle}>
          Some audio you recorded hasn't reached Loore yet. Signing out deletes it from
          this browser. If you stay signed in, it uploads when you're back online.
        </p>
        <div style={buttonsStyle}>
          <button type="button" ref={stayRef} onClick={onStay} style={startStyle}>Stay signed in</button>
          <button type="button" onClick={onSignOut} style={notNowStyle}>Sign out and delete it</button>
        </div>
      </div>
    </div>
  );
}
