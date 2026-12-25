import React from 'react';
import { ACCOUNT_AI_OFF_TEXT, TRAIN_REFUSED_MESSAGE } from '../utils/aiUsage';

/**
 * PrivacySelector component for selecting privacy level and AI usage permissions.
 */
const PrivacySelector = ({
  privacyLevel = "private",
  aiUsage = "none",
  onPrivacyChange,
  onAIUsageChange,
  disabled = false,
  // Replies in public threads inherit the thread's privacy (#228) —
  // render a quiet static note instead of the dropdown.
  lockPrivacy = false,
  // An entry Loore fetched through the X API (node.train_refused, #689):
  // Train is not offered, and the note says why.
  trainRefused = false,
  // Imports are always private (#677): no choice, one line in its place.
  hidePrivacy = false,
  privacyNote = null,
  // The account's Default AI usage is None: Chat and Train are not offered
  // (an entry already marked so keeps and shows its mark, and nothing is
  // sent while the account stays at None).
  accountAiOff = false,
}) => {
  const labelStyle = {
    display: 'block',
    marginBottom: '6px',
    fontFamily: 'var(--sans)',
    fontWeight: 400,
    fontSize: '0.7rem',
    textTransform: 'uppercase',
    letterSpacing: '0.14em',
    color: 'var(--text-muted)',
  };

  const selectStyle = {
    width: '100%',
    padding: '10px 14px',
    borderRadius: '6px',
    border: '1px solid var(--border)',
    backgroundColor: disabled ? 'var(--bg-surface)' : 'var(--bg-input)',
    color: 'var(--text-secondary)',
    fontSize: '0.9rem',
    fontFamily: 'var(--sans)',
    fontWeight: 300,
    appearance: 'none',
    WebkitAppearance: 'none',
    outline: 'none',
    cursor: 'pointer',
    transition: 'border-color 0.3s',
  };

  const descStyle = {
    fontSize: '0.8rem',
    color: 'var(--text-muted)',
    marginTop: '4px',
    fontFamily: 'var(--sans)',
    fontWeight: 300,
  };

  return (
    <div style={{
      marginTop: '12px',
      marginBottom: '12px',
    }}>
      {hidePrivacy ? (
        <div style={{ marginBottom: '12px' }}>
          <div style={descStyle}>{privacyNote}</div>
        </div>
      ) : lockPrivacy ? (
        <div style={{ marginBottom: '12px' }}>
          <label style={labelStyle}>
            Privacy Level
          </label>
          <div style={descStyle}>
            Public — inherited from the thread.
          </div>
        </div>
      ) : (
      <div style={{ marginBottom: '12px' }}>
        <label style={labelStyle}>
          Privacy Level
        </label>
        <select
          value={privacyLevel}
          onChange={(e) => onPrivacyChange(e.target.value)}
          disabled={disabled}
          style={selectStyle}
        >
          <option value="private">🔒 Private · No other user can see this</option>
          {/* Not selectable, as on the Account page: /textmode/start
              refuses it, and a form without this control would be stuck
              on a remembered Circles. */}
          <option value="circles" disabled>👥 Circles · Shared with specific groups (coming soon)</option>
          <option value="public">🌐 Public · Anyone can see this</option>
        </select>
        <div style={descStyle}>
          {privacyLevel === 'private' && 'This note is private. No other user can see it.'}
          {privacyLevel === 'circles' && 'Circles is coming soon. Until then no other user can see this note.'}
          {privacyLevel === 'public' && 'This note will be visible to all users.'}
        </div>
      </div>
      )}

      <div>
        <label style={labelStyle}>
          AI Usage
        </label>
        <select
          value={aiUsage}
          onChange={(e) => onAIUsageChange(e.target.value)}
          disabled={disabled}
          style={selectStyle}
        >
          <option value="none">🚫 None · No AI access</option>
          {(!accountAiOff || aiUsage === 'chat') && (
            <option value="chat">💬 Chat · AI can use for responses</option>
          )}
          {!trainRefused && (!accountAiOff || aiUsage === 'train') && (
            <option value="train">🧠 Train · AI can use for training</option>
          )}
        </select>
        <div style={descStyle}>
          {aiUsage === 'none' && 'AI will not access this note.'}
          {aiUsage === 'chat' && 'AI can read this note to generate responses, but won\'t use it for training.'}
          {aiUsage === 'train' && 'AI can use this note for training data to improve the model.'}
        </div>
        {trainRefused && (
          <div style={descStyle}>{TRAIN_REFUSED_MESSAGE}</div>
        )}
        {accountAiOff && (
          <div style={descStyle}>{ACCOUNT_AI_OFF_TEXT}</div>
        )}
      </div>
    </div>
  );
};

export default PrivacySelector;
