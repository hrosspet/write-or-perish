// The dialog shell of Write new entry, the edit forms and Save a
// reference: a dialog named by its title, a named close button, Escape
// and the backdrop close it, the keyboard focus moves in, Tab stays
// inside, and the focus goes back to what opened it.
jest.mock('./NodeForm', () => () => null);

import React, { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import NodeFormModal from './NodeFormModal';

// jsdom lays nothing out; the shell counts only controls that are shown.
let rectsSpy;
beforeEach(() => {
  rectsSpy = jest.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}]);
});
afterEach(() => rectsSpy.mockRestore());

function Opener({ children }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Open</button>
      {open && (
        <NodeFormModal title="Save a reference" onClose={() => setOpen(false)} width="520px">
          {children}
        </NodeFormModal>
      )}
    </>
  );
}

const open = () => {
  const opener = screen.getByRole('button', { name: 'Open' });
  opener.focus();
  fireEvent.click(opener);
  return opener;
};

test('a dialog named by its title, with a named close button and the given width', () => {
  render(<Opener><input aria-label="Field" /></Opener>);
  open();
  const dialog = screen.getByRole('dialog', { name: 'Save a reference' });
  expect(dialog).toHaveAttribute('aria-modal', 'true');
  expect(dialog.style.width).toBe('520px');
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('with nothing inside taking the focus, the card takes it; closing returns it to the opener', () => {
  render(<Opener><button type="button">Inside</button></Opener>);
  const opener = open();
  expect(screen.getByRole('dialog')).toHaveFocus();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener).toHaveFocus();
});

test('a field that focuses itself keeps the focus', () => {
  function Field() {
    const ref = React.useRef(null);
    React.useEffect(() => { ref.current.focus(); }, []);
    return <input ref={ref} aria-label="Field" />;
  }
  render(<Opener><Field /></Opener>);
  open();
  expect(screen.getByRole('textbox', { name: 'Field' })).toHaveFocus();
});

test('Tab from the last control goes to the first, Shift+Tab from the first to the last', () => {
  render(<Opener><input aria-label="Field" /><button type="button">Last</button></Opener>);
  open();
  const close = screen.getByRole('button', { name: 'Close' });   // first in the card
  const last = screen.getByRole('button', { name: 'Last' });
  last.focus();
  fireEvent.keyDown(last, { key: 'Tab' });
  expect(close).toHaveFocus();
  fireEvent.keyDown(close, { key: 'Tab', shiftKey: true });
  expect(last).toHaveFocus();
});

test('the backdrop closes it, a click inside does not', () => {
  render(<Opener><button type="button">Inside</button></Opener>);
  open();
  fireEvent.click(screen.getByRole('button', { name: 'Inside' }));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('dialog').parentElement);
  expect(screen.queryByRole('dialog')).toBeNull();
});
