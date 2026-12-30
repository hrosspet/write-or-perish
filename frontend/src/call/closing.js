// The page after Stop, while Loore makes its closing turn (docs/LIVE-CALL.md,
// "Stop"). The page is ready again: Record is there, and what this says stands
// beside it. The rules only, without a browser; the phones have the same
// (conformance/closing.json).
//
//   createClosing({replyId, placeId, aloud, tools})   from the engine's "over"
//       with *closing*, or from the status of the finished recording. placeId:
//       what the turn stands under (the entry of Stop, else Loore's last
//       answer). tools: false where Loore has none (a first reflection)
//
// Events:
//   status {status, content, aloud, meta}  GET /nodes/<replyId>/llm-status
//   gone      it answered 404 or 410: there was nothing to say
//   lost      it gives no answer any more
//   record    the person presses Record. The turn goes on without the page:
//             its words are not spoken any more, and its cards wait in the
//             thread until the conversation that begins now is over
//
// view():
//   line    the sentence below stands on the page
//   text    its words so far, or null
//   meta    what its tools did, for the cards; null until all is done
//   plays   its speech is to be played when it comes
//   parent  what the next conversation, and its recording, go under. The server
//           understands a replyId also when that node is gone by then
//   isOver  nothing more is asked
//   tools   false, as above; else it is not there

// What stands beside Record until all is done. The wording is changed here.
export const NOTING_TEXT = 'Loore is noting this down.';
export const CLOSING_TEXT = 'Loore is closing the reflection.'; // without tools

// The same from the server's answers, for createClosing: that Stop brought the
// closing turn, and what is said of it.
export const closingOf = (data) => (data.closing ? {
  closing: true, aloud: !!data.aloud, ...(data.tools === false ? { tools: false } : {}),
} : {});

export function createClosing({
  replyId, placeId = null, aloud = false, tools = true,
}) {
  const now = {
    line: true, text: null, meta: null, plays: aloud, parent: replyId, isOver: false,
    ...(tools ? {} : { tools: false }),
  };
  const end = (how = {}) => Object.assign(now, { line: false, isOver: true }, how);
  const events = {
    status({
      status, content = null, aloud: isAloud = aloud, meta = null,
    }) {
      if (status === 'failed') {
        // In the thread it stands as any reply that failed. Nothing is said
        // here: what the person said is saved.
        end({ text: null, plays: false, parent: placeId ?? replyId });
        return;
      }
      if (content) now.text = content;
      // There are no words to speak after all.
      if (!isAloud) now.plays = false;
      if (status === 'completed') end({ meta });
    },
    gone() { end({ text: null, plays: false, parent: placeId ?? replyId }); },
    lost() { end(); },
    record() { end({ plays: false }); },
  };
  return {
    handle({ type, ...data }) {
      if ((now.isOver && type !== 'record') || !events[type]) return;
      events[type](data);
    },
    view: () => ({ ...now }),
  };
}
