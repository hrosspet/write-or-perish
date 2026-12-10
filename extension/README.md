# Loore Clipper

A small Chrome extension (Manifest V3) that saves the current tab into your
Loore **references** with one key press and closes the tab. It exists for
the moment when a browser holds far too many tabs and each one deserves a
second-long decision: keep it in Loore, or let it go.

What lands in Loore is a *reference*, not your writing. It is searchable
and quotable in conversations, and it never enters your profile.

## What it captures

- **Articles and pages**: Mozilla Readability extracts the main text, Turndown
  turns it into Markdown (headings, lists, links, code survive; no HTML is
  stored). If you have text selected on the page, it is kept at the top as a
  quote. Title, byline and publish date come along when the page exposes them.
- **Tweets** (`x.com/…/status/…`): text, author, timestamp, quoted tweet,
  link card, photo alt text, expanded links. They are stored as
  `twitter_bookmark` items keyed by tweet id, so a clipped tweet and the same
  tweet arriving through the bookmark sync are one row. When the author's
  account is protected (the lock next to the name), the reference is marked
  not public; when no lock is visible the server settles it overnight
  through X's public embed endpoint rather than guessing.
- **PDFs** opened in Chrome's viewer: the link only, titled from the file
  name (or the PDF's own title when Chrome shows one). The text is not
  extracted.
- Content is capped at 100,000 characters, the same bound as a Loore entry.

## What is sent, and when

Only when you press a shortcut or a popup button, the extension sends one
request to the Loore address chosen in Options (loore.org by default):

- the page's address (the full URL; for a tweet, `https://x.com/i/status/<id>`),
- its title, author and publish date when the page gives them,
- its readable text as Markdown, up to 100,000 characters, with any text you
  had selected on top,
- for a tweet, the lock flag when the author's account is protected,
- the token, as the `Authorization` header.

The recipient is your own Loore account. The extension sends nothing anywhere
else, loads no remote code, runs on no page by itself and keeps no history of
pages. It stores, in this browser, the token, the chosen address, the
username it connected as, and the result of the last press. The Options
page's connection test sends only the token (and receives your username and
your clipped-page count).

Connecting (Connect to Loore, below) sends one more request: the one-time
code Loore's Connect page gave the extension and the extension's own
one-time secret, to `/api/external/clipper/exchange`; the answer is the
token. None of the extension's requests carries the browser's Loore sign-in
(they are made with `credentials: 'omit'`).

## Install from the Chrome Web Store

Not published yet. When it is: install it, click its toolbar button and
press **Connect to Loore**. Loore opens in a new tab; sign in there if you
are not signed in, read what connecting does and press **Connect** (or
**Turn on External references and connect** when they are off). The
extension gets its own token and the popup's buttons turn on. Nothing is
copied or pasted.

Until you connect, the popup says "Not connected yet" and the clip buttons
are off. Pasting a token made on Loore's References page still works: Options,
**Advanced: paste a token instead**.

The clipper works only while **External references** are on in your Loore
account (Account page); connecting turns them on. While they are off, a
press saves nothing: the badge shows `!` and the popup says "External
references are switched off in your Loore account. Turn them on in Account
to save pages." Options' **Test connection** says the same. Loore then does
not index your saved references or read them for its nightly digest; what
you saved stays on your References page. Turned on again, the same token
works.

## Install (unpacked)

If you installed the unpacked copy earlier and then install the store copy, remove the unpacked one first: the store copy has a different extension ID, so it starts with no token (press Connect to Loore again) and cannot take the shortcuts while the unpacked copy holds them.

1. Open `chrome://extensions`, turn on **Developer mode**, click **Load
   unpacked**, and choose this `extension/` folder.
2. Click the extension's toolbar button and press **Connect to Loore**, then
   **Connect** in the Loore tab that opens. To connect to staging.loore.org or
   localhost:3001, pick it in **Options** first and press **Connect to Loore**
   there (Chrome asks for access to that address once).
3. Or, by hand: in Loore open **References**, then **Add from other
   sources**, under **Chrome clipper** click
   **Create token** and copy it (it is shown once); in the extension's
   Options open **Advanced: paste a token instead**, paste it, **Test
   connection**.
4. Optional: change the shortcuts at `chrome://extensions/shortcuts`.

## Use

