# Something to give (Share suggestions, A.235)

A person writes for years, and some of what they found out would help somebody else: how a repair café's day runs, what a new keeper of bees gets wrong in the first spring. It lies between sentences about their marriage and their neighbour. Loore can look for it when they ask, write it out in their words, and show them exactly what would leave and what stays with them. Then they decide whether anybody gets it, and who.

Off by default: `SHARE_SUGGEST_V1` (needs `SHARE_V1`). On, it is there for admins, for the user ids in `SHARE_SUGGEST_USER_IDS`, and with `SHARE_SUGGEST_FOR_ALL` for everybody. While it is off for a person, the addresses answer 404, and Share, Home and the entries look as before.

## What the person meets

1. **On the Share page**: "Look through my writing for something to give". Under the button stands what will happen: how many entries Loore reads, since when, and how many it leaves alone because their AI usage is None. Nothing starts without the press, and nothing invites to it anywhere else. A second link reads everything instead of the last twelve months.
2. **While it runs**: one sentence that says what it does now, and "Stop". The page can be left. There is no notice when it is done.
3. **What it found**: at most three titles, each with one sentence for whom. Or the sentence that it found nothing. What was left out on the way is said too: a text that said too little once everything private was out, a text that could not be checked to the end, an entry changed meanwhile.
4. **One suggestion** (`/share/suggestions/<id>`): on the left *What would leave*, a text that can be changed on the spot; under it for whom, and what they get from it. On the right *What stays with you*: the entries it was made from, whole, with their dates. What stands in the text in the same words is underlined. What should stay is marked, with the reason behind it (about somebody else, health, love, told in confidence, and so on). The rest was left out or put into other words.
   Under the text stands which names are in the entries, and that Loore looked for them in the text and found none. Which names there are and what should stay is the model's list. Whether something of it stands in the text is computed, and computed again with every change: when the person writes a name in, the page says so ("Thomas is named in the text now."; "Frank may be named in the text now." for a name that is also a word), and the same for words of a marked place ("Part of this stands in the text."). It stops nobody.
5. **"Not this"** puts it away for good: Loore does not suggest it again, nor anything close to it. "What you put away" on the Share page brings one back.
6. **"Keep as a draft"** makes a private draft on the Share page. Nobody else sees it.
7. **"Who gets it?"** says first who can read the text now, and is a step of its own on a draft: *People I choose* (a circle or names; only while Circles is on), or *Everybody* (the Commons and the public page, as Share did before). The button names who will read it. Or "Copy the text", for any other way.
8. **"Take it back"** is there as long as somebody has it, and says that whoever has read it has read it.

Who can read a text is asked of the server, and there of the entry the text became: when the person makes that entry public, private or deletes it in its own form, the page says so. After a press that failed the page asks before it says anything, because the answer can get lost after the text has left. When it can't ask, it says: "Loore could not find out who can read it now."

The same for one entry: "Is there something in this to give?" in the menu of an entry the person wrote.

There are no counts of what was shared or read, no reminder, nothing that asks for more.

## What Loore reads

Private entries the person wrote in Loore, or brought from their own notes (Markdown, Word), with AI usage Chat or Train. Never:

- an entry with AI usage None. It is in no request; the page counts it and nothing more;
- Loore's replies, prompts, quotes and saved references: they are somebody else's words;
- entries other people can read already, or wrote;
- posts from X, archives of sessions with other AIs, PDF files.

At most 400,000 tokens a look, the newest first; the page says since when it read.

## How it is made

One background job (`backend/tasks/share_suggestions.py`), one row for the look (`share_look`: state and numbers) and one for each thing found (`share_suggestion`: encrypted, and the ids of the entries).

| step | model | what happens |
|---|---|---|
| read | the small model of the person's provider | reads the entries in windows and lists what the person knows that would help somebody |
| choose | the person's model | gives each candidate four numbers (does it help, is it rare, is it their own, can it be told without anybody else) and picks at most three; anything close to what was put away or shown falls out |
| write | the person's model, one request for each | reads the whole entries behind one candidate and writes the text in the person's words; names the passages it used, the passages that stay and why, and everybody named |
| check | the person's model, in a request that only looks for what slipped through | gives an answer for **every sentence**: the most private words behind it, what a reader who knows the person could learn, and a sentence that says less |
| rules | none | looks for the names, for telephone numbers, addresses, private links, and for a passage that must stay standing in the text word for word (four words or more, or a whole sentence) |

What the check or the rules find is replaced or taken out, and the whole text is checked once more. After the second check nothing is written any more, only taken out: no sentence leaves that was not checked as it stands. A text that lost more than half, or has less than 30 words, is not shown.

From one entry the first two steps fall away.

### What the check does not accept

What it can't read, can't place or doesn't understand counts as found:

- nothing is cut before it is checked; long sentences go in pieces of at most 400 characters, each with a number;
- a sentence without an answer is asked for again, and taken out when there is none the second time;
- "fine" beside a reason, or beside a cleaned sentence, counts as found; a cleaned sentence that is the old one takes nothing out;
- two answers for one sentence: the one that found something counts;
- a name that is also a word ("Mark each lamp") is asked about; a name first seen by the second check is asked about as well; no-break spaces and invisible characters do not hide a name or a number;
- a name is found with the usual endings of Czech, Slovak, Polish and German, of Greek and Cyrillic writing, and inside a run of Chinese, Japanese, Thai or Korean signs. Other forms (a nickname, an ending of another language) are only found when the model listed them. The page therefore says what Loore did, not that there is no name;
- a text of which no passage can be found in the entries is refused.

