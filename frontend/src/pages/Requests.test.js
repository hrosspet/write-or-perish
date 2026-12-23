// What the person asked for (FIX_REQUESTS_V1, docs/FIX-COPIES.md, "What
// people see"): the list, one request with a version to try, and the page
// a copy is tried on.
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import { bringToCopy, browserFits, ownSize } from '../utils/bringToCopy';
import RequestPage from './RequestPage';
import RequestsPage from './RequestsPage';
import TryCopyPage from './TryCopyPage';

jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() },
}));
jest.mock('../utils/bringToCopy', () => ({ bringToCopy: jest.fn(), browserFits: jest.fn(), ownSize: jest.fn() }));
let mockUser = { id: 1, default_ai_usage: 'chat' };
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
let mockMic;
jest.mock('../components/StreamingMicButton', () => (props) => {
  mockMic = props;
  return <button type="button" disabled={props.disabled}>Record</button>;
});

const VERSION = {
  id: 7, changed: 'It asks first.', look_at: 'Open Version History.',
  offered_at: '2026-12-21T09:00:00Z', suggested_seed: 'sample',
  suggested_why: 'her list has earlier versions.', needs_microphone: false,
  current: true, tried: false, answers: [],
};
const REQUEST = {
  id: 3, title: 'Revert acts at once', state: 'ready', state_at: '2026-12-21T09:00:00Z',
  asked_at: '2026-12-20T09:00:00Z', reason: null, platform: 'web', tried_before: false,
  words: { text: 'My list was gone.', node_id: 55 }, versions: [VERSION],
  public_sentences: {
    works: 'The person who asked tried this version and says it works.',
    not_yet: 'The person who asked tried this version and says it is not right yet.',
  },
};
const COPY = {
  id: 1, version_id: 7, seed: 'sample', uses_ai: true, state: 'ready', step: null, own: null,
  ai: 'open', ended: null, address: 'http://copy-1.test', until: '2026-12-25T10:00:00Z',
};
let served;
const copies = (copy, more = {}) => ({
  copy, possible: true, room: 2, frame_src: 'http://*.test', provider: 'anthropic', own_entries: true, ...more,
});

beforeEach(() => {
  mockUser = { id: 1, default_ai_usage: 'chat' };
  served = { request: REQUEST, copy: copies(null) };
  api.get.mockReset().mockImplementation((path) => {
    if (path === '/fix-requests') return Promise.resolve({ data: { requests: served.list } });
    if (path.endsWith('/copy')) return Promise.resolve({ data: served.copy });
    return Promise.resolve({ data: { request: served.request } });
  });
  api.post.mockReset().mockImplementation((path) => Promise.resolve({
    data: path.endsWith('/ticket') ? { url: 'http://copy-1.test/__door/enter?ticket=x' }
      : { request: { ...REQUEST, state: 'building' } },
  }));
  api.delete.mockReset().mockResolvedValue({ data: { erased: true } });
  ownSize.mockReset().mockResolvedValue({ entries: 412, no_ai: 5, documents: 23, recordings: 38 });
  browserFits.mockReset().mockReturnValue(true);
  bringToCopy.mockReset().mockResolvedValue({ entries: 412, left_behind: 0, recordings_left: 38 });
  document.querySelectorAll('meta[data-copy-policy]').forEach((m) => m.remove());
  delete window.location;
  window.location = { assign: jest.fn(), href: 'http://localhost/', pathname: '/' };
});

const open = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/requests" element={<RequestsPage />} />
      <Route path="/requests/:id" element={<RequestPage />} />
      <Route path="/requests/:id/try" element={<TryCopyPage />} />
    </Routes>
  </MemoryRouter>,
);

describe('the list', () => {
  test('each state in words, what can be tried first', async () => {
    const row = (id, state, more) => ({ ...REQUEST, id, state, title: `Request ${id}`, ...more });
    served.list = [
      row(1, 'heard'), row(2, 'building', { tried_before: true }),
      row(3, 'accepted'), row(4, 'live'),
      row(5, 'declined', { reason: 'The menu would get longer.' }), row(6, 'ready'),
    ];
    open('/requests');
    const items = await screen.findAllByRole('listitem');
    expect(items[0]).toHaveTextContent('Request 6');
    expect(items[0]).toHaveTextContent('Ready to try.');
    expect(items[1]).toHaveTextContent('Heard. Nobody is building it yet.');
    expect(items[2]).toHaveTextContent('Being built again, with what you said about the last version.');
    expect(items[3]).toHaveTextContent('if Peter, who makes Loore, agrees.');
    expect(items[4]).toHaveTextContent('Live since Dec 21, 2026.');
    expect(items[5]).toHaveTextContent('Not being built. The menu would get longer.');
  });
});

