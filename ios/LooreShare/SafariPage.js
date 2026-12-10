// Safari's side of "Loore" in the share sheet (A.171).
//
// The build writes LoorePage.js into the extension (share-extension.yml,
// the "Safari page reader" script): the Chrome clipper's reader
// (extension/vendor/Readability.js, extension/vendor/turndown.js,
// extension/turndown-rules.js and extension/capture.js, unchanged) inside one
// function scope, so nothing is left on the page, then this file. Safari runs
// it in the page the person is looking at when they choose Loore, so the
// text is the page as they see it: signed in, past a paywall. Nothing is sent
// from here; the extension receives the result and sends it to Loore.
//
// `capture` is capture.js's function: {url, title, content, author,
// posted_at, author_protected?, pdf?} or null.
function loorePreprocessing(capture) {
  // A property list carries strings and booleans; null and undefined are
  // left out.
  function plain(result) {
    var out = {};
    if (!result) return out;
    for (var key in result) {
      if (!Object.prototype.hasOwnProperty.call(result, key)) continue;
      var value = result[key];
      if (typeof value === 'string' || typeof value === 'boolean') out[key] = value;
    }
    return out;
  }

  return {
    run: function (args) {
      var result = null;
      try {
        result = capture();
      } catch (e) {
        result = null;   // the extension saves the link instead
      }
      var out = plain(result);
      // The address of the tab, for the link-only fallback.
      out.pageURL = String(location.href);
      args.completionFunction(out);
    },
    finalize: function () {},
  };
}
