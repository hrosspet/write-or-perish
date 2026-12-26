// Where the wait of a call's turn goes: from the person's last sound to
// Loore's first. Sent the way a voice turn's marks are (utils/voiceTiming,
// POST /api/voice/timing), which joins them with the server's own under the
// reply; its names for the moments are the server's. Timing never affects a
// call: every failure is ignored.

import api from '../api';
import { measureClock } from '../utils/voiceTiming';

const SERVER_NAMES = {
  pause: 'rec_stop', // the person's last sound
  sent: 'finalize_acked', // the server has the turn
  known: 'llm_node_known',
  firstPart: 'chunk_ready',
  firstSound: 'playing',
};

export function createTiming({ showInConsole = () => false } = {}) {
  let turn = null;
  let clock = null;

  const report = async (done) => {
    const marks = {};
    Object.entries(SERVER_NAMES).forEach(([name, serverName]) => {
      if (done.marks[name]) marks[serverName] = done.marks[name];
    });
    if (showInConsole()) {
      const since = (name) => (done.marks[name]
        ? Math.round(done.marks[name] - done.marks.pause) : null);
      console.info('[call] ms after the last sound', JSON.stringify({
        asked: since('asked'), sent: since('sent'), firstText: since('firstText'),
        firstPart: since('firstPart'), firstSound: since('firstSound'),
      }));
    }
    try {
      clock = clock || await measureClock();
      const { data } = await api.post('/voice/timing', {
        node_id: done.replyId, marks, offset_ms: clock.offset, rtt_ms: clock.rtt,
      });
      if (showInConsole()) console.info('[call] timing', JSON.stringify(data));
    } catch (e) { /* only a measurement */ }
  };

  return {
    // A turn is sent; *pausedAt*: the person's last sound.
    start(key, pausedAt) {
      turn = { key, replyId: null, marks: { pause: pausedAt, asked: Date.now() } };
    },
    answered(key, replyId) {
      if (!turn || turn.key !== key) return;
      turn.replyId = replyId;
      turn.marks.sent = Date.now();
      turn.marks.known = turn.marks.sent;
    },
    mark(name, replyId) {
      if (!turn || turn.replyId !== replyId || turn.marks[name]) return;
      turn.marks[name] = Date.now();
      if (name === 'firstSound') {
        report(turn);
        turn = null;
      }
    },
  };
}
