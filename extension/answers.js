// Loore Clipper — the extension's words for a refusal Loore names with a
// code.
//
// While "External references" are off in the person's Loore account,
// Loore answers every request made with the extension's token 403 with
// the code below (backend/utils/api_tokens.py) and saves nothing. The
// popup (after a clip) and Options' "Test connection" show this sentence.
//
// Loaded by the service worker (importScripts) and the options page
// (<script>); also required by extension/test/answers.test.js.
var LooreAnswers = (function () {
  var REFERENCES_OFF_CODE = 'external_references_off';
  var REFERENCES_OFF = 'External references are switched off in your Loore '
    + 'account. Turn them on in Account to save pages.';

  // The sentence for an answer that is not ok (its status and its parsed
  // JSON body), or null when Loore gave no code the extension knows.
  function refusal(status, body) {
    if (status === 403 && body && body.code === REFERENCES_OFF_CODE) return REFERENCES_OFF;
    return null;
  }

  return { REFERENCES_OFF_CODE: REFERENCES_OFF_CODE, REFERENCES_OFF: REFERENCES_OFF, refusal: refusal };
})();
if (typeof module !== 'undefined') module.exports = LooreAnswers;