describe('one request', () => {
  test('the suggested start is chosen, and the copy is made of it', async () => {
    open('/requests/3');
    expect(await screen.findByText('It asks first.', { selector: '.asked-part > p' })).toBeInTheDocument();
    expect(screen.getByText('Open Version History.')).toBeInTheDocument();
    expect(screen.getByText('My list was gone.')).toBeInTheDocument();
    expect(await screen.findByLabelText(/A sample person/)).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Make my copy' }));
    await waitFor(() => expect(window.location.assign).toHaveBeenCalledWith('/requests/3/try'));
    expect(api.post).toHaveBeenCalledWith('/fix-requests/3/copy', { version_id: 7, seed: 'sample' });
    // Nothing of the person's own was looked at for it.
    expect(ownSize).not.toHaveBeenCalled();
  });

  test('a copy of the earlier version is no obstacle to one of the new', async () => {
    served.copy = copies({ ...COPY, version_id: 6 });
    open('/requests/3');
    expect(await screen.findByText(/The copy you made of the earlier version is erased when you make this one/))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Make my copy' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      '/fix-requests/3/copy', { version_id: 7, seed: 'sample' }));
  });

  test('after "It works" nothing asks to be tried; it can be opened', async () => {
    const said = { answer: 'works', text: '', created_at: '2026-12-22T09:00:00Z' };
    served.request = { ...REQUEST, state: 'accepted', versions: [{ ...VERSION, tried: true, answers: [said] }] };
    open('/requests/3');
    const again = await screen.findByRole('button', { name: 'Try it again' });
    expect(screen.queryByRole('radio')).toBeNull();
    fireEvent.click(again);
    expect(screen.getByRole('button', { name: 'Make my copy' })).toBeInTheDocument();
  });

  test('after the copy is gone, somebody who tried it can still say so', async () => {
    window.scrollTo = jest.fn();
    served.request = { ...REQUEST, versions: [{ ...VERSION, tried: true }] };
    open('/requests/3');
    fireEvent.click(await screen.findByRole('button', { name: 'It works' }));
    expect(screen.getByText(/The person who asked tried this version and says it works/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Send “It works”' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      '/fix-requests/3/answer', { version_id: 7, answer: 'works', text: '' }));
  });

  test('own entries are not offered while the server keeps them out, with the reason', async () => {
    served.copy = copies(null, { own_entries: false });
    served.request = { ...REQUEST, versions: [{ ...VERSION, suggested_seed: 'own', suggested_why: 'it is your own list.' }] };
    open('/requests/3');
    expect(await screen.findByLabelText(/Your own entries/)).toBeDisabled();
    expect(screen.getByText(/somebody who didn't build it has to test that/)).toBeInTheDocument();
    expect(screen.queryByText(/passed a second check, but/)).toBeNull();
    expect(screen.queryByText(/Suits this one/)).toBeNull();
    expect(screen.getByLabelText(/A sample person/)).toBeChecked();
    expect(ownSize).not.toHaveBeenCalled();
  });

  test("own entries are not offered in a browser that can't hold them, with the reason", async () => {
    browserFits.mockReturnValue(false);
    served.request = { ...REQUEST, versions: [{ ...VERSION, suggested_seed: 'own' }] };
    open('/requests/3');
    expect(await screen.findByLabelText(/Your own entries/)).toBeDisabled();
    expect(screen.getByText(/open this page in Chrome or Edge, version 159 or newer/)).toBeInTheDocument();
    expect(screen.getByLabelText(/A sample person/)).toBeChecked();
    expect(ownSize).not.toHaveBeenCalled();
  });

  test("a copy with own entries is not opened in such a browser", async () => {
    browserFits.mockReturnValue(false);
    served.copy = copies({ ...COPY, seed: 'own', own: 'waiting' });
    open('/requests/3/try');
    expect(await screen.findByText(/This browser can't open your copy/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    expect(bringToCopy).not.toHaveBeenCalled();
  });

  test('a copy made for another request is named before it is replaced', async () => {
    served.copy = copies(null, { other: { request_id: 9, title: 'Longer pauses' } });
    open('/requests/3');
    expect(await screen.findByRole('link', { name: 'Longer pauses' })).toHaveAttribute('href', '/requests/9');
    expect(screen.getByText(/You can have one copy at a time/)).toHaveTextContent('is erased when you make this one');
  });

  test('own entries: what goes along and what protects it, before the yes', async () => {
    let arrive;
    ownSize.mockReturnValue(new Promise((resolve) => { arrive = resolve; }));
    open('/requests/3');
    fireEvent.click(await screen.findByLabelText(/Your own entries/));
    const button = screen.getByRole('button', { name: 'Make my copy with my entries' });
    expect(button).toBeDisabled();
    await act(async () => arrive({ entries: 412, no_ai: 5, documents: 23, recordings: 38 }));
    const what = screen.getByRole('list', { name: 'What goes into the copy' });
    expect(what).toHaveTextContent('412 entries');
    expect(what).toHaveTextContent('5 entries are marked AI usage None');
    expect(what).toHaveTextContent('Your 38 recordings');
    expect(screen.getByText(/Peter, who makes Loore, has not approved it yet/))
      .toHaveTextContent('no connection to anything but Anthropic');
    expect(button).toBeEnabled();
  });

  test('before own entries are chosen: they stay in the copy as they are now', async () => {
    open('/requests/3');
    const own = await screen.findByLabelText(/Your own entries/);
    expect(own).not.toBeChecked();
    expect(screen.getByText(/as it is at this moment/)).toHaveTextContent(
      'an entry you delete or set to AI usage None stays in it as it was, until the copy is erased');
    expect(screen.getByText(/has not approved it yet/)).toBeInTheDocument();
    expect(ownSize).not.toHaveBeenCalled();
  });

  test('a copy erased by a setting is said, with what a new one would be', async () => {
    served.copy = copies(null, { erased_because: 'ai_off' });
    open('/requests/3');
    expect(await screen.findByText(
      "Your copy was erased because you turned AI off. You can make a new one; it won't use AI.",
    )).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Make my copy' })).toBeEnabled();
  });

  test('a refusal stays on the page, in the words of the server', async () => {
    api.post.mockRejectedValue({ response: { data: { error: 'All places are taken.', code: 'full' } } });
    open('/requests/3');
    fireEvent.click(await screen.findByRole('button', { name: 'Make my copy' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('All places are taken.');
    expect(window.location.assign).not.toHaveBeenCalled();
  });

  test('no service, no button', async () => {
    served.copy = copies(null, { possible: false });
    open('/requests/3');
    expect(await screen.findByText(/Copies can't be made at the moment/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });

  test('after "not yet" nothing is offered, and the open copy can be erased', async () => {
    served.request = {
      ...REQUEST, state: 'building', tried_before: true,
      versions: [{ ...VERSION, answers: [{ answer: 'not_yet', text: 'Which version?', created_at: '2026-12-21T10:00:00Z' }] }],
    };
    served.copy = copies(COPY);
    open('/requests/3');
    expect(await screen.findByText('Which version?')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Erase it now' }));
    served.copy = copies(null);
    await waitFor(() => expect(screen.queryByText('Your copy')).toBeNull());
    // The browser forgets what it kept for it.
    expect(screen.getByTestId('forget')).toHaveAttribute('src', 'http://copy-1.test');
    expect(screen.queryByText('Try it')).toBeNull();
  });
});

describe('trying', () => {
  const frame = () => screen.findByTitle('Your copy of Loore');

  test('the copy opens in a frame that can go nowhere else', async () => {
    served.copy = copies(COPY);
    open('/requests/3/try');
    const copy = await frame();
    expect(copy).toHaveAttribute('src', 'http://copy-1.test/__door/enter?ticket=x');
    expect(copy.getAttribute('sandbox')).toBe('allow-scripts allow-same-origin allow-forms allow-modals');
    expect(copy.getAttribute('allow')).not.toContain('microphone');
    expect(copy).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(document.querySelector('meta[data-copy-policy]').content).toBe('frame-src http://*.test');
    expect(bringToCopy).not.toHaveBeenCalled();
  });

  test('own entries go in before it opens; a break erases what arrived', async () => {
    served.copy = copies({ ...COPY, seed: 'own', own: 'waiting' });
    bringToCopy.mockRejectedValue(Object.assign(new Error('x'), { code: 'network' }));
    open('/requests/3/try');
    expect(await screen.findByText('Your entries did not arrive')).toBeInTheDocument();
    expect(screen.getByText(/The connection broke off/)).toBeInTheDocument();
    expect(api.delete).toHaveBeenCalledWith('/fix-requests/3/copy');
    expect(screen.queryByTitle('Your copy of Loore')).toBeNull();
  });

  test('older entries that stayed out are said', async () => {
    served.copy = copies({ ...COPY, seed: 'own', own: 'waiting' });
    bringToCopy.mockResolvedValue({ entries: 9000, left_behind: 1240, recordings_left: 0 });
    open('/requests/3/try');
    await frame();
    expect(screen.getByText(/1,240 older entries stayed out/)).toBeInTheDocument();
  });

  test('"Not yet" needs words, shows what GitHub gets, and is sent once', async () => {
    served.copy = copies(COPY);
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'Not yet' }));
    const send = screen.getByRole('button', { name: 'Send “Not yet”' });
    expect(send).toBeDisabled();
    expect(screen.getByText(REQUEST.public_sentences.not_yet)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('What is wrong'), { target: { value: 'Which version?' } });
    fireEvent.click(send);
    expect(await screen.findByText('Loore tells you when there is a new version.')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/fix-requests/3/answer', {
      version_id: 7, answer: 'not_yet', text: 'Which version?',
    });
    // The copy stays.
    expect(screen.getByTitle('Your copy of Loore')).toBeInTheDocument();
  });

  test('what was said is added to what was written, and the recording goes', async () => {
    served.copy = copies(COPY);
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'Not yet' }));
    const field = screen.getByLabelText('What is wrong');
    fireEvent.change(field, { target: { value: 'Two things.' } });
    act(() => mockMic.onRecordingStart());
    act(() => mockMic.onTranscriptUpdate('It asks'));
    act(() => mockMic.onComplete({ content: 'It asks the wrong thing.', sessionId: 's1' }));
    expect(field).toHaveValue('Two things.\n\nIt asks the wrong thing.');
    fireEvent.click(screen.getByRole('button', { name: 'Send “Not yet”' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/drafts/streaming/s1/discard'));
  });

  test('AI usage None: no recording, writing goes on', async () => {
    mockUser = { id: 1, default_ai_usage: 'none' };
    served.copy = copies(COPY);
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'Not yet' }));
    expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
  });

  test('"It works" may stay without words, and Peter still decides', async () => {
    served.copy = copies(COPY);
    api.post.mockImplementation((path) => Promise.resolve({
      data: path.endsWith('/ticket') ? { url: 'http://copy-1.test/x' }
        : { request: { ...REQUEST, state: 'accepted' } },
    }));
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'It works' }));
    fireEvent.click(screen.getByRole('button', { name: 'Send “It works”' }));
    expect(await screen.findByText(/if Peter, who makes Loore, agrees/)).toBeInTheDocument();
  });

  test('a copy that ended says how, and its frame is gone', async () => {
    served.copy = copies({ ...COPY, state: 'gone', ended: 'lost' });
    open('/requests/3/try');
    expect(await screen.findByText(/was restarted/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Not yet' })).toBeNull();
    fireEvent.click(within(screen.getByRole('status')).getByRole('button'));
    expect(window.location.assign).toHaveBeenCalledWith('/requests/3');
  });

  test('a setting changed in another tab ends the copy as soon as the page is seen', async () => {
    served.copy = copies(COPY);
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'Not yet' }));
    fireEvent.change(screen.getByLabelText('What is wrong'), { target: { value: 'It asks twice.' } });
    served.copy = copies(null, { erased_because: 'provider' });
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(await screen.findByText(/you changed to a model of another company/)).toBeInTheDocument();
    expect(screen.queryByTitle('Your copy of Loore')).toBeNull();
    // What was being written about it stays, and can be sent.
    expect(screen.getByLabelText('What is wrong')).toHaveValue('It asks twice.');
    expect(screen.getByRole('button', { name: 'Send “Not yet”' })).toBeEnabled();
  });

  test('an open copy stays open when Loore does not answer for a moment', async () => {
    served.copy = copies(COPY);
    open('/requests/3/try');
    await frame();
    api.get.mockRejectedValue(new Error('Network Error'));
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(screen.getByTitle('Your copy of Loore')).toBeInTheDocument();
  });

  test('a way in refused because of a setting says why', async () => {
    served.copy = copies(COPY);
    api.post.mockRejectedValue({ response: { status: 410, data: { code: 'gone', erased_because: 'ai_off' } } });
    open('/requests/3/try');
    expect(await screen.findByText(/because you turned AI off/)).toBeInTheDocument();
  });

  test('a copy without a model says so', async () => {
    served.copy = copies({ ...COPY, uses_ai: false });
    open('/requests/3/try');
    await frame();
    expect(screen.getByText(/so no model answers in it/)).toBeInTheDocument();
  });

  test('erasing says so only when it is done', async () => {
    served.copy = copies(COPY);
    api.delete.mockResolvedValue({ data: { erased: false } });
    open('/requests/3/try');
    await frame();
    fireEvent.click(screen.getByRole('button', { name: 'More' }));
    fireEvent.click(screen.getByRole('button', { name: 'Erase it now' }));
    expect(await screen.findByText('It is being erased')).toBeInTheDocument();
    expect(screen.queryByTestId('forget')).toBeNull();
    expect(screen.queryByTitle('Your copy of Loore')).toBeNull();
  });
});