- `Alt+Shift+L`: clip the current tab and close it.
- `Alt+Shift+K`: clip and keep the tab open.
- `Cmd+W` as usual to discard a tab without clipping.

The toolbar badge shows `✓` (saved or updated), `=` (already saved earlier)
or `!` (failed; open the popup to read why). Pressing twice on the same page
is harmless: the server dedupes by canonical URL or tweet id. If the new
capture has more text than the stored copy (a long post the X bookmark sync
stored truncated, say), the stored text is replaced with the fuller one.

## Security model

- The token is scoped to `external:write`. It can add references to your
  account and replace one saved before with a fuller copy of the same page.
  It cannot read a single entry or the text of a reference; Loore answers it
  with what the extension shows: whether the page was new, your username and
  the number of clipped pages. Revoke it any time on the References page.
- Loore answers the token only while the account has External references
  on. While they are off, every request made with it gets 403 with the code
  `external_references_off` and nothing is stored (`answers.js` holds the
  sentence the extension shows for it).
- An account can save 500 new pages a day through the clipper; saving a page
  again is not counted.
- Only the token's hash is stored server-side.
- Permissions: `activeTab` (read the current tab only at the press, not
  `<all_urls>`), `scripting` (inject the bundled page reader into that tab),
  `storage` (token, address, last result), and host access to
  `https://loore.org/*`.
- staging.loore.org and localhost:3001 are optional host permissions: Chrome
  asks when you pick one in Options. Any other address is refused in code.
- The token lives in `chrome.storage.local` on this machine (not synced).

### Connect to Loore

How the token reaches the extension without copying (`connect.js`,
`background.js`; the server side is `backend/utils/clipper_connect.py`):

1. The extension makes a random secret (the verifier) and keeps it in
   `chrome.storage.session`: memory only, never on disk, not readable by
   the script it runs in Loore's page. It is deleted when the connection
   succeeds, replaced by the next Connect, not used after 15 minutes, and
   gone when the browser closes. Its SHA-256 hash is the challenge (RFC
   7636's S256).
2. It opens `<Loore>/clipper/connect` in a tab. When a page at exactly that
   address of the chosen Loore finishes loading (also after a sign-in in
   the same tab, or in a tab opened from the sign-in email), it runs a small
   script in it with the host permission it already has. The script puts the
   challenge on the page and waits.
3. The signed-in person reads what connecting does and presses Connect. The
   page asks Loore for a one-time code bound to the challenge and posts it
   to its own window; the script passes it to the service worker.
4. The service worker sends the code and the verifier to
   `/api/external/clipper/exchange` and stores the token it gets back. If it
   held a token for the same Loore that an earlier Connect made, Loore
   revokes that one; a token created on the References page and pasted is never
   revoked by Connect.

Why nobody else gets a token this way:

- A web page cannot run a script in Loore's page or read it, and the code is
  never in an address, the history or a log. A cross-site request to the
  connect route carries no sign-in (the cookie is SameSite=Lax) and is not
  allowed by CORS.
- Another extension without access to loore.org cannot read the page either,
  and cannot message this one (no `externally_connectable`, no
  `onMessageExternal`). One that can read loore.org pages could already act
  as the signed-in person; Connect gives it nothing more.
- The code is useless without the verifier: the exchange checks it, the
  first try spends the code, right or wrong, and a code expires after two
  minutes. Only its hash is stored.
- A link to `/clipper/connect` sent to someone carries no challenge (the
  page never reads one from its address), so the page offers nothing to
  press. The page names the account it connects and says to close it if
  you did not just press Connect to Loore.
- Inside a frame the page shows no button.
- Connect needs no new permission: no content script on any site, no
  `tabs`, no `cookies`, no other host.

## Publishing (Chrome Web Store)

`extension/package.sh` builds the upload zip from the committed files (HEAD)
and prints its file list and size. The listing texts, permission
justifications and privacy answers are in `extension/store/listing.md`. Every
upload needs a higher `version` in `manifest.json`. Tests:
`NODE_PATH=frontend/node_modules node --test extension/test/*.test.js`.

## Known limits

- X keeps `t.co` redirects in link hrefs and shows a possibly elided URL as
  text; the clip records the text as shown.
- Pages Chrome forbids scripts on (`chrome://`, the Web Store) cannot be
  captured.
- The `web_clip` author is the byline when Readability finds one, else the
  site's hostname.
