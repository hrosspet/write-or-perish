# A Home of one's own (`OWN_HOME_V1`, A.234)

**The switch stays off for real accounts until somebody other than its builder has tested the isolation of the frame ("The frame" and "The proof" below).** The page's code reads a person's diary, and so far only the one who built the frame has tried to get out of it.

A person says what they would rather meet on their Home page. The model that answers them in Loore writes the page. They look at it beside the one they have, and keep it, change it or leave it. The page works with their own things: their intentions, their entries, their to-do list, a recording that starts under a question of theirs. They can go back to any earlier page, and to Loore's own Home, with one press that no page can hide.

Off by default. While it is off, every route answers 404, the signed-in user's data has no `own_home` key, and Home is as it was. Web only: the phone apps show Loore's Home.

## The way of a page

| Step | Where |
|---|---|
| "Change this page" stands under Loore's cards, for a person who has at least one entry | `frontend/src/ownHome/OwnHome.js` |
| The wish, typed or spoken (`/?home=change`) | `Change` |
| The model writes: `POST /api/own-home/proposals`, job `write_own_home`. One request, and one more when the answer has not the right form. None after one that was declined or cut off | `backend/tasks/own_home.py`, rules in `backend/prompts/own_home.txt` |
| What the page reads is said, once per kind of thing, before it runs for the first time | `Agree`, `OwnHome.agreed_reads` |
| The new page beside the present one (`/?home=new`). It runs with the person's own things. A press says what it would do, and does nothing | `Beside` |
| "Keep it" makes it a version of the artifact kind `own_home` | `UserArtifact` |
| Earlier pages (`/?home=earlier`), looked at beside the present one, used again with one press | `Earlier` |

A page has three parts: a line that names what it reads, one style, one script. `backend/utils/own_home.py` (`parse_page`) is the only place that says what a page is. A change of a page comes back as replacements in its text; all are applied or none.

**The note above a new page** says only what the person asked for and doesn't get, and what they can do about it, in at most two sentences. When everything is there, there is none. How a page finds its things or can be changed is not said there: a person who doesn't write programs has nothing from it.

**A page they looked at and didn't keep stays until there is another one.** When they ask for one more thing and the answer is only a sentence, or no answer comes, or they press "Stop", or the changed page doesn't run, the page before it stands there again with the reason above it, and can be kept or changed (`OwnHomeProposal`, `before` in the answers of the routes). Only one page is written at a time per person; a lock keeps two presses at the same moment from starting two.

**What the request holds:** the rules, the wish, the present page's code, and nothing else from Loore. A test marks every text a person can have and finds none of them in the four kinds of request. A sentence the person writes into the wish may stand on the page as they wrote it. It is their page: encrypted, not in any prompt or list, deleted with their content.

If a page could ever be handed to somebody else, a check of the words in it belongs there: at the moment of sharing, with a preview of what the other person would get. Nothing of that is built.

## The frame

The page's code was written by a model from somebody's words, and it reads that person's diary. So it has to be unable to send anything anywhere, whatever it contains.

- **It runs in a worker, not in a document.** A sandboxed frame with a strict policy leaves two ways out that no policy closes: WebRTC, and `<link rel="dns-prefetch">`, which looks up a host name that can carry text. A worker has no document, no links, no windows, no WebRTC and no navigation. It draws by handing over HTML as text. A script that never ends stops the worker and not Loore.
- **Loore's own program in the frame** (`frontend/public/own-home/frame.js`) builds the picture from that text out of a list of allowed elements and attributes. There is no element on it that loads anything, no address, no event handler. Styles go through a check for addresses. The names of everything that can reach the network are taken out of the worker, and a script with `import(` is not run.
- **The frame** has `sandbox="allow-scripts"` and the policy `default-src 'none'`: scripts only with a number made for this one frame, pictures only when written out in full, no form, no base address (`frontend/src/ownHome/frameDoc.js`).
- **Loore's page** lets frames load only the video player of the Commons (`frame-src`, set by `frontend/src/utils/framePolicy.js` before the frame exists; not in `index.html`, because a policy can't be widened and the page of a private copy needs another one). A frame that loads a second time is removed.

The rule for any change here: every way out is closed by two of these, not by one. One exception is known: the lookups of a `link` element are stopped by the list alone, because no policy does it. So `link` must never come onto the list, and the script must never get a document.

### What a page can ask

The page talks to Loore through a fixed list (`frontend/src/ownHome/bridge.js`). Each request is checked and answered from the ordinary API as the signed-in person.

| | |
|---|---|
| Draw | `show(html)`, `on(name, fn)`, `esc(text)` |
| Read | `intentions()`, `entries({count})`, `entry(id)`, `todo()` |
| Do | `record({question})`, `write({question})`, `open(id)`, `play(id)`, `go(place)` |
| Keep | `recall()`, `remember(object)` |
| Know | `now()`, `theme` |

