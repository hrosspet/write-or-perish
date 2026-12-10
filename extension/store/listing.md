# Chrome Web Store listing: Loore Clipper

Texts to paste into the developer dashboard. Each section names the
dashboard field it belongs to. Everything here describes what the code in
`extension/` does at version 0.3.1; if the code changes, change this file
in the same commit.

## Store listing tab

**Name** (from the manifest, cannot be edited in the dashboard):
Loore Clipper

**Summary** (from the manifest `description`; the store allows 132
characters, this is 95):
Save the page you are reading to your own Loore account with one key press, then close the tab.

**Category:** Workflow & Planning (alternative: Tools)

**Language:** English

**Detailed description:**

```
Loore Clipper saves the page you are reading into your own Loore account with one key press, and closes the tab if you want it closed.

It is for the moment when a browser holds far too many tabs and each one deserves a second-long decision: keep it in Loore, or let it go.

How it works
- Alt+Shift+L saves the current page and closes the tab.
- Alt+Shift+K saves it and keeps the tab open.
- The toolbar button offers the same two actions.
- Pressing twice on the same page is harmless: Loore recognises a page it already has.

What is saved
- Articles and other pages: the main readable text, as plain Markdown, with the page's title, author and date when the page gives them. If you had text selected, it is kept at the top as a quote.
- Posts on x.com: the post's text, author, time, a quoted post and links, and whether the author's account shows the protected lock (so a protected post stays private).
- PDFs opened in Chrome: the link and title only.
- Text is capped at 100,000 characters per page.

What is sent, and when
Only when you press a shortcut or button, the extension sends the page's address, title, author and date (when the page gives them) and readable text, any text you selected, and for x.com posts the protected-account flag, to your Loore account at loore.org. The Options page's "Test connection" button sends one request to check the token, and connecting the extension sends one request that trades a one-time code for the token. Nothing is sent to anyone else by the extension. It does not run on pages by itself, does not watch which pages you visit and keeps no history of them.

What you need
A Loore account (https://loore.org) with "External references" on: the extension saves pages only while they are on, and connecting it turns them on. Click the extension's button and press "Connect to Loore": Loore opens in a new tab, where you sign in if needed, read what connecting does, and press Connect. The extension then has its own token; nothing is copied. (You can also create a token on Loore's References page and paste it in the extension's Options, under Advanced.) The token can add a page to your account, replace a saved page's text with a longer copy of the same page, and read your username and the number of pages you have clipped. It cannot read your entries or the saved text. You can revoke it on the References page at any time.

Saved pages are references in Loore: searchable and quotable in your conversations, kept separate from what you write, and never part of your profile. Because they are searchable, Loore's AI reads them: your account's AI provider reads the start of each saved page every night to keep a topic digest, and reads in full the pages it finds and quotes in a conversation; an embeddings provider (OpenAI) indexes them for search. If your account's AI setting is None, none of this happens. With External references off, the extension saves nothing, Loore does not index saved pages or read them for the nightly digest, and the pages you saved stay in your account. Nothing is sold or used for advertising.
```

**Homepage URL:** https://loore.org
**Support URL / email:** `<SUPPORT CONTACT: Peter confirms. Proposed default: info@loore.org, the contact already printed publicly in Loore's Terms (section 10, TermsModal.js)>`

**Icon:** `extension/icons/128.png` (128x128, present).
**Screenshots:** see `extension/store/screenshots/` and `SCREENSHOTS.md` in that folder.
**Promo tiles / video:** optional; none prepared.

## Privacy practices tab

**Single purpose description:**

```
Save the web page in the current tab as a reference in the user's own Loore account, when the user presses the extension's button or keyboard shortcut, where the user can search it and use it in conversations with Loore.
```

**Permission justifications** (one per permission the manifest declares):

- `activeTab`:
  ```
  The extension reads the page in the current tab only at the moment the user presses its button or shortcut, which is what activeTab grants. It is how the page's text and address reach the user's Loore account. It cannot read any other tab or any page by itself.
  ```
- `scripting`:
  ```
  Two uses. (1) Once per press, with the tab activeTab granted: chrome.scripting.executeScript injects the extension's own bundled page reader (Mozilla Readability and Turndown, both included in the package) to extract the page's main text as Markdown. (2) When the user connects the extension to their Loore account: on Loore's own connect page (https://loore.org/clipper/connect), in the tab the extension opened for it, a small bundled script passes the page a one-time challenge and receives the one-time code the page gives after the user presses Connect. It runs on no other page. No other use.
  ```
