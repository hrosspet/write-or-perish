import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import ArtifactsNav from './ArtifactsNav';
import api from '../api';

// The row of artifacts: "Your 2026" (YEAR_V1), a page of its own among them.

jest.mock('../api', () => ({ __esModule: true, default: { get: jest.fn() } }));

const Where = () => <p data-testid="where">{useLocation().pathname}</p>;
const ARTIFACTS = [
  { kind: 'zine', title: 'Zine' }, { kind: 'memory', title: 'Memory' }, { kind: 'intentions', title: 'Intentions' }];

async function show(data, props) {
  api.get.mockResolvedValue({ data: { artifacts: ARTIFACTS, ...data } });
  await act(async () => {
    render(<MemoryRouter initialEntries={['/profile']}><ArtifactsNav {...props} /><Where /></MemoryRouter>);
  });
}
const names = () => screen.getAllByRole('link').map((a) => a.textContent);

test('"Your 2026" stands after the built-in artifacts and leads to its page', async () => {
  await show({ years: [2026] });
  expect(names()).toEqual(['Profile', 'Intentions', 'Todo', 'Memory', 'Your 2026', 'Zine', '+']);
  expect(screen.getByText('Your 2026')).toHaveAttribute('href', '/year/2026');
  fireEvent.click(screen.getByText('Your 2026'));
  expect(screen.getByTestId('where')).toHaveTextContent('/year/2026');
});

test('a page with unsaved changes is asked before it is left for it', async () => {
  const onNavigate = jest.fn();
  await show({ years: [2026] }, { onNavigate });
  fireEvent.click(screen.getByText('Your 2026'));
  expect(onNavigate).toHaveBeenCalledWith('/year/2026');
  expect(screen.getByTestId('where')).toHaveTextContent('/profile');
});

test('switched off, or with nothing to look back at, there is no such entry', async () => {
  await show({});
  expect(names()).toEqual(['Profile', 'Intentions', 'Todo', 'Memory', 'Zine', '+']);
});
