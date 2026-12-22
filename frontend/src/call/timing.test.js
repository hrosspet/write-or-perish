import api from '../api';
import { createTiming } from './timing';

jest.mock('../api', () => ({ __esModule: true, default: { post: jest.fn(), get: jest.fn() } }));
const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop

let info;
beforeEach(() => {
  api.post.mockReset().mockResolvedValue({ data: {} });
  api.get.mockReset().mockResolvedValue({ data: { t: Date.now() / 1000 } });
  info = jest.spyOn(console, 'info').mockImplementation(() => {});
});
afterEach(() => { info.mockRestore(); });

const turn = (timing, key, replyId) => {
  timing.start(key, Date.now() - 600);
  timing.answered(key, replyId);
  timing.mark('firstText', replyId);
  timing.mark('firstPart', replyId);
  timing.mark('firstSound', replyId);
};

test('a turn is reported once its first sound is heard, under the names the server knows', async () => {
  const timing = createTiming();
  turn(timing, 'k1', 12);
  timing.mark('firstSound', 12);
  await flush();
  expect(api.post).toHaveBeenCalledTimes(1);
  const [url, body] = api.post.mock.calls[0];
  expect(url).toBe('/voice/timing');
  expect(body.node_id).toBe(12);
  expect(Object.keys(body.marks).sort()).toEqual(
    ['chunk_ready', 'finalize_acked', 'llm_node_known', 'playing', 'rec_stop']);
  expect(body.marks.playing - body.marks.rec_stop).toBeGreaterThanOrEqual(600);
  expect(info).not.toHaveBeenCalled();
  // The clocks are compared once a call.
  const compared = api.get.mock.calls.length;
  turn(timing, 'k2', 14);
  await flush();
  expect(api.get).toHaveBeenCalledTimes(compared);
});

test('a dropped turn is not reported, nor are marks of another reply', async () => {
  const timing = createTiming({ showInConsole: () => true });
  timing.start('k1', Date.now());
  timing.start('k2', Date.now());
  timing.answered('k1', 12);
  timing.mark('firstSound', 12);
  await flush();
  expect(api.post).not.toHaveBeenCalled();
  timing.answered('k2', 14);
  timing.mark('firstSound', 14);
  await flush();
  expect(api.post).toHaveBeenCalledTimes(1);
  // Craft mode sees it: times only.
  expect(info.mock.calls[0][0]).toBe('[call] ms after the last sound');
});
