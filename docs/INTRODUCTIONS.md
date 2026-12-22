# Introductions: the intention market's first side

Status: built behind `INTRODUCTIONS_V1` (off by default), 22 December 2026. Not part of the Beta release.

## What it is

A person who keeps their intentions in Loore can ask Loore to look for somebody whose life meets theirs in a way neither would have thought to look for. Loore shows at most three such people a week, each with the particular thing that could happen between the two, the other person's own public words it rests on, and what may be wrong with the idea. The person writes to them, or does not. Loore contacts nobody.

It is the first side of the intention market (issue 449). A market needs people on both sides, and a new one has nobody. Here the other side exists already: the people of the Community Archive have said in public what they make, look for, are stuck on and have. One Loore user with one intention is enough for a search, and every message sent brings the idea to a person who is not in Loore yet.

## What a match is (Peter, 2026-12-22)

- It joins intentions that complete each other, not people who are alike.
- It is particular enough to act on.
- It is more than "X offers what Y wants".
- It is surprising in a good way: something a search could not find.

## How it works

1. **Lines.** The person's own model reads their profile and intentions and writes 8 to 15 lines: what they are after with what is in the way, and what they have without offering it. The person edits them. Only the lines are used from here on.
2. **Everyone.** The person's model first describes, for every line, lives in other fields that would complete it. With these examples the small model of the same provider reads every person of the pool, 25 at a time, and names one point of contact for each. No similarity search anywhere: it removes the pairs worth finding. Not read: whoever was shown to them before, and the person themselves, known by their X account or by the handle their account was pre-filled from.
3. **Digging.** The person's model takes 24 of them (four drawn at random) with the posts under their facts, lists the facts too private to use, and writes what would happen between the two. An introduction that rests on such a fact is dropped.
4. **Choosing.** One request sees all of them and scores each on five things: would the person want it, would it fall apart with somebody else, is it surprising, is it real within two weeks, does the other person get as much. It rejects ideas that would fit several people, and picks none to three.
5. **Their words.** The posts an introduction rests on are looked up in the archive's current export. A post that is gone takes its fact with it; an introduction with no post left is not shown, and nobody takes its place. The same holds for a fact that a new export or an import took out of the pool while the search ran. One post is looked up before the first request to a model: if the export cannot be read, the search fails there and has cost nothing. The posts are looked up again before a message is drafted and before a page is made, when the archive has a newer export. A server without a copy of the export uses the quotes stored with the pool.

Code: `backend/utils/introductions.py` (requests and what is accepted), `backend/utils/public_people.py` (the pool), `backend/utils/introduction_jobs.py` (who may use it, the jobs, what is stored, the page), `backend/routes/introductions.py`, `backend/tasks/introductions.py`, prompts `backend/prompts/introductions_*.txt` and `public_person_*.txt`.

### Why both the reading and the digging

Blind test, 22 December 2026: one person as the seeker, 240 public accounts, 57 introductions, three judges who did not know the source.

| | surprise (0 to 4) | total (0 to 16) | "yes, introduce us" |
|---|---|---|---|
| September prompt | 1.6 | 8.6 | 43 % |
| digging, picked from 30 people | 2.4 | 10.5 | 43 % |
| digging, a random person | 2.3 | 9.4 | 31 % |

The surprise comes from digging into one person, the wish to meet from picking the right one. The judges agreed with each other (correlation 0.65 to 0.84). They were models; the test with people is still to come.

### Why "would they want it" is asked

A second blind test of the finished process, the same night: the 24 introductions of one search, mixed with 20 of the earlier ones, two new judges.

| | surprise (0 to 4) | total (0 to 16) | "yes, introduce us" |
|---|---|---|---|
| September prompt (same texts as references) | 1.6 | 9.2 to 9.7 | 43 % |
| digging, the best of each group (references) | 2.5 to 2.8 | 11.2 to 12.0 | 48 to 51 % |
| the three chosen, before | 2.3 | 9.5 | 32 % |
| the three chosen, now | 2.7 | 11.5 | 43 % |

