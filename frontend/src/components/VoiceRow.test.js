// "Loore's voice" on the Account page: the voice in use by its name, and the
// way to the page where it is changed; no row while there is nothing to choose.
jest.mock('../api', () => ({ __esModule: true, default: { get: jest.fn() } }));

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import VoiceRow from './VoiceRow';

const OFFER = {
  current: 'ada',
  default: 'seraphina',
  voices: [{ id: 'seraphina', name: 'Seraphina' }, { id: 'ada', name: 'Ada' }, { id: 'ava-hd-2', name: 'Ava HD 2' }],
};

const show = async () => {
  render(
    <MemoryRouter initialEntries={['/account']}>
      <Routes>
        <Route path="/account" element={<VoiceRow />} />
        <Route path="/account/voice" element={<p>The voices</p>} />
      </Routes>
    </MemoryRouter>,
  );
  await act(async () => {});
};

test.each([
  ['the chosen voice', 'ada', 'Ada'],
  ['a voice whose name others have too', 'ava-hd-2', 'Ava HD 2'],
  ['the default without a choice', null, 'Seraphina'],
  ['the default once the chosen voice is no longer offered', 'taken-away', 'Seraphina'],
])('the row names %s and opens the voices', async (_, current, name) => {
  api.get.mockResolvedValue({ data: { ...OFFER, current } });
  await show();
  fireEvent.click(screen.getByRole('button', { name: `Loore's voice ${name} Change` }));
  expect(screen.getByText('The voices')).toBeInTheDocument();
});

test.each([
  ['the server has no choice of voices', () => api.get.mockRejectedValue({ response: { status: 404 } })],
  ['it offers none', () => api.get.mockResolvedValue({ data: { current: null, default: null, voices: [] } })],
  ['it does not answer', () => api.get.mockRejectedValue(new Error('Network Error'))],
])('no row when %s', async (_, answer) => {
  answer();
  await show();
  expect(screen.queryByText("Loore's voice")).toBeNull();
  expect(screen.queryByRole('button')).toBeNull();
});
