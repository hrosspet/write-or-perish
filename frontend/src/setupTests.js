// jest-dom adds custom jest matchers for asserting on DOM nodes.
// allows you to do things like:
// expect(element).toHaveTextContent(/react/i)
// learn more: https://github.com/testing-library/jest-dom
import '@testing-library/jest-dom';
import { TextEncoder, TextDecoder } from 'util';

// react-router 7 creates a TextEncoder when its module loads, and uses a
// TextDecoder too. Browsers and Node have both, but the jsdom of
// react-scripts' Jest 27 does not, so the tests take Node's.
if (typeof global.TextEncoder === 'undefined') {
  global.TextEncoder = TextEncoder;
}
if (typeof global.TextDecoder === 'undefined') {
  global.TextDecoder = TextDecoder;
}

// jsdom has no scrolling: its window.scrollTo only prints that it is not
// implemented, and the app calls it on each new page (useStartAtTop). A test
// that looks at the calls sets its own.
window.scrollTo = () => {};