- `storage`:
  ```
  chrome.storage.local keeps, on this device only, the user's Loore access token, the chosen Loore address, the Loore username the extension connected as and the result of the last save, so the popup can show it. While the user connects the extension, chrome.storage.session keeps a one-time secret in memory (never on disk); it is deleted when the connection succeeds, is not used after 15 minutes, and is gone when the browser closes.
  ```
- Host permission `https://loore.org/*`:
  ```
  The extension sends the saved page to the user's Loore account at https://loore.org/api/external/clip, and checks the connection at /api/external/clip/status, with the user's token; the second is sent only when the user presses "Test connection" in Options. To connect without copying a token, it opens Loore's page https://loore.org/clipper/connect, runs its connect script there (see scripting), and trades the one-time code for the token at /api/external/clipper/exchange. loore.org is the only address it contacts in a normal install. Its requests never carry the browser's Loore cookies.
  ```
- Optional host permissions `https://staging.loore.org/*` and `http://localhost:3001/*`:
  ```
  Optional, requested only if the user picks "staging.loore.org" or "localhost:3001 (dev)" in the extension's Options. They exist so people who test Loore itself can point the extension at a test copy. Chrome asks the user at that moment; a normal user never sees the request.
  ```

**Remote code:**
```
No. All code is in the package, including the two bundled libraries (vendor/Readability.js, vendor/turndown.js, licences in vendor/LICENSES.md). The extension loads no script from any other origin and uses no eval. Its only network requests go to the user's Loore address: one that sends the saved page when the user presses a button, one (the Options page's "Test connection" button) that checks the token, and, when the user connects the extension, one that trades a one-time code for the token; each receives a JSON answer. Redirects are refused.
```

