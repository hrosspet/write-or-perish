# Five small repairs (A.241)

| What | Web and server | iPhone | Android |
|---|---|---|---|
| Loore can say who reads what | `backend/prompts/agentic.txt`, one paragraph before "Intentions" | same prompt | same prompt |
| The Commons count leaves out your own replies | `routes/commons.py` | same server number | same server number |
| Share page: drafts above published, newest first | `pages/SharePage.js` | not yet: `Features/Share/ShareView.swift` lists Published first | not yet: `core/.../feature/ShareCommons.kt` lists Published first |
| A card's lower row opens the card | `components/Bubble.js` | already does (`Features/Thread/Bubble.swift`, one tap gesture on the card) | already does (`feature/log/BubbleCard.kt`, the whole column is clickable) |
| "Discard draft" moves no button and asks first | `components/NodeForm.js` | not yet: `Features/Write/NodeFormView.swift`, a trash button between Send and the microphone, no question | not yet: `feature/write/NodeForm.kt`, a button between Send and the dictation buttons, no question |

**The prompt's claims** rest on: artifact, todo and profile routes answer
their owner only; Loore's replies are private when made; publishing a share
makes a separate public node holding the share's text. When something else
starts showing one of these to another person (publishing an intention, a
share for chosen people), the paragraph has to change with it.

**HEURISTIC:** "Discard draft" asks first for a text of more than 200
characters (`ASK_BEFORE_DISCARD_CHARS` in `NodeForm.js`).

**For the phones:** put "Discard draft" on the draft status line, which
keeps its height when empty, and ask with the app's delete confirmation
("Discard this text?" / "It can't be brought back." / "Discard" / "Keep
it"). On the Share screen, swap the Published and Drafts groups.
