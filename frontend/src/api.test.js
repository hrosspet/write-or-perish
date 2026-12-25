// What goes with every request (api.js).
import api from './api';

const headersOf = async (path) => {
  const { config } = await api.get(path, {
    adapter: (sent) => Promise.resolve({ data: {}, status: 200, statusText: 'OK', headers: {}, config: sent }),
  });
  return config.headers;
};

test('the browser\'s time zone goes with a request, but not with the letter of an introduction', async () => {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  expect((await headersOf('/introductions'))['X-Timezone']).toBe(timezone);
  expect((await headersOf('/introductions/page/abc'))['X-Timezone']).toBeUndefined();
});
