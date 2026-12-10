# Chrome Web Store listing: Loore Clipper

Texts to paste into the developer dashboard. Each section names the
dashboard field it belongs to. Everything here describes what the code in
`extension/` does at version 0.2.0; if the code changes, change this file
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
- Posts on x.com: the post's text, author, time, a quoted post and links.
- PDFs opened in Chrome: the link and title only.
- Text is capped at 100,000 characters per page.

What is sent, and when
Only when you press a shortcut or button, the extension sends the page's address, title and readable text (and any text you selected) to your Loore account at loore.org. Nothing is sent to anyone else. It does not run on pages by itself, does not watch which pages you visit and keeps no history of them.

What you need
A Loore account (https://loore.org). In Loore, turn on external references in your account settings, open Import, and under "Chrome clipper" create a token. Paste it into the extension's Options. The token can only add references to your account; it cannot read your entries or the saved text. You can revoke it on the Import page at any time.

Saved pages are references in Loore: searchable and quotable in your conversations, kept separate from what you write, and never part of your profile.
```

**Homepage URL:** https://loore.org
**Support URL / email:** `<SUPPORT CONTACT: Peter fills in — a support address or page he is willing to show publicly>`

**Icon:** `extension/icons/128.png` (128x128, present).
**Screenshots:** see `extension/store/screenshots/` and `SCREENSHOTS.md` in that folder.
**Promo tiles / video:** optional; none prepared.

## Privacy practices tab

**Single purpose description:**

```
Save the web page in the current tab as a reference in the user's own Loore account, when the user presses the extension's button or keyboard shortcut.
```

**Permission justifications** (one per permission the manifest declares):

- `activeTab`:
  ```
  The extension reads the page in the current tab only at the moment the user presses its button or shortcut, which is what activeTab grants. It is how the page's text and address reach the user's Loore account. It cannot read any other tab or any page by itself.
  ```
- `scripting`:
  ```
  Used once per press, with the tab activeTab granted: chrome.scripting.executeScript injects the extension's own bundled page reader (Mozilla Readability and Turndown, both included in the package) to extract the page's main text as Markdown. No other use.
  ```
- `storage`:
  ```
  chrome.storage.local keeps, on this device only, the user's Loore access token, the chosen Loore address and the result of the last save, so the popup can show it.
  ```
- Host permission `https://loore.org/*`:
  ```
  The extension sends the saved page to the user's Loore account at https://loore.org/api/external/clip, and checks the connection at /api/external/clip/status, with the user's token. loore.org is the only address it contacts in a normal install.
  ```
- Optional host permissions `https://staging.loore.org/*` and `http://localhost:3001/*`:
  ```
  Optional, requested only if the user picks "staging.loore.org" or "localhost:3001 (dev)" in the extension's Options. They exist so people who test Loore itself can point the extension at a test copy. Chrome asks the user at that moment; a normal user never sees the request.
  ```

**Remote code:**
```
No. All code is in the package, including the two bundled libraries (vendor/Readability.js, vendor/turndown.js, licences in vendor/LICENSES.md). The extension loads no script from any other origin and uses no eval. Its only network request sends the saved page to Loore and receives a JSON answer.
```

**Data usage: which data types are collected.** Tick, because the code sends them to Loore (the developer's server) when the user presses the button:
- Website content (the page's readable text, title, author, date, any selected text)
- Web history (the address of the page that is saved; only for a page the user chose to save)
- Authentication information (the user's Loore token, sent to Loore to authenticate the request)

Do not tick: personally identifiable information, health, financial and payment, personal communications, location, user activity (no clicks, keystrokes or scrolling are recorded). Note for Peter: Chrome's form lists these types with its own wording; if the wording differs from the above, match by meaning. A page the user saves could contain any of these (a web mail page, say); the extension does not look for them or treat them differently, so they are not ticked.

**Certifications** (all three are true of the code and Loore's server):
- Data is not sold to third parties, outside of the approved use cases.
- Data is not used or transferred for purposes unrelated to the item's single purpose.
- Data is not used or transferred to determine creditworthiness or for lending purposes.

Things a reviewer may ask, with the true answer:
- Where does the data go? To the user's own Loore account (loore.org, Google Cloud). It is stored encrypted at rest, searchable in the user's own conversations, and embedded for search by Loore's service provider for embeddings (OpenAI). It is not shown to other users and is not sold or used for advertising. Whether Loore's AI may read the saved pages follows the account's own setting.
- Is anything sent without a press? No. The extension has no content script on any site and no background reading.
- Does a human read it? Loore's operators commit not to decrypt user content except to meet a legal obligation or with the user's permission (Terms, section 4).

**Privacy policy URL:** see "Privacy policy" below. As of this commit Loore has no public privacy-policy page: the Terms and privacy text is a dialog shown after sign-in (`frontend/src/components/TermsModal.js`). Peter needs a public URL before submitting.

## Test instructions tab

The extension needs a Loore account, and a token only exists for an account with external references turned on. Give the reviewer a dedicated test account (never Peter's own):

```
The extension saves the current page to the user's Loore account, so it needs a Loore account.
1. Sign in at https://loore.org with: <TEST ACCOUNT: Peter fills in — a sign-in route a reviewer can use without an email inbox>
2. Account page -> turn on "External references".
3. Import page -> under "Chrome clipper", click "Create token" and copy it.
4. Click the extension's toolbar button -> Options -> paste the token -> "Test connection". It should say "Connected as <username>".
5. Open any article, press Alt+Shift+K (or the toolbar button -> "Clip & keep"). The badge shows a check mark and the popup says "Saved page ...".
6. The page now appears under References in Loore.
```
Peter: Loore sign-in is by email link or Sign in with X; decide which route the reviewer gets, and check the Account setting name above against the live page before pasting.

## Privacy policy

Whether Loore's current text covers the clipper: **no.** The Terms dialog (sections 3 to 6) covers content you write, encryption, third-party services and the AI settings, but says nothing of web pages saved from the browser, the token, or what the extension sends.

Proposed paragraph for the privacy section of the Terms, and for the public page the store links to (a proposal only; the legal pages are Peter's):

> **Chrome clipper.** If you use the Loore Clipper browser extension, then when you press its button or shortcut it sends the page you are on (its address, title and readable text, plus any text you selected) to your Loore account, together with a token you created on the Import page. It does this only when you press, reads no other page and keeps no history of your browsing. A saved page is a reference in your account: stored and encrypted like your other content, shown only to you, and embedded for search by our embeddings provider. It is not sold, not used for advertising, and not used for anything but the clipper's purpose of saving the page for you. The token can only add references to your account and can be revoked on the Import page. Uninstalling the extension stops everything; the references you saved stay in your account until you delete them.

## Updating the listing later

Each new upload needs a higher `version` in `manifest.json` than the last, and goes through review again. If a new version asks for new permissions, existing users are asked to accept them or the extension is disabled, so avoid adding any.
