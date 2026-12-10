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
pages. It stores, in this browser, the token, the chosen address and the
result of the last press. The Options page's connection test sends only the
token (and receives your username and your clipped-page count).

## Install from the Chrome Web Store

Not published yet. When it is: install it, open **References** in Loore,
then **Add from other sources** (with external references turned on in your
account settings), create a token under **Chrome clipper**, and paste it in
the extension's Options. Until you do, the
popup says "Not connected to Loore yet" and the buttons are off.

## Install (unpacked)

If you installed the unpacked copy earlier and then install the store copy, remove the unpacked one first: the store copy has a different extension ID, so it starts with no token (paste it again) and cannot take the shortcuts while the unpacked copy holds them.

1. Open `chrome://extensions`, turn on **Developer mode**, click **Load
   unpacked**, and choose this `extension/` folder.
2. In Loore, open **References**, then **Add from other sources**, and
   under **Chrome clipper** click **Create token**. Copy it; it is shown
   once. (The card shows once External references is on in Account.)
3. Click the extension's **Options** (or the puzzle-piece menu), pick the
   Loore instance, paste the token, **Test connection**.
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

## Publishing (Chrome Web Store)

`extension/package.sh` builds the upload zip from the committed files (HEAD)
and prints its file list and size. The listing texts, permission
justifications and privacy answers are in `extension/store/listing.md`. Every
upload needs a higher `version` in `manifest.json`. Tests:
`NODE_PATH=frontend/node_modules node --test extension/test/store.test.js extension/test/turndown-rules.test.js`.

## Known limits

- X keeps `t.co` redirects in link hrefs and shows a possibly elided URL as
  text; the clip records the text as shown.
- Pages Chrome forbids scripts on (`chrome://`, the Web Store) cannot be
  captured.
- The `web_clip` author is the byline when Readability finds one, else the
  site's hostname.
