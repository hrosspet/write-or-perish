// The frame around a person's page: what happens to a page while nobody sees it decides nothing (docs/OWN-HOME.md, "When a
// page doesn't run"). The frame's own document is not part of this test.
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { frameDocument, loadFonts, loadProgram } from './frameDoc';
import OwnHomeFrame from './OwnHomeFrame';

jest.mock('../contexts/ThemeContext', () => ({ useTheme: () => ({ theme: 'dark' }) }));
jest.mock('./frameDoc', () => ({
  SANDBOX: 'allow-scripts', newNonce: () => 'n', currentLook: () => ({}), frameDocument: jest.fn(), loadFonts: jest.fn(), loadProgram: jest.fn(),
}));

let shown;
let sizes;
let channels;
const rects = HTMLElement.prototype.getClientRects;

beforeEach(() => {
  shown = true;
  sizes = [];
  channels = [];
  HTMLElement.prototype.getClientRects = () => (shown ? [{}] : []);
  window.ResizeObserver = class {
    constructor(fn) { this.fn = fn; }

    observe() { sizes.push(this.fn); }

    disconnect() { sizes = sizes.filter((fn) => fn !== this.fn); }
  };
  window.MessageChannel = class {
    constructor() {
      this.port1 = { postMessage: jest.fn(), close: jest.fn() };
      this.port2 = {};
      channels.push(this.port1);
    }
  };
  loadProgram.mockResolvedValue('PROGRAM');
  frameDocument.mockReturnValue('<p>frame</p>');
  loadFonts.mockResolvedValue([]);
});
afterEach(() => { HTMLElement.prototype.getClientRects = rects; });

const open = async () => {
  const does = { onStopped: jest.fn(), onSeen: jest.fn(), onOpen: jest.fn() };
  render(<OwnHomeFrame title="A page" page={{ css: '', js: '' }} answer={jest.fn()} {...does} />);
  await act(async () => {});
  return does;
};
// The frame's document has loaded (jsdom does that itself), for the nth time it is opened.
const loaded = async (nth = 1) => {
  await waitFor(() => expect(channels).toHaveLength(nth));
  return channels[nth - 1];
};
const says = async (port, data) => { await act(async () => { port.onmessage({ data }); }); };
const comesBack = async () => { shown = true; await act(async () => { sizes.forEach((fn) => fn()); }); };

test('a page that stops on the screen has stopped', async () => {
  const does = await open();
  await says(await loaded(), { t: 'stopped', kind: 'error', line: 3 });
  expect(does.onStopped).toHaveBeenCalledWith('error', 3);
  expect(screen.queryByTitle('A page')).toBeNull();
});

test.each(['empty', 'hang', 'busy', 'big', 'error'])(
  'a page that stops (%s) while nobody sees it is opened again once it is on the screen', async (kind) => {
    const does = await open();
    const port = await loaded();
    shown = false;
    await says(port, { t: 'stopped', kind, line: 0 });
    expect(does.onStopped).not.toHaveBeenCalled();
    expect(screen.queryByTitle('A page')).toBeNull();
    await comesBack();
    expect(screen.getByTitle('A page')).toBeInTheDocument();
    await says(await loaded(2), { t: 'stopped', kind, line: 0 });
    expect(does.onStopped).toHaveBeenCalledTimes(1);
  });

test('a page in a tab behind another one is opened when the person comes to it', async () => {
  let hidden = true;
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
  const does = await open();
  expect(screen.queryByTitle('A page')).toBeNull();
  expect(does.onOpen).not.toHaveBeenCalled();
  hidden = false;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(screen.getByTitle('A page')).toBeInTheDocument();
  expect(does.onOpen).toHaveBeenCalledTimes(1);
  delete document.hidden;
});

test('a page that leads the frame elsewhere is gone at once, seen or not', async () => {
  const does = await open();
  await loaded();
  shown = false;
  await act(async () => { fireEvent.load(screen.getByTitle('A page')); });
  expect(does.onStopped).toHaveBeenCalledWith('left', 0);
});
