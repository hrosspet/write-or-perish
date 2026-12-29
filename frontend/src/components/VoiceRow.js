import React, { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { loadVoices, VOICE_CHOICE_PATH, voiceInUse } from '../utils/voices';

/**
 * "Loore's voice" on the Account page: the name of the voice in use, and the
 * way to the page that lets the person hear and change it. Nothing while the
 * server has no choice of voices, nor when it does not answer.
 */
export default function VoiceRow({ rowStyle, labelStyle, inputStyle, helperStyle }) {
  const navigate = useNavigate();
  const { hash } = useLocation();
  const [name, setName] = useState(null);

  useEffect(() => {
    let here = true;
    loadVoices()
      .then((offer) => { if (here) setName(voiceInUse(offer)?.name || null); })
      .catch(() => {});
    return () => { here = false; };
  }, []);

  // Back from the voices (/account#voice): the page scrolled to its anchors
  // before this row was there.
  useEffect(() => {
    if (name && hash === '#voice') {
      document.getElementById('voice')?.scrollIntoView?.({ block: 'center' });
    }
  }, [name, hash]);

  if (!name) return null;
  return (
    <div id="voice" style={{ ...rowStyle, scrollMarginTop: '72px' }}>
      <div id="voice-label" style={labelStyle}>Loore's voice</div>
      <button
        type="button"
        aria-labelledby="voice-label voice-name voice-change"
        onClick={() => navigate(VOICE_CHOICE_PATH)}
        style={{
          ...inputStyle, cursor: 'pointer', textAlign: 'left', display: 'flex',
          alignItems: 'center', justifyContent: 'space-between',
        }}
      >
        <span id="voice-name">{name}</span>
        <span id="voice-change" style={{ color: 'var(--accent)', fontSize: '0.85rem' }}>Change</span>
      </button>
      <div style={helperStyle}>The voice in which Loore reads aloud to you.</div>
    </div>
  );
}