**Data usage: which data types are collected.** Tick, because the code sends them to Loore (the developer's server) when the user presses the button:
- Website content (the page's readable text, title, author, date, any selected text, and for x.com posts the protected-account flag)
- Web history (the address of the page that is saved; only for a page the user chose to save)
- Authentication information (the user's Loore token, sent to Loore to authenticate the request; when connecting, a one-time code and a one-time secret, sent once to Loore to obtain the token)

Do not tick: personally identifiable information, health, financial and payment, personal communications, location, user activity (no clicks, keystrokes or scrolling are recorded). Note for Peter: Chrome's form lists these types with its own wording; if the wording differs from the above, match by meaning. A page the user saves could contain any of these (a web mail page, say); the extension does not look for them or treat them differently, so they are not ticked.

**Certifications** (all three are true of the code and Loore's server):
- Data is not sold to third parties, outside of the approved use cases.
- Data is not used or transferred for purposes unrelated to the item's single purpose.
- Data is not used or transferred to determine creditworthiness or for lending purposes.

Things a reviewer may ask, with the true answer (checked against `backend/routes/external.py`, `backend/models.py`, `backend/tasks/external_digest.py` and `backend/tasks/embeddings.py`):
- Where does the data go? To the user's own Loore account (loore.org, hosted on Google Cloud). The saved text is encrypted at rest; the page's address, title and author name are stored unencrypted so the list can be shown. Saved pages are not shown to other users and are not sold or used for advertising.
- Which AI providers see saved pages, and when? The clipper works only while the account has "External references" on: a clipper token can be created, Connect works and Loore answers the token only then. Only if the account's AI setting is not None (with None, no job sends anything to a model or an embeddings service):
  1. Embeddings: while External references are on, the page text is sent to OpenAI's embeddings model (text-embedding-3-small) so it can be searched.
  2. Nightly digest: while External references are on, each saved page's title and the first 280 characters of its text are sent to the AI provider of the account's model (OpenAI, or Anthropic for an account that keeps to Anthropic) to build a topic map of the user's references.
  3. Conversations: while External references are on, the chat model the user picked (Anthropic or OpenAI) can search the saved pages and reads in full the ones it quotes.
  These are the uses that make a saved page searchable and quotable, which the single purpose states.
- What can the token do? Add a page (`POST /api/external/clip`), replace a saved page's text with a longer capture of the same page (same request), and read the username and the count of clipped pages (`GET /api/external/clip/status`). It cannot read entries or the saved text. Loore answers it only while the account has External references on.
- What happens when the user turns External references off? Loore refuses every request made with the token (403, code `external_references_off`) and stores nothing; the popup and Options' "Test connection" show "External references are switched off in your Loore account. Turn them on in Account to save pages." While they are off, saved pages are not indexed and not read for the nightly digest; the pages already saved stay in the account, where the user can read them on the References page. The token is not revoked: turned on again, the clipper, the indexing and the digest work as before.
- How does the extension get the token? The user presses "Connect to Loore" in the extension; it opens https://loore.org/clipper/connect, where the signed-in user reads what connecting does (including the AI providers above) and presses Connect. The page gives the extension a one-time code (valid two minutes, usable once), which the extension sends with a secret only it holds to `POST /api/external/clipper/exchange`; the answer holds the token. The token is never in a web address or on the page. Or the user creates a token on Loore's References page and pastes it in Options.
- Is anything sent without a press? No. The extension has no content script on any site and no background reading. Its Options page sends one request when the user presses "Test connection". Connecting sends one request, after the user has pressed Connect to Loore in the extension and Connect on Loore's page.
- Does a human read it? Loore's operators commit not to decrypt user content except to meet a legal obligation or with the user's permission (Terms, section 4).

**Privacy policy URL:** see "Privacy policy" below. As of this commit Loore has no public privacy-policy page: the Terms and privacy text is a dialog shown after sign-in (`frontend/src/components/TermsModal.js`). Peter needs a public URL before submitting, and the page must also carry Google's Limited Use statement, for example: "The use of information received from Loore Clipper adheres to the Chrome Web Store User Data Policy, including the Limited Use requirements."

## Test instructions tab

The extension needs a Loore account. Give the reviewer a dedicated test account (never Peter's own):

```
The extension saves the current page to the user's Loore account, so it needs a Loore account.
1. Sign in at https://loore.org with: <TEST ACCOUNT: Peter fills in — a sign-in route a reviewer can use without an email inbox>
2. Click the extension's toolbar button -> "Connect to Loore". A loore.org tab opens and names the account. Press "Turn on External references and connect" (or "Connect"). The page says "The Loore Clipper is connected" and the popup's buttons turn on.
3. Open any article, press Alt+Shift+K (or the toolbar button -> "Clip & keep"). The badge shows a check mark and the popup says "Saved page ...".
4. The page now appears under References in Loore, and the extension's token is listed on Loore's References page as "Chrome clipper, connected <date>".
```
Peter: Loore sign-in is by email link or Sign in with X; decide which route the reviewer gets, and check the button names above against the live page before pasting.

## Privacy policy

Whether Loore's current text covers the clipper: **no.** The Terms dialog (sections 3 to 6) covers content you write, encryption, third-party services and the AI settings, but says nothing of web pages saved from the browser, the token, or what the extension sends.

Proposed paragraph for the privacy section of the Terms, and for the public page the store links to (a proposal only; the legal pages are Peter's):

> **Chrome clipper.** If you use the Loore Clipper browser extension, then when you press its button or shortcut it sends the page you are on (its address, title, author and date when the page gives them, its readable text, any text you selected, and for x.com posts whether the author's account is protected) to your Loore account, together with the token Loore gave the extension when you connected it (or one you created on the References page). The extension's Options page also sends one request to check the token when you press "Test connection". It does this only when you press, reads no other page and keeps no history of your browsing. A saved page is a reference in your account, shown only to you. Its text is encrypted at rest; its address, title and author name are stored unencrypted. While External references are on in your account and its AI setting is not None, saved pages are used in these ways: an embeddings provider (OpenAI) indexes the text so it can be searched; each night the title and the first 280 characters of every saved page are sent to the AI provider of your account's model (OpenAI or Anthropic) to keep a topic digest; and in a conversation the chat model you chose (Anthropic or OpenAI) can search your saved pages and reads in full the ones it quotes. With External references off, the extension saves nothing, saved pages are not indexed or read for the digest, and the pages you saved stay in your account. Saved pages are not sold, not used for advertising, and not used for anything else. The token can add a page to your account, replace a saved page's text with a longer copy of the same page, and read your username and the number of pages you have clipped; it can be revoked on the References page. Uninstalling the extension stops everything it does; the references you saved stay in your account until you delete them.
>
> The use of information received from Loore Clipper adheres to the Chrome Web Store User Data Policy, including the Limited Use requirements.

## Updating the listing later

Each new upload needs a higher `version` in `manifest.json` than the last, and goes through review again. If a new version asks for new permissions, existing users are asked to accept them or the extension is disabled, so avoid adding any.
