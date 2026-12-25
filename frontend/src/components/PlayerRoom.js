import React from 'react';

// How much of the screen's bottom the floating audio player covers on a
// phone (GlobalAudioPlayer publishes it): 0px on a computer, and while no
// player is shown.
export const PLAYER_OFFSET = 'var(--floating-player-offset, 0px)';

/**
 * Room at the end of a page, as high as the floating player. Without it the
 * player lies over the last thing on the page, and there is nothing left to
 * scroll: under a thread that is the reply form with Send and Record.
 */
export default function PlayerRoom() {
  return <div aria-hidden="true" data-testid="player-room" style={{ minHeight: PLAYER_OFFSET }} />;
}
