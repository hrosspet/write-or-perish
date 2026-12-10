import React from 'react';

// On/off switch with the look of the Craft mode switch in the nav bar menu
// and the Auto-generate switch on a thread: a 32 x 18 px track that is the
// accent colour when on, with a 14 px knob that slides right.
// It is a button with role="switch", so Tab reaches it, Space and Enter
// toggle it, and screen readers announce it as on or off. The label is the
// button's content, so a click on the label toggles it too.
// A disabled switch keeps its full colour unless `dimmed` is set: the
// global rule for disabled buttons would fade it, and a switch that is
// only locked or waiting for a save should not look unavailable.
// With `labelFirst` the label stands left of the track and the two are
// pushed to the ends of `width`, so a column of switches given the same
// width has its tracks one under another.
export default function Switch({
  checked, onChange, disabled, dimmed, title, labelFirst, width, children,
}) {
  const track = (
    <span style={{
      width: '32px',
      height: '18px',
      borderRadius: '9px',
      background: checked ? 'var(--accent)' : 'var(--border)',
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
        left: checked ? '16px' : '2px',
        transition: 'left 0.2s ease',
      }} />
    </span>
  );
  return (
    <button
      type="button"
      role="switch"
      aria-checked={!!checked}
      disabled={disabled}
      title={title}
      className="loore-switch"
      onClick={() => onChange(!checked)}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '8px',
        justifyContent: labelFirst ? 'space-between' : 'flex-start',
        width,
        maxWidth: '100%',
        background: 'none',
        border: 'none',
        padding: 0,
        font: 'inherit',
        color: 'inherit',
        textAlign: 'left',
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: dimmed ? 0.45 : 1,
      }}
    >
      {labelFirst ? children : track}
      {labelFirst ? track : children}
    </button>
  );
}
