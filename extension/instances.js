// Loore Clipper — the Loore addresses the extension may talk to.
//
// The store build asks Chrome for access to loore.org only. The two
// development addresses are optional host permissions: Chrome asks the
// user for them when they pick one in Options, and the extension refuses
// to send anything to an address that is not in this list.
//
// Loaded by the service worker (importScripts) and the options page
// (<script>); also required by extension/test/instances.test.js.
var LooreInstances = (function () {
  var PRODUCTION = 'https://loore.org';
  var LIST = [
    { url: PRODUCTION, label: 'loore.org', optional: false },
    { url: 'https://staging.loore.org', label: 'staging.loore.org', optional: true },
    { url: 'http://localhost:3001', label: 'localhost:3001 (dev)', optional: true },
  ];

  // The known instance for a stored address (a trailing slash is
  // tolerated), or null for anything else.
  function find(baseUrl) {
    var clean = String(baseUrl || '').replace(/\/+$/, '');
    for (var i = 0; i < LIST.length; i++) {
      if (LIST[i].url === clean) return LIST[i];
    }
    return null;
  }

  // The Chrome match pattern that grants access to an instance.
  function originPattern(instance) {
    return instance.url + '/*';
  }

  return { PRODUCTION: PRODUCTION, LIST: LIST, find: find, originPattern: originPattern };
})();
if (typeof module !== 'undefined') module.exports = LooreInstances;
