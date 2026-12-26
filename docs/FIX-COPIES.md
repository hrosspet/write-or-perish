# The person who asked tries the fix

Somebody files an issue from Loore. When a fix is built and reviewed, they hear of it, try it in a private copy of Loore, and say whether it works. The owner sees their word before he decides about the merge. Setting `FIX_REQUESTS_V1`, off by default; while it is off, filing an issue is unchanged and every route below answers 404.

## What people see

### The way

1. **Asking.** Loore proposes the text of an issue, the person presses "Create issue". The issue is filed without a name. The card then links to "What you asked for".
2. **What you asked for** (`/requests`, in the menu only for people who asked for something): each request with one line on where it stands: heard, being built, ready to try, waiting for the release, live, not being built (with the reason).
3. **One line in "While you were away"**, once for each version, when a copy of it can really be made. Shown is read. Nothing reminds the person after that, and not trying has no consequence.
4. **The request's page** (`/requests/<id>`): what was changed, what to look at, and three starts for the copy: a sample person, their own entries, an empty Loore. The one that suits the fix is chosen beforehand (`offer --seed`). With "Your own entries" the page says what goes along, that the version is not approved by the owner yet, and what keeps the entries inside the copy; only then can the button be pressed. Own entries can be chosen only when `FIX_COPIES_OWN_ENTRIES` is on, and only in a browser that keeps them inside the copy (`browserFits`); otherwise the page says why not, and the server refuses them. The setting stays off until somebody who didn't build the copies has tested their walls. In a browser that isn't suited, the other two starts work, and the page asks the person, before and in the copy, to write nothing private into it. A person has one copy at a time: the page names the one that is erased when they make another, also one made for another request. When the service of the copies doesn't answer, the page says that it can't reach the copy and when it ends; "Erase it now" is taken then too. Below stands what happened so far.
5. **The trying page** (`/requests/<id>/try`): a strip of the real Loore, and the copy in a frame inside an amber line. "Not yet" and "It works" are there as soon as the copy has been open, and open a panel beside it; the copy stays usable. While the person records, the other buttons wait until the words are there. A recording that was never sent is offered there again, on the panel of the same request, and not as the draft of an entry or in Voice (`utils/answer_recordings.py`). Once the request takes no answer any more it is there, like every other recording.
6. **Not yet** needs words, written or recorded. They go to the people who build Loore. **It works** may stay without words. The panel shows, word for word, the only thing that appears on GitHub: "The person who asked tried this version and says it works." or "… says it is not right yet." The last sentence there is the person's last word. Both can also be said after the copy is gone: in the open panel, where nothing that was written is lost, and on the request's page. Somebody who was never in a copy of this version can't answer (`fix_copy.entered_at`).
7. **Live**: one line when the fix is released and the server that answers the person runs it.

Every app but the web shows these lines without a link, with a sentence that says what happened (`fix_requests.for_client`), and until "Got it". A copy is the web app, so a fix of a phone app is never offered for trying. Where a fix arrives is decided when the issue is closed: in the next version of the iPhone app only when the issue has the label `ios`, not `web`, and no version of it was offered; else it is live with the server.

### What protects the person

