import React from 'react';

/**
 * The line a recording shows while audio waits here for Loore
 * (useStreamingTranscription's `notice`). Signing in happens in another tab:
 * this page goes on recording, and sends the rest by itself afterwards.
 */
export default function RecordingNotice({ notice }) {
  return (
    <>
      {notice.text}
      {notice.signIn && (
        <>
          {' '}
          <a href="/login" target="_blank" rel="noopener noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>Sign in</a>
        </>
      )}
    </>
  );
}
