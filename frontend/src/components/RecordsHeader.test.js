// The Log and References pages share one header that names both records
// (Peter, 2026-12-09: references more reachable for the Beta). The
// current page is the h2 with aria-current; the other is a link; the
// order is always Log, then References.
import React from 'react';
import { render, screen, within, fireEvent, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import RecordsHeader from './RecordsHeader';

function renderHeader(current, onSearchClick = jest.fn()) {
  render(
    <MemoryRouter>
      <RecordsHeader current={current} onSearchClick={onSearchClick} />
    </MemoryRouter>,
  );
  return within(screen.getByRole('navigation', { name: 'Your records' }));
}

test('on the Log: "Log" is the current h2, "References" links to /references', () => {
  const nav = renderHeader('log');
  const heading = nav.getByRole('heading', { level: 2 });
  expect(heading).toHaveTextContent('Log');
  expect(heading).toHaveAttribute('aria-current', 'page');
  expect(nav.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references');
  expect(nav.queryByRole('link', { name: 'Log' })).toBeNull();
});

test('on References: "References" is the current h2, "Log" links to /log', () => {
  const nav = renderHeader('references');
  const heading = nav.getByRole('heading', { level: 2 });
  expect(heading).toHaveTextContent('References');
  expect(heading).toHaveAttribute('aria-current', 'page');
  expect(nav.getByRole('link', { name: 'Log' })).toHaveAttribute('href', '/log');
  expect(nav.queryByRole('link', { name: 'References' })).toBeNull();
});

test.each(['log', 'references'])('the names stand in the same order on %s', (current) => {
  renderHeader(current);
  const nav = screen.getByRole('navigation', { name: 'Your records' });
  expect(nav.textContent).toBe('LogReferences');
});

test('the other name is a plain link styled by the shared class', () => {
  const nav = renderHeader('log');
  const link = nav.getByRole('link', { name: 'References' });
  expect(link).toHaveClass('records-header-link');
  expect(link.style.fontFamily).toBe('var(--serif)');
  expect(link.style.fontWeight).toBe('300');
});

test('each page keeps its own search button', () => {
  const onLogSearch = jest.fn();
  renderHeader('log', onLogSearch);
  fireEvent.click(screen.getByRole('button', { name: 'Search your entries' }));
  expect(onLogSearch).toHaveBeenCalledTimes(1);
});

test('the References search button searches references', () => {
  const platform = jest.spyOn(window.navigator, 'platform', 'get').mockReturnValue('MacIntel');
  const onSearch = jest.fn();
  renderHeader('references', onSearch);
  const button = screen.getByRole('button', { name: 'Search your references' });
  expect(button).toHaveAttribute('title', 'Search your references (⌘K)');
  fireEvent.click(button);
  expect(onSearch).toHaveBeenCalledTimes(1);
  platform.mockRestore();
});

test('the search button names the viewer\'s own shortcut, or none on touch', () => {
  const platform = jest.spyOn(window.navigator, 'platform', 'get').mockReturnValue('Win32');
  const { unmount } = render(
    <MemoryRouter><RecordsHeader current="log" onSearchClick={jest.fn()} /></MemoryRouter>,
  );
  expect(screen.getByRole('button', { name: 'Search your entries' }))
    .toHaveAttribute('title', 'Search your entries (Ctrl+K)');
  unmount();
  const before = window.matchMedia;
  window.matchMedia = jest.fn().mockReturnValue({ matches: true });
  render(<MemoryRouter><RecordsHeader current="log" onSearchClick={jest.fn()} /></MemoryRouter>);
  expect(screen.getByRole('button', { name: 'Search your entries' }))
    .toHaveAttribute('title', 'Search your entries');
  window.matchMedia = before;
  platform.mockRestore();
});

test('no search button without a handler', () => {
  render(<MemoryRouter><RecordsHeader current="log" /></MemoryRouter>);
  expect(screen.queryByRole('button')).toBeNull();
});

// The plus (Peter, 2026-12-11): one component, the same icon, size and
// place on both pages, at the right end of the row; named for the page.
describe('the plus', () => {
  function renderWithPlus(current, onAdd = jest.fn()) {
    render(
      <MemoryRouter>
        <RecordsHeader current={current} onSearchClick={jest.fn()} onAdd={onAdd} />
      </MemoryRouter>,
    );
    return screen.getByTestId('records-add');
  }

  test.each([
    ['log', 'Write new entry'],
    ['references', 'Save a reference'],
  ])('on %s it is named "%s" and calls its handler', (current, name) => {
    const onAdd = jest.fn();
    const plus = renderWithPlus(current, onAdd);
    expect(plus).toBe(screen.getByRole('button', { name }));
    expect(plus).toHaveAttribute('title', name);
    fireEvent.click(plus);
    expect(onAdd).toHaveBeenCalledTimes(1);
  });

  test('it is the last thing in the row, after the search button', () => {
    const plus = renderWithPlus('log');
    const row = screen.getByRole('navigation', { name: 'Your records' }).parentElement;
    const buttons = within(row).getAllByRole('button');
    expect(buttons[buttons.length - 1]).toBe(plus);
  });

  test('the same icon and style on both pages', () => {
    const onLog = renderWithPlus('log').outerHTML.replace(/aria-label="[^"]*"|title="[^"]*"/g, '');
    cleanup();
    const onRefs = renderWithPlus('references').outerHTML.replace(/aria-label="[^"]*"|title="[^"]*"/g, '');
    expect(onRefs).toBe(onLog);
  });

  test('keyboard focus is shown by the shared class', () => {
    expect(renderWithPlus('log')).toHaveClass('records-header-icon');
  });

  test('no plus without a handler', () => {
    render(<MemoryRouter><RecordsHeader current="references" onSearchClick={jest.fn()} /></MemoryRouter>);
    expect(screen.queryByTestId('records-add')).toBeNull();
  });
});