Before, the choosing step ranked against the judges (correlation -0.38): it rewarded the specific and the surprising, and an idea nobody would act on can be both. With the fifth question it agrees with them (0.71 on introductions it had not been tuned on), and the writing step now has to move something the person is after and may not leave them a chore. Three introductions and two judges are few: only the answers of people will tell.

## The pool of public people

- One row per person (`PublicPerson`): handle, name, 4 to 20 facts, each with the post it rests on. No profile, no judgement of character.
- Never kept: health, love life, religion, politics, money trouble, other people's names, anything about children. The first request leaves them out; a second request looks only for what slipped through, and judges every fact with the most private words of its post in front of it; a fact or a person not checked does not enter. Measured by two readers: when the second request named only the bad facts, 16 of 500 clearly did not belong there. With an entry for each fact, it was 6 of 400 that nobody had read before (1.5 %): none about illness, children or an address, mostly things that show a religion or a political side indirectly. Those kinds are named in the request since. What still gets through meets the third look, when the introduction is written.
- Left out: minors, organizations and bots, people who say they do not want their posts analysed.
- Anyone can be left out for good, from the page they are sent, without an account. What Loore kept about them is deleted: their facts and name, and for every user the introductions with them. Of the person only the account's id and handle stay, so that no later import brings them back.
- An introduction the user had written to them about (the user's mark, or an answer on the page) is emptied instead: its texts, the posts, the message, the page, the notes. The empty row stays with that user as `left_out`, so that they are not left wondering, and so that the person is not shown to them again. What another user is saving about the person at that moment goes too: the person's row is locked first, then the introductions (`public_people.exclude`).
- That takes effect at once for whoever holds the link, except the sender: when in doubt a person is left out, not kept. The row keeps which introduction's page asked for it. `flask introductions-pool left-out` lists the people left out; `flask introductions-pool include HANDLE` lifts a wrong one: the facts come back with the next import, what was deleted or emptied for a user does not.
- A newer build that finds a minor, or somebody who asks to be left alone, leaves them out for good as well. One that finds too few facts, an organization or a bot empties the row until a later build has enough.
- Built away from the server (`python -m backend.scripts.public_people build`), imported with `flask introductions-pool import FILE`, which then drops the facts whose post the archive's current export no longer holds. The archive's refresh does the same whenever it brings in a new export, so a deleted post is not even read in a search. `flask introductions-pool status` prints counts.

## Privacy

- The journal, the profile and the intentions are read by the person's own provider only, as in every reply. From step 2 on only the lines are used.
- An account with AI usage off cannot use it. No provider is ever switched: the small model is the same provider's.
- The other person sees only what the sender put on the page after reading it in full. The page has a link nobody can guess, is not indexed, and can be taken down.
- Loore does not tell the sender whether the page was opened. It shows an answer only when the other person gives one.
- The scores of step 4 are not shown and not kept.
- The lines, the introductions, the notes, the messages and the answers are encrypted at rest, are in the account's data download, and go with "Delete all my content" and with the account. The pool is public material and is not encrypted.

## Server interface

All under `/api/introductions`, signed in, 404 while the feature is not available to the account.

`GET ""` returns

```
{ "pool": {"people": 228},
  "lines": {"state": "none|drafting|ready|failed", "error": null,
            "lines": [{"side": "after|has", "text": "", "from": "", "on": true}]},
  "search": null | {"id": 1, "state": "queued|reading|writing|choosing|done|failed",
            "people_total": 228, "people_read": 75, "written_total": 24, "written": 6,
            "found": 3, "error": null, "started_at": iso, "finished_at": iso},
  "can_search": true, "next_search_at": null, "refusal": null | {"code": "", "text": ""},
  "introductions": [ {
      "id": 1, "search_id": 1, "position": 1, "state": "new|written|set_aside|left_out", "created_at": iso,
      "title": "", "yours": "", "theirs": "", "event": "", "first": "",
      "gives_you": "", "gives_them": "", "weak": "", "line": {"text": "", "from": ""},
      "person": {"handle": "", "name": "", "url": "https://x.com/…"},
      "posts": [{"text": "", "date": "2026-11-05", "url": "https://x.com/…/status/…"}],
      "message": {"state": "none|drafting|ready|failed", "message": "", "for_them": "", "error": null},
      "page": null | {"url": "https://…/introduction/<token>", "made_at": iso, "name": ""},
      "answer": null | {"kind": "yes|no", "note": "", "at": iso} } ],
  "sender": {"name": "", "username": "", "handle": "" } }
```

After the person asked to be left out an introduction is only `{"id", "search_id", "position", "state": "left_out", "created_at"}`, and every route below that changes it answers 409 (`left_out`).

- `POST /lines/draft` 202. `PUT /lines {"lines": [...]}` returns the `lines` object.
- `POST /search` 202, returns the `search` object; 409 with `{"error", "code"}` while one runs, before `next_search_at`, with no line on, or with an empty pool.
- `PATCH /<id> {"state", "reason", "note"}`: reason one of `not_me`, `not_them`, `know_them`, `too_general`, or null.
- `POST /<id>/message/draft` 202. `PUT /<id>/message {"message", "for_them"}`.
- `POST /<id>/page {"message", "for_them", "name"}` makes or updates the page and returns the introduction. `name` is how the sender is named there: optional, one line, 1 to 80 characters, normalised (NFKC), refused (400) with hidden characters, with "loore" in it, or when it looks like an address or a handle ("@", "://", "www."); without it the page keeps the name it has, and a new page gets the username. `DELETE /<id>/page` takes it down.

Without a session, for the person written to:

- `GET /page/<token>` returns `{"sender": {"name", "username", "handle"}, "title", "message", "for_them", "posts": [...], "answered": null | "yes|no|leave_out"}`, 404 for an unknown or withdrawn token. `sender.name` is the name the page was made with, `sender.username` always the account's name, so that a chosen name never stands alone. Both are stored with the page: a later change of the account's name appears there when the sender updates the page. The `sender` of `GET ""` is the account as it is now.
  The signed-in user who made the page also gets `"own": true`: they hold the link too, and the page shows itself to them without the answers. After `leave_out` every text is empty.
- `POST /page/<token>/answer {"kind": "yes|no|leave_out", "note": ""}` returns the page again. 403 (`own_page`) for the user who made it. An answer is given once: 409 (`answered`) for another one, except that `leave_out` may follow a yes or a no. 429 over the limit for one address (20 in 15 minutes, 100 a day).

An answer marks the introduction as written to. The sender sees a yes or a no, with the note; after `leave_out` the introduction is `left_out`, and the link still shows the confirmation. A link to the same person from another user is a 404 from then on, for reading and for answering.

Pages: `/introductions` (signed in) and `/introduction/<token>` (anyone with the link, `noindex`).

## Limits

One search a week for each account, none for admins (`INTRODUCTIONS_DAYS_BETWEEN`, 7). A person who was once shown to somebody is not shown to them again. The spending limit of the account applies. The week counts from the start of a search that ended, also one that found nobody; a search that failed does not count.

A job whose worker is gone is shown as failed and can be started again: a draft after 15 minutes, a search after 20 minutes without a sign of life or 2 hours in the queue.

## Settings

| setting | default | |
|---|---|---|
| `INTRODUCTIONS_V1` | off | off: every route answers 404, no job runs, no payload names it |
| `INTRODUCTIONS_USER_IDS` | empty | the accounts that have it, besides admins |
| `INTRODUCTIONS_FOR_ALL` | off | every account has it |
| `INTRODUCTIONS_DAYS_BETWEEN` | 7 | days between two searches of one account |

## Not built, waiting for a decision

- Two Loore users introduced to each other. The lines are already the approved records it needs; what is missing is the rule: who may see what, and when a name is revealed.
- Loore proposing a search on its own.
- The phone apps. The page works in a phone's browser.