- A request belongs to the account from the moment of filing. Every route looks it up by the signed-in account; another person's request is not found, for an admin too.
- What they write in an answer is encrypted. It is read by the person and by the commands on the server. GitHub gets one of two fixed sentences (`fix_requests.PUBLIC_SENTENCES`), and none on an issue that shows a username, whoever's it is and whoever answers. That is asked when the sentence is written (`fix_requests.post_sentence`), so an older answer that waited is not written there either.
- Their own words on the request's page are read from their entry when the page is shown, not stored again. A deleted entry is gone there too.
- Their own entries go from their browser to their copy. The service of the copies gets neither a name nor an account number.
- The trying page (`pages/TryCopyPage.js`) keeps the version inside its frame: the sandbox allows no windows and no leaving, the document's policy `frame-src FIX_COPIES_FRAME_SRC` is set before the frame exists and lets only copies into it, and the page listens to nothing from the frame. A policy holds for one document, so the page is entered and left by a full page load, and `index.html` must not name any `frame-src` (`utils/framePolicy.js`). A copy gets the microphone only when the version was offered with `--microphone`.
- **No AI means no AI.** A copy is made with a model only when the account allows AI, and only for the company of the person's own model (`ai` and `provider` of `fix_copy`, sent to the service). When the person turns AI off, or chooses a model of another company, their copy is erased at once (`fix_requests.settle_copy`, called when the Account page saves either setting), and it is asked again, from the database, whenever a copy is looked at and before every way in ("enter" and "bring"). The page says why it was erased. A copy that was made without a model may stay: it reaches none.
- A copy with their own entries holds them as they were at that moment. An entry deleted or set to AI usage None in Loore afterwards stays in the copy as it was, until the copy is erased; the page says so beside the choice.
- An erased copy can't be entered from that moment, and is asked for until the service says that nothing is left (`tasks/fix_requests.erase_copy`), also when the person erased it and the service was silent.
- What the door of a copy refused the version, for instance to send words of an entry marked None, is counted by kind and shown to the builder and the owner by `list`, `answers` and `accepted` ("REFUSED IN ITS COPIES").
- "Delete all my content" and an account deletion erase the person's copies at once and delete their requests, answers and rows of copies with the rest.

### States

| state | set by |
|---|---|
| `heard` | filing the issue |
| `building` | `building`; an answer "not yet"; `withdraw`; the issue reopened |
| `ready` | `offer`, after the service of the copies has built the version |
| `accepted` | an answer "it works" |
| `released` | the issue closed as completed (a merge with `Closes #N` does it) |
| `live` | the first visit answered by a server process that is younger than the release |
| `declined` | `close --reason`; the issue closed as not planned |

An issue that was closed as a duplicate, deleted or moved to another repository keeps its request's state: GitHub doesn't say what becomes of it. `list` shows it with the command that settles it (`same-as` or `close`), and the person reads what happened (`fix_request.on_github`).

### The commands

Run on the server. No command prints anything a person wrote in Loore, except the answers they sent.

```
flask fix-requests list [--all]              every request, where it stands, whose it is
flask fix-requests building --issue N
flask fix-requests offer --issue N --commit SHA --reviewed SHA --pull M
      --changed "Two sentences for the person." --look-at "Where to go, what to look at."
      [--seed sample|own|empty] [--why "Why this start."] [--path /todo] [--microphone]
flask fix-requests answers [--all] [--retry] what people said about the newest version
flask fix-requests withdraw --issue N        a mistake was found in the offered version
flask fix-requests same-as --issue N --as M  the person who filed N follows M from now on, and hears
                                             at once when M is live or not being built
flask fix-requests close --issue N --reason "The person reads this."
flask fix-requests accepted                  for the owner: what waits for a merge
flask fix-requests import-old --issue N      an issue filed before the setting was on
```

- `offer` takes the full commit and refuses when the reviewed commit is another one. It has the version built and tells the person only when that worked.
- `accepted` names the pull request and says when it has changed since the version that was tried.
- `answers` shows for each answer what became of its sentence on GitHub. `--retry` writes those GitHub refused. "unclear" means that GitHub didn't say whether it took it: look there, it is not written a second time.
- `--json` (on `list`, `answers`, `accepted`) prints one object a line.
- `import-old` puts an older issue on the list without an account. When the person who filed it next opens Loore, their own session finds the issue's number in their own reply and ties it.

### Settings

`FIX_REQUESTS_V1`; `FIX_COPIES_OWN_ENTRIES` (off: copies start with the sample person or empty, for everybody); `FIX_COPIES_URL` and `FIX_COPIES_SECRET` (the service of the copies, for the server only); `FIX_COPIES_FRAME_SRC` (the addresses of copies, as in a Content-Security-Policy). `GITHUB_TOKEN` and `GITHUB_REPO` as for filing issues; the token writes the fixed sentences.

### Numbers chosen in the code

One copy for a person at a time (also kept by an index, `uq_fix_copy_open`), ten in 24 hours (`COPIES_A_DAY`); 60 seconds for the service to answer that it makes one (`ASKING_SECONDS`); a sentence for GitHub counts as forgotten by its job after 10 minutes (`PENDING_MINUTES`); an answer up to 20,000 characters; an older issue is looked for in the person's replies from seven days before it was filed.
