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

// The floating audio player on a phone lies above every window, so the card
// ends above it and scrolls there. 0px on a computer and while no player is
// shown: 90vh.
const ABOVE_THE_PLAYER = 'calc(90vh - var(--floating-player-offset, 0px))';

test('the window leaves the floating player its height', () => {
  render(<NodeFormModal title="Reply" onClose={() => {}} nodeFormProps={{}} />);
  expect(screen.getByRole('dialog', { name: 'Reply' }).style.maxHeight).toBe(ABOVE_THE_PLAYER);
});

// Save a reference unfolded can be taller than a small window
// (2026-12-16): with `scrollBody` only what is under the title scrolls,
// so the title and the close button stay in view.
test('scrollBody: the title and the close button outside the scrolling part', () => {
  render(
    <NodeFormModal title="Save a reference" onClose={() => {}} width="520px" scrollBody>
      <p>Long content</p>
    </NodeFormModal>,
  );
  const dialog = screen.getByRole('dialog', { name: 'Save a reference' });
  expect(dialog.style.overflow).toBe('hidden');
  expect(dialog.style.maxHeight).toBe(ABOVE_THE_PLAYER);
  const body = screen.getByText('Long content').parentElement;
  expect(body).toHaveClass('loore-modal-body');
  expect(body.style.overflowY).toBe('auto');
  expect(body).not.toContainElement(screen.getByRole('button', { name: 'Close' }));
  expect(body).not.toContainElement(screen.getByRole('heading', { name: 'Save a reference' }));
});

test('without scrollBody the whole card scrolls, as before', () => {
  render(<NodeFormModal title="Edit" onClose={() => {}}><p>Text</p></NodeFormModal>);
  const dialog = screen.getByRole('dialog', { name: 'Edit' });
  expect(dialog.style.overflowY).toBe('auto');
  expect(dialog.querySelector('.loore-modal-body')).toBeNull();
});
