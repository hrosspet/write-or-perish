# Screenshots

Store requirement (developer.chrome.com/docs/webstore/cws-dashboard-listing):
at least one screenshot, 1280x800 or 640x400 px, up to five. Both files
here are 1280x800.

What they are: the extension's real `popup.html` and `popup.js`, rendered in
headless Chrome at 2x with a stand-in for the `chrome.*` storage calls (so
the two states can be shown without a Loore account), placed over a
screenshot of https://example.com. They are not captures of Chrome's own
toolbar, and no account, token or Loore content appears in them.

- `saved-1280x800.png`: after a save ("Saved page ...").
- `not-connected-1280x800.png`: before the extension is connected (the
  Connect to Loore button; remade for 0.3.0 the same way).

Peter may replace them with real captures from his own browser, taken on a
public page with no account in view:

1. A public article with the popup open after pressing Clip & keep (1280x800).
2. The Options page showing Connect to Loore and the paragraph on what is sent (1280x800).
3. Loore's References page showing one saved public article, with nothing else on screen (1280x800).