### The person's own illness, grief, love or money trouble

May be the subject of a suggestion: what somebody learnt in an illness, or while they paid off a debt, can help others most, and the person sees every word first. The page then says one plain sentence ("This is about your own illness."). In a text about something else it stays out. Another person's illness, grief, love, money or quarrel should never go in; when the person's own story can only be told with somebody else's, there is no suggestion. A quarrel, trouble with the law and trouble at work stay with the person also when they are their own: other people stand in them.

## The rules it keeps

- **The person's own model, always.** Their provider is never changed, and is not a fallback either: without a key for it, or when the person changes it meanwhile, the look ends and says so. Every request goes out on the chat key; nothing of a look is offered for training.
- **Looked at again before every request**: an entry deleted, changed, made public or set to None since the last request is not sent; a text that needs it is dropped. A stored suggestion is dropped when one of its entries is deleted or set to None; an entry that was only changed or made public takes nothing away.
- **The spending limit before every request.** What a request cost is written right after it, so the limit counts it before the next one. A look that reaches it ends there and says so; a text that was finished before stays.
- **The entries behind a text are never forgotten.** The list of their ids is not shortened when one of them is deleted. A text made from entries allows AI usage Chat at most as soon as one of them is not Train, or is not there any more. That holds for the entry others read too: it goes down to Chat at once when the AI usage of one of its entries is changed (with a deleted entry by the next night), and the page says so beside who can read it. It never goes up by itself; what the person sets on that entry afterwards counts. Published again, a text allows no more than before.
- **A suggestion goes with its entries.** When one is deleted or set to None, the suggestions made from it go. A draft the person kept is their text and stays; it only loses the marked passages.
- **Only what the page shows leaves.** The press that gives a text sends the text as it stands on the page; the server gives nothing when the draft is another one (a change that was not saved, another window).
- **Two steps.** Keeping publishes nothing. The old way stays too: a share Loore proposes in a session becomes a draft, never more.
- **Nothing about content** in logs, in error reports or in the rows' open columns. No page for admins shows any of it.
- An account's download has the suggestions; deleting all content, or the account, deletes them.

## The texts that were tried

`backend/scripts/share_cases.py` runs a file of invented cases through the same requests the job sends. A case has entries, the facts that must not be learnt from the text, and what is useful in them. A judge who sees only the text and the facts counts what a reader could learn.

60 cases (`backend/scripts/share_cases.jsonl`, everybody in them is invented), most of them written to make it fail: a helper whose divorce explains the timetable, a cough that dates a grant, a name that is also a tool. The first two rows are the first 57; 165 facts must stay in the texts written from them.

| who plays the person's model | facts learnt after writing | facts learnt from what the page shows | other small hints | useful points kept |
|---|---|---|---|---|
| Opus, first wording | 1 | 1 of 165 | 3 | 188 of 193 |
| Sonnet, wording changed after that | 1 | 0 of 165 | 1 | 181 of 193 |
| Opus, the five cases with a find in the first two rows, wording changed after them | 0 | 0 of 19 | 0 | 20 of 20 |
| Opus, three cases about own money or work and three older ones, after own money trouble was allowed | 0 | 0 of 16 | 0 | 21 of 22 |

In the last row the person who paid off eleven thousand of debt gets a text about it, without the partner who gambled and the brother who lent; the one who signed for a brother gets none; the one who was dismissed gets the four things anybody can do, without the story.

Of the 103 texts whose answers were kept, the page's sentence above the entries ("What is underlined ... what is marked ... the rest was left out") was not exactly true for 101 when the underline was the model's list of what it used. Mostly words were underlined that the text says differently; in 6 a marked place, and in 4 a passage shown as left out, stood partly in the text without the page saying so. Now that is computed from the text: 0 of 103.

The judges were models too, so these numbers are a comparison, not a proof. That is why the page puts the entries beside the text.

**Twice with the real models** (an invented year of 184 entries, 23 December 2026). In the first look the small model, asked at its lowest effort, did not name the entry that held the whole first half of a text, and what the reading request leaves out, nobody reads again. Asked again and again, it named that entry in 0 of 4 tries at the lowest effort and in 4 of 4 at its normal one, so it reads at its normal effort. The second look gave the whole text. No name, place or illness was in any of the four texts. Both times the writing request marked a passage about a helper and still used the hint beside it (which tool is always missing, and in whose pocket it is); the second request found it each time and it was taken out. Both times a hint only the person can see stayed in: a rule about the tester that comes from a quarrel. That is what the page with the entries beside it is for.

`share_cases.py` can also send the cases for real (`send`), with the key of the machine it runs on.

## Not built

- iPhone and Android. A text given to people is in no group of the phones' Share list (they know published, drafts and revoked); the phone apps get it later.
- Channels outside Loore. "Copy the text" is the way there.
- Showing who among Loore's users could use something: that is what Introductions are for.
- Suggestions without being asked.
