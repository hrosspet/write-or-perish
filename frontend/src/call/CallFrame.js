import React from 'react';
import './call.css';

/**
 * What comes after the live conversation's screen, in its frame (CallScreen.js):
 * the words above the sound, the sound at the same height of the window, and the
 * buttons below it. Whatever stands above or below, the sound stays where it is.
 *   corner     what the page shows on every screen
 *   above      Loore's closing words, or nothing
 *   sound      the line, or the page's pulse (and bars)
 *   isPlayer   below stand the player and Record. Else Record, where Stop was
 *   children   what stands below
 */
export default function CallFrame({
  corner, above, sound, isPlayer = false, children,
}) {
  return (
    <div className="call call-after">
      {corner}
      <div className="call-above">
        <div className="call-room">{above}</div>
      </div>
      <div className="call-sound">{sound}</div>
      <div className={`call-below${isPlayer ? ' call-player' : ''}`}>{children}</div>
    </div>
  );
}
