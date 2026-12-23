# Five small repairs (A.241)

| What | Web and server | iPhone | Android |
|---|---|---|---|
| Loore can say who reads what | `backend/prompts/agentic.txt`, one paragraph before "Intentions" | same prompt | same prompt |
| The Commons count leaves out your own replies | `routes/commons.py` | same server number | same server number |
| Share page: drafts above published, newest first | `pages/SharePage.js` | `Features/Share/ShareView.swift` | `core/.../feature/ShareCommons.kt` |
| A card's lower row opens the card | `components/Bubble.js` | already does (`Features/Thread/Bubble.swift`, one tap gesture on the card) | already does (`feature/log/BubbleCard.kt`, the whole column is clickable) |
| "Discard draft" moves no button and asks first | `components/NodeForm.js`: on the "Draft saved" line | `Features/Write/NodeFormView.swift`: the trash button, last in the row | `feature/write/NodeForm.kt`: now a trash button, last in the row |

**The prompt's claims** rest on: artifact, todo and profile routes answer
their owner only; Loore's replies are private when made; a reply under a
public entry takes its level (another person's: locked public); publishing
a share makes a separate public node holding the share's text. When
something else starts showing one of these to another person (publishing an
intention, a share for chosen people), the paragraph has to change with it.
It points to no place for an entry's level: without craft mode no screen
shows it.

**HEURISTIC:** "Discard draft" asks first for a text of more than 200
characters (`ASK_BEFORE_DISCARD_CHARS` in `NodeForm.js` and in Android's
`NodeFormModel`, `askBeforeDiscardChars` in the iPhone's `NodeFormModel`).
The phones count UTF-16 units of the trimmed text, as the web does.

**Why the place differs on the phones:** their row with Send stays above the
keyboard while typing and the draft status line does not, so the button stays
in the row, after every other button.