- It reads only what its first line names and the person agreed to, and only entries it was given in the list of the last ones.
- It does something only within five seconds of a real press, one thing per press. A page can't switch the microphone on by itself, and Back or a reload doesn't either.
- A question is put above a recording only if it stands in the page's code word for word. Otherwise a page could make a question out of an entry marked None, and the question goes to a model.
- When Loore can't do one of these just now, Loore says so to the person in its own words. It is never counted as a mistake of the page, whether the page waited for the answer or not (`told` in `bridge.js` and `frame.js`).
- "Their last entries" are what the person said or wrote themselves, in a Voice or Text session too. Loore's replies, an empty session and somebody else's public reply are not among them.
- What the page keeps is saved one value after the other, so the last one set is the one that stays.
- An unanswered question is opened again only as it would be asked now: for the same mode, with the account's present AI usage.
- An intention's text comes without its first sentence when that only repeats the title.
- What it keeps may not hold six words in a row of what it was given to read. An entry would otherwise live on there after it was deleted.
- Publishing, sharing, deleting, privacy, AI usage and spending are not on the list. Anything not on the list is refused.

Entries with AI usage None can be shown to their owner by the page, as in the Log. They reach no model: the page can't ask one anything, and the request that writes a page holds no entry.

### When a page doesn't run

An error, an endless script, nothing drawn, too much drawn: the frame is taken away and Loore's Home stands there with one line that says why, "Try it again" and "Ask (model) to repair it". When Loore could not read something the page shows, the page stays, with a line above it and "Try it again". A new page that doesn't run is sent back for repair once by itself, with the kind of the failure and the line of the script, never with the error's text, which can quote an entry. After that only when the person asks. A page that took the whole browser tab with it isn't opened again by itself at the next visit in that tab. Another tab waits 30 seconds before it believes the mark, because the page may still be opening there.

**Only a page on the screen is judged.** Behind another browser tab, or behind the other of the two pages on a phone, a page gets no turns and no height from the browser, and a good page looks like one that hangs or draws nothing. So a page is opened when somebody can see it, its seconds are counted only while somebody can, and whatever stops it in between is not reported: it is opened again when they come back (`OwnHomeFrame.js`). No repair, which costs, can start from a page nobody saw. The one exception is a page that tries to lead the frame elsewhere: it is gone at once, and it isn't sent for repair.

## The proof

`node frontend/browser-tests/own-home/prove.js` runs a page that tries 145 ways out (37 by its script, 71 by what it draws, 37 by its styles) in the real frame. A listener on this computer writes down everything that arrives, over TCP and UDP, and Chrome's own network log is searched for looked-up names. The same attempts run once in an open page without any lock, so that a silence means something, and once per lock with the others taken away. It takes four minutes and ends with an error when something gets out. **Run it after every change of `frame.js`, `frameDoc.js` or `framePolicy.js`.** It is not part of CI, which has no browser.

Result of 23 December 2026, Chrome 159, and the same pages in WebKit (`webkit.swift`):

| | Arrived in Chrome | Arrived in WebKit |
|---|---|---|
| An open page, no lock | 94 of the attempts, and 3 looked-up names | 77 |
| **As built** | **nothing, no name** | **nothing** |
| As built, a script that imports | nothing: it isn't run | nothing |
| The script, with only the policy left | nothing | nothing |
| No policy, only the missing names and the list of elements | nothing | 1, `import()` of an address, measured before the check for it was added |
| What is drawn, with only the policy left | 2 connections (`prerender`, `preconnect`) and 2 looked-up names | 1 connection |
| The same, and no `frame-src` on Loore's page | the frame leads itself away as well (`meta refresh`) | the same |

The last two rows are the reason for the list of elements and for the worker: a policy alone does not hold.

| Way out | Stopped by | And by |
|---|---|---|
| `fetch`, `XMLHttpRequest`, `WebSocket`, `WebTransport`, `EventSource`, `sendBeacon`, a cache | not there in the worker | policy (`default-src 'none'`) |
| `importScripts`, a worker in the worker, a shared or service worker | not there in the worker | policy |
| `import()` of an address, of written-out code, of a blob | such a script isn't run; the server doesn't keep it | policy |
| WebRTC | a worker has none | not there in the worker |
| `eval`, `new Function`, a timer with text | policy | nothing they could reach |
| Fonts, `canvas` with an address | no `FontFace` | policy |
| `document`, `window.name`, `parent`, `location`, storage, notifications, position | a worker has none | sandbox without an origin |
| `img`, `video`, `audio`, `iframe`, `object`, `embed`, `link` of every kind, `meta`, `base`, `script`, `style`, `template`, `math`, broken-up HTML | not on the list of elements | policy; for `meta refresh`, `frame-src`. For `link` with `dns-prefetch`, `preconnect` or `prerender` there is no second lock: no policy stops them |
| Links and forms, really pressed; `ping`, `download`, `javascript:`, a new window | not on the list; no address on any element | sandbox (no popups, no forms, no top navigation) and `frame-src` |
| `onerror`, `onload`, `onfocus` and the like | not on the list of attributes | policy |
| 37 kinds of addresses in styles: backgrounds, masks, cursors, fonts, `@import`, variables, escaped spellings | the check of the styles | policy |
| The frame opening another page in its place | nothing on the page can | `frame-src`, and a second load removes the frame |

