// The Log and References pages share one header that names both records
// (Peter, 2026-12-09: references more reachable for the Beta). The
// current page is the h2 with aria-current; the other is a link; the
// order is always Log, then References.
import React from 'react';
import { render, screen, within, fireEvent, cleanup, act } from '@testing-library/react';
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

// "What is a reference?" (Peter, 2026-12-16: the References intro "into a
// popup … Do it as it's done usually"): a "?" beside the current title,
// only where the page passes `help` (References); it opens on a click.
describe('the help beside the current title', () => {
  const help = {
    label: 'What is a reference?',
    content: <p data-testid="help-text">Something someone else wrote. <a href="/import">Import page</a></p>,
  };
  function renderWithHelp(current = 'references') {
    render(
      <MemoryRouter>
        <RecordsHeader current={current} onSearchClick={jest.fn()} help={help} />
        <button type="button">elsewhere</button>
      </MemoryRouter>,
    );
    return screen.getByRole('button', { name: 'What is a reference?' });
  }

  test('no "?" without `help`, on either page', () => {
    renderHeader('log');
    expect(screen.queryByRole('button', { name: 'What is a reference?' })).toBeNull();
    cleanup();
    renderHeader('references');
    expect(screen.queryByRole('button', { name: 'What is a reference?' })).toBeNull();
  });

  test('beside the current title, outside the heading; the text shows only after a click', () => {
    const button = renderWithHelp();
    const heading = screen.getByRole('heading', { level: 2, name: 'References' });
    expect(heading).not.toContainElement(button);
    expect(heading.parentElement.parentElement).toContainElement(button);
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('help-text')).toBeNull();
    // The heading itself opens nothing.
    fireEvent.click(heading);
    expect(screen.queryByTestId('help-text')).toBeNull();

    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    const popover = screen.getByTestId('help-popover');
    expect(button).toHaveAttribute('aria-controls', popover.id);
    expect(within(popover).getByTestId('help-text')).toBeInTheDocument();
    expect(within(popover).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
    // The names' text is unchanged: the button has no text of its own.
    expect(screen.getByRole('navigation', { name: 'Your records' }).textContent)
      .toBe('LogReferencesSomething someone else wrote. Import page');
  });

  // Peter, 2026-12-17: "make the question mark icon subtler? No circle
  // around it." A plain "?" (a stroke and its dot) on the title's
  // baseline; the 26px target and its 16px box stay as they were. (Its
  // colours, var(--text-muted) and var(--text-primary) while open, jsdom
  // does not keep in .style.)
  test('a plain "?" with no circle, on the title\'s baseline, in the same target', () => {
    const button = renderWithHelp();
    const mark = screen.getByTestId('help-popover-mark');
    expect(button).toContainElement(mark);
    // The dot is the only circle, filled and small; nothing is drawn round the mark.
    const circles = mark.querySelectorAll('circle');
    expect(circles).toHaveLength(1);
    expect(circles[0]).not.toHaveAttribute('stroke');
    expect(Number(circles[0].getAttribute('r'))).toBeLessThan(2);
    expect(mark.querySelectorAll('path')).toHaveLength(1);
    expect(button.style.borderRadius).not.toBe('50%');
    expect(button.style.padding).toBe('5px');
    expect(button.style.margin).toBe('-5px');
    // As an upper index after the title (Peter, 2026-12-18): smaller and lifted.
    expect(mark).toHaveAttribute('width', '12');
    expect(mark).toHaveAttribute('height', '12');
    expect(button.style.position).toBe('relative');
    expect(button.style.top).toBe('-0.6rem');
    const row = button.closest('.records-header-current');
    expect(row.style.alignItems).toBe('baseline');
    expect(row.style.gap).toBe('2px');
  });

  test('a second click closes it', () => {
    const button = renderWithHelp();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(screen.queryByTestId('help-popover')).toBeNull();
    expect(button).toHaveAttribute('aria-expanded', 'false');
  });

  test('Escape closes it and puts the focus back on the button', () => {
    const button = renderWithHelp();
    fireEvent.click(button);
    act(() => screen.getByRole('link', { name: 'Import page' }).focus());
    fireEvent.keyDown(document.activeElement, { key: 'Escape' });
    expect(screen.queryByTestId('help-popover')).toBeNull();
    expect(button).toHaveFocus();
  });

  test('a click outside closes it; a click inside does not', () => {
    const button = renderWithHelp();
    fireEvent.click(button);
    fireEvent.mouseDown(screen.getByTestId('help-text'));
    expect(screen.getByTestId('help-popover')).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByRole('button', { name: 'elsewhere' }));
    expect(screen.queryByTestId('help-popover')).toBeNull();
  });

  test('the focus moving out of it closes it; into its link does not', () => {
    const button = renderWithHelp();
    fireEvent.click(button);
    act(() => screen.getByRole('link', { name: 'Import page' }).focus());
    expect(screen.getByTestId('help-popover')).toBeInTheDocument();
    act(() => screen.getByRole('button', { name: 'elsewhere' }).focus());
    expect(screen.queryByTestId('help-popover')).toBeNull();
  });

  // The names get smaller sooner on References alone (index.css,
  // .records-header-names-help), so the "?" keeps its room before the
  // search button down to a 320px phone; the Log's header is untouched.
  test('only the header with the "?" gets the narrower names\' class', () => {
    renderWithHelp();
    expect(screen.getByRole('navigation', { name: 'Your records' })).toHaveClass('records-header-names-help');
    cleanup();
    renderHeader('log');
    const nav = screen.getByRole('navigation', { name: 'Your records' });
    expect(nav).toHaveClass('records-header-names');
    expect(nav).not.toHaveClass('records-header-names-help');
  });

  test('on the Log the option is not used: "References" stays a link with no "?"', () => {
    renderHeader('log');
    const nav = within(screen.getByRole('navigation', { name: 'Your records' }));
    expect(nav.getByRole('link', { name: 'References' })).toBeInTheDocument();
    expect(nav.queryAllByRole('button')).toHaveLength(0);
  });
});
