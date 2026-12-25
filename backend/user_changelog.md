# Loore — what's new

<!--
This file IS the user-facing changelog (#207). Each `## ` section below is
one announcement, shown in-app to each user until they mark it read.

Authoring rules:
- Newest section at the TOP, right below this comment.
- Heading format: `## YYYY-MM-DD — Title` (the date hides the section from
  users who signed up after it — no backlog for new users).
- Give each section a stable id with an HTML comment on the line above the
  heading: `<!-- id: my-feature -->`. Without one, the slugified title is
  used — renaming the title then re-notifies everyone.
- Write each paragraph as ONE line of text (no hard wrapping) — the UI
  breaks lines to fit the screen.
- Write for users, not developers: what's new, why it matters, how to try
  it. Markdown is fully supported.
- Every link opens in a new tab on the web, and the announcement stays open,
  unread, in the first one. A link to a page of Loore can be a full address
  (`https://loore.org/pricing`, which leads to loore.org from staging too) or
  a path (`/account#model`): with both, the new tab shows the page without
  this window over it.
  A section can be read before new Terms are accepted (A.226); only /vision,
  /pricing and the legal pages show without the Terms dialog then.
- PRs with user-facing changes add a section as part of the PR. Quick
  direct-to-main fixes just don't touch this file. Dark-shipped features
  get their section in the commit that turns them ON, not at merge.
-->

<!-- id: recording-without-a-connection -->
## 2026-12-25 — Keep talking when the connection drops

If the connection drops while you record on the web, or your sign-in ends, the recording goes on. What hasn't reached Loore is kept in your browser and sent once you are back online and signed in, also if you closed the tab in between. When something can't be saved or turned into text, or the text takes longer than usual, Loore tells you at that moment.

<!-- id: changed-after-send -->
## 2026-12-25 — Write on while Loore saves what you sent

You can change your text on the web while Loore is still saving what you sent. The changed text stays in the form as a draft, and Send saves it as a new entry. If Loore can't load an earlier draft, it tells you and tries again. What you write in the meantime is kept beside it.

If the connection drops, you can go on writing, close the form and open it again: your text is still there, and Loore saves it when you are back online. Keep the tab open until then.

<!-- id: send-once -->
## 2026-12-24 — Send is safe to press again

If the connection drops while you send an entry on the web, press Send again: the entry is saved once, with one reply.

<!-- id: beta-opens -->
## 2026-12-22 — Loore enters its Beta

Today Loore enters its Beta. The Alpha was about making reflection reliable and easy to use, so that Loore can help you clarify where you are and what you truly want. The Beta builds on that and takes the next step: helping you make it a reality.

Here is what comes with the Beta, with more to come soon:

- **Glean** lets Loore fetch content from the outside world and show you the few items you actually care about. You dump your current state, as you're used to doing in your reflections, and Loore combines it with your profile and your intentions to pick what is relevant to you. No scrolling through content somebody else wants you to see. There are three sources so far: People (Twitter via the Community Archive), News, and World risks (via Sentinel Monitor).
- **References** is a place for the external pages, posts and files that matter to you, so your reflections can draw on what you have read. The [Loore Clipper](https://chromewebstore.google.com/detail/loore-clipper/bnpodlppgfeghdmoobdnflajleeibgem) for Chrome saves the page you are reading there with one key press.
- **Subscriptions.** Loore has a grander and challenging [vision](https://loore.org/vision#find-your-people), and to get there it needs to be sustainable, so Loore is now becoming a paid product.

As a thank-you for being an early user, please accept an extra month of free use. After it, Loore will ask you to choose one of three [subscription levels](https://loore.org/pricing).

Thank you for helping to shape Loore.

[Sage](https://twitter.com/hrosspet), the creator of Loore

<!-- id: who-can-read-private-entries -->
## 2026-12-24 — Who can read your private entries

The Account page said that only you can read the private entries Loore makes from your public tweets. The right words are that no other user can read them. Loore's operator could technically decrypt your entries; the rule is that nobody reads them, and the [Privacy Policy](/privacy) says so. Who can read them has not changed.

<!-- id: voice-opened-from-another-conversation -->
## 2026-12-24 — iPhone app: Voice stays in its conversation

In the iPhone app's next version, Voice opened from another conversation no longer goes on in the one before.

<!-- id: gpt-6-astra-sol-retired -->
## 2026-11-24 — GPT-6 Astra and GPT-6 Sol are replaced by their 6.2 versions

Loore no longer offers GPT-6 Astra and GPT-6 Sol. Their newer versions take their place: GPT-6.2 Astra, and GPT-6.2 Sol, which is new in Loore. Both are from OpenAI, like the models they replace.

If GPT-6 Astra was your model, Loore now uses GPT-6.2 Astra. If it was GPT-6 Sol, Loore now uses GPT-6.2 Sol. Conversations that ran on either continue on its 6.2 version. You don't need to do anything, and you can pick another model on the [Account page](/account#model).

Neither costs more to run. GPT-6.2 Astra costs 20% less than GPT-6 Astra for what it reads and writes, and 60% less for cached input (the earlier part of a conversation, sent again with each new message). GPT-6.2 Sol costs the same as GPT-6 Sol, and half as much for cached input.

GPT-6 Luna and GPT-5.6 Luna stay as they are.

<!-- id: gpt-6-2-astra -->
## 2026-11-23 — A new model to talk to: GPT-6.2 Astra

GPT-6.2 Astra is now available in Loore — pick it in the [Account page](/account#model)'s model selector. It's OpenAI's newest frontier model.

It's also Loore's new default OpenAI model. If you use OpenAI's models and the model you picked is no longer offered and has no newer version in Loore, Loore now uses GPT-6.2 Astra in its place (until now, GPT-6 Astra).

It costs less to run than GPT-6 Astra: OpenAI charges 20% less for what it reads and writes, and 60% less for cached input (the earlier part of a conversation, sent again with each new message).

<!-- id: archive-search-for-everyone -->
## 2026-09-22 — Loore can now search your archive in every conversation

Loore can now search your own archive by meaning in the middle of a conversation. Ask "have I written about this before?" or "what did we say about this in that earlier thread?" and it pulls the matching entries back in and quotes them — even from a fresh thread that never mentioned them.

<!-- id: claude-opus-5-5 -->
## 2026-09-22 — A new model to talk to: Claude Opus 5.5

Claude Opus 5.5 is now available in Loore — pick it in the [Account page](/account#model)'s model selector.

It's Anthropic's newest model and currently the best model for knowledge work, ahead of Claude Fable 5.1 and GPT-6 Astra. It should communicate more naturally than earlier models: its writing is clearer and easier to follow. On the side, it answers faster than Claude Opus 5 and costs less to run.

Anthropic's announcement: [Introducing Claude Opus 5.5](https://www.anthropic.com/claude-opus-5-5).

<!-- id: claude-opus-5 -->
## 2026-07-24 — A new model to talk to: Claude Opus 5

Claude Opus 5 is now available in Loore — pick it in the [Account page](/account#model)'s model selector.

It's Anthropic's newest model — slightly better than Claude Fable 5, and significantly faster to answer.

Anthropic's announcement: [Introducing Claude Opus 5](https://www.anthropic.com/news/claude-opus-5).

<!-- id: gpt-5-6-sol -->
## 2026-07-14 — A new model to talk to: GPT-5.6 Sol

You can now talk to GPT-5.6 Sol, OpenAI's latest frontier model — pick it in the [Account page](/account#model)'s model selector and see how it compares to Claude Fable 5, the strongest Claude model.

<!-- id: dev-updates-channel -->
## 2026-07-03 — A quiet channel between us

Loore is meant to be an intimate space — a place for your processing, not another app fighting for your attention. This window appears only when there's something genuinely worth knowing, and when there's nothing new, it stays out of your way.

At the same time, a space like this grows best when the people inhabiting it and the people building it can hear each other. So this is a two-way channel:

**From us to you** — announcements like this one: a new feature, an important fix, a new model worth switching to.

**From you to us** — whenever you feel like it:

- **A GitHub issue** for a bug report or an idea for improvement.
- **Feedback** for anything looser — an impression, a frustration, a wish.

You don't need to leave Loore or fill out any forms for either: just say it in Voice or Text mode — "report this as a bug", "send this as feedback", or similar — and Loore will take care of everything.

**And sometimes both directions at once** — occasionally we'll ask a question here. Answering is always optional; Loore can help you draft an answer from your own context, and nothing leaves your account unless you explicitly press Send.