The page also ran once as a kept page of the finished app, with the entries of an invented person, in Chrome and in WebKit. It read an entry and nothing arrived. What it asked of Loore's page beyond its rights was refused: recording or opening an entry without a press or seven seconds after one, an entry of somebody else, an entry it hadn't been given, the to-do list it hadn't named, an address as a place, a made-up request ("publish", "delete"), an entry as the question above a recording, an entry in what it keeps.

## Numbers chosen without evidence

All of them can be changed without touching anything else.

| Number | Where | Why it is there |
|---|---|---|
| A page's code: 60,000 characters; a wish: 6,000; the answer to the person: 1,500; the model's answer: 24,000 tokens | `utils/own_home.py`, `tasks/own_home.py` | bounds of one request |
| What a page keeps: 8,000 characters | both sides | it is a memory for settings, not a second journal |
| A question: 300 characters | both sides | |
| "Being written" counts as interrupted after 15 minutes | `utils/own_home.py` | a deploy can stop the job |
| One drawing: 200,000 characters, 3,000 elements; 200 messages a second; 50 open requests; more than half of each second spent drawing, three seconds in a row | `frame.js` | a page that slows Loore down |
| 4 seconds without an answer: it hangs. 5 seconds without anything to see: it is empty. 15 seconds without a first sign of life: it couldn't be opened | `frame.js`, `OwnHomeFrame.js` | |
| A mark of another tab counts after 30 seconds | `marks.js` | longer than a page may take to open |
| A new page that was on the screen for 5 seconds before it stopped has been looked at, and stays if its repair fails | `OwnHome.js` | |
| Of the last 6 threads a page opened, one with the same question waits | `utils/own_home.py` | a page has a few questions, in two modes |
| 5 seconds after a press, one deed | `frame.js` | time to read an entry before opening it |
| 50 entries at most, 60 reads a minute | `bridge.js` | |
| Six words in a row, or fifteen signs in writing without spaces | `bridge.js` | the length at which words are the person's sentence and not a phrase |

## What isn't closed

- A page can ask for something on the screen that Loore would never ask for, such as a password. It could do nothing with it: what is typed stays on the page. Loore's own bar and the row above the page are outside the frame.
- A page can be ugly, slow to read or wrong. "Loore's Home" is always one press away.
- Very heavy styles can make the page itself jerky. The frame runs in a process of its own in Chrome, and Loore was held up for less than half a second in the worst case tried.
- Name lookups were checked in Chrome only. In WebKit the listener shows that nothing arrives, but its lookups can't be seen without rights on the whole computer.
- Firefox was not tried.
- So far two pages were written by real requests (Claude Opus 5.5, the same wish of an invented person, 3,100 to 3,400 tokens in, 3,500 to 4,000 out, about half a minute each). Both had everything asked for, ran at the first try, and their notes named only what was missing. The first looked louder than Loore: a filled button, headings in capital letters. So the prompt got rules on that. The second followed them, but a reset of its own took the outline off its one large button, and only the word was left to see. The prompt names that mistake now; this last sentence was tried only with a model playing the part, like the other test pages.
- A review account (`utils/review_account.py`) isn't offered a page of its own: no model may write one for it. Whoever reviews the app sees Loore's Home.
- A page that runs and looks wrong isn't noticed by Loore. The person sees it before they keep it, and says what should be different. How often that happens, and how other models do, isn't known.
- What was set on a page not kept yet is lost with "Change something", and what was set on an earlier page is lost with "Use this page".
- After a reload of Voice, "What's on your mind?" stands above the thread that opens with the person's own question.

## The same for other pages of Loore

1. The frame, the vocabulary, the versions, the wish and the look beside each other are written for "a page" and not for Home. `KIND` and the texts name Home; a page's name would become a parameter, and `OwnHome` would get a column for it.
2. Pages that only show things (Artifacts, Log, Craft) need a few more reads: the list of artifacts, one artifact, older pages of the Log, a search. Each is one entry in `bridge.js`, one line in the prompt and one in the question to the person.
3. Voice, Text mode and a thread should not be replaced whole. What a person wants different there is usually around the conversation, so the page would get a place on Loore's screen and not the screen.
4. Account, billing, sharing, the Terms and sign-in stay Loore's for everybody.
5. The phone apps can show the same frame in a web view. What is missing there is the bridge: the apps answer the same requests from their own code.
