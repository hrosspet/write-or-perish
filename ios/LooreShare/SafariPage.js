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
//
// The page runs in the same JavaScript as this file and may have replaced
// the built-ins the reader uses, so whatever it returns is the page's word.
// The address is checked here against the tab's own (location's properties
// cannot be replaced by a page), with nothing but string indexing and
// comparisons, which a page cannot replace either; the extension checks it
// again against the address Safari itself gives (ShareInputReader), and
// that is the check that counts.
function loorePreprocessing(capture) {
  // X's pages: capture.js writes a tweet's address on x.com whichever of
  // these the tab is on.
  var X_HOSTS = ['x.com', 'twitter.com', 'mobile.x.com', 'mobile.twitter.com'];

  // The host of an http(s) address, by indexing only ('' when none).
  function hostOf(href) {
    if (typeof href !== 'string') return '';
    var n = href.length;
    var start = -1;
    for (var i = 0; i + 2 < n; i++) {
      if (href[i] === ':' && href[i + 1] === '/' && href[i + 2] === '/') {
        start = i + 3;
        break;
      }
    }
    if (start < 0) return '';
    var host = '';
    for (var j = start; j < n; j++) {
      var c = href[j];
      if (c === '/' || c === '?' || c === '#' || c === ':' || c === '@') break;
      host += c;
    }
    return host;
  }

  function withoutWww(host) {
    if (host.length > 4 && host[0] === 'w' && host[1] === 'w' && host[2] === 'w' && host[3] === '.') {
      var rest = '';
      for (var i = 4; i < host.length; i++) rest += host[i];
      return rest;
    }
    return host;
  }

  function isX(host) {
    for (var i = 0; i < X_HOSTS.length; i++) {
      if (host === X_HOSTS[i]) return true;
    }
    return false;
  }

  function sameSite(a, b) {
    if (a === '' || b === '') return false;
    a = withoutWww(a);
    b = withoutWww(b);
    return a === b || (isX(a) && isX(b));
  }

  // Every field is a string or a boolean (a property list carries no null);
  // the extension reads an empty string as absent.
  function text(value) {
    return typeof value === 'string' ? value : '';
  }

  return {
    run: function (args) {
      // The tab's own address, read before anything of the page's runs.
      var realHref = location.href;
      var realHost = location.hostname;
      var result = null;
      try {
        result = capture();
      } catch (e) {
        result = null;   // the extension saves the link instead
      }
      if (!result || typeof result !== 'object') result = {};
      var url = text(result.url);
      var host = hostOf(url);
      var onSite = sameSite(host, realHost);
      // An object literal: its properties are the object's own, whatever
      // the page set up on Object.prototype.
      var out = {
        pageURL: text(realHref),
        url: onSite ? url : '',
        title: text(result.title),
        content: text(result.content),
        author: text(result.author),
        posted_at: text(result.posted_at),
        // A lock seen on an X page only.
        author_protected: onSite && isX(withoutWww(host)) && result.author_protected === true,
      };
      args.completionFunction(out);
    },
    finalize: function () {},
  };
}
