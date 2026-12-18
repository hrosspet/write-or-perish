// The Import page takes the person's own writing only (Peter, 2026-12-10):
// its intro says so and links References for what someone else wrote, and
// the reference sources are no longer on it. Old links to the X card
// (/import#x-bookmarks in "X disconnected" notices, /import?x_connect=…
// from an X connect started before the deploy) go to References.
jest.mock('../components/ImportData', () => ({
  __esModule: true,
  default: () => <div data-testid="import-data"><div id="own-tweets" /></div>,
}));
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));
jest.mock('../components/ExternalImport', () => ({
  __esModule: true,
  default: () => <div data-testid="sources" />,
}));

import React from 'react';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import ImportPage from './ImportPage';

let seen = null;
function Where() {
  seen = useLocation();
  return <div data-testid="references-page" />;
}

function renderAt(entry) {
  seen = null;
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/import" element={<ImportPage />} />
        <Route path="/references" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
}

test('the intro says everything here is the person\'s own writing, and links References', () => {
  renderAt('/import');
  const intro = screen.getByTestId('import-intro');
  expect(intro).toHaveTextContent(
    'Bring in what you wrote elsewhere: notes, journals, documents you wrote, your tweets and your '
    + 'conversations with ChatGPT or Claude. Everything imported here becomes your entries, and Loore '
    + "treats it as written by you (in imported conversations, the AI's replies stay AI replies). "
    + 'For things written by someone else, use References.',
  );
  expect(within(intro).getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references');
  expect(screen.getByTestId('import-data')).toBeInTheDocument();
  // The reference sources moved to References
  expect(screen.queryByTestId('sources')).toBeNull();
  expect(screen.queryByText('Import References')).toBeNull();
});

test('an old link to the X card goes to the X card on References', () => {
  renderAt('/import#x-bookmarks');
  expect(screen.getByTestId('references-page')).toBeInTheDocument();
  expect(seen.hash).toBe('#x-bookmarks');
});

// "Import as entries" on References' Community Archive card (A.184).
test('/import#own-tweets scrolls to the card of the person\'s own tweets', () => {
  Element.prototype.scrollIntoView = jest.fn();
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  renderAt('/import#own-tweets');
  expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(1);
  expect(Element.prototype.scrollIntoView.mock.instances[0]).toHaveAttribute('id', 'own-tweets');
  mockUser = null;
});

test('X connect coming back to /import goes to References with its answer', () => {
  renderAt('/import?x_connect=ok');
  expect(screen.getByTestId('references-page')).toBeInTheDocument();
  expect(seen.search).toBe('?x_connect=ok');
  expect(seen.hash).toBe('#x-bookmarks');
});
