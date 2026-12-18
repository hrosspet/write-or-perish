// The router setting of src/index.js (useTransitions={false}) keeps a click
// on another thread entry from being overridden by the reply that arrives
// for the page being left.
jest.mock('../api', () => ({ get: jest.fn() }));
jest.mock('./NodeDetail', () => {
  const React = require('react');
  const { useNavigate, useLocation } = require('react-router-dom');
  const { takePrefetchedNode } = require('../hooks/useNodePrefetch');
  return function MockNodeDetail({ nodeId, openNode, moving }) {
    const navigate = useNavigate();
    const { pathname } = useLocation();
    const [result, setResult] = React.useState(null);
    React.useEffect(() => { takePrefetchedNode(nodeId); }, [nodeId]);
    React.useLayoutEffect(() => { globalThis.__commits.push(`${nodeId}|${pathname}|moving=${moving}`); });
    // As NodeDetail.js:501-529: acts only when not moving; a continuation navigates on.
    React.useEffect(() => {
      if (!result || moving) return;
      setResult(null);
      navigate(`/node/${result}?awaitLlm=${result}`);
    }, [result, moving, navigate]);
    const button = (label, onClick) => React.createElement('button', { onClick }, label);
    return React.createElement('div', null,
      button('click 2', () => openNode(2, () => navigate('/node/2'))),
      button('reply continues on 9', () => setResult(9)));
  };
});

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import api from '../api';
import NodeDetailWrapper from './NodeDetailWrapper';

globalThis.__commits = [];
let calls;
beforeEach(() => {
  calls = [];
  api.get.mockImplementation((url, { signal }) => new Promise((resolve, reject) => {
    calls.push({ url, resolve });
    signal.addEventListener('abort', () => reject(new Error('canceled')));
  }));
});
function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search}</div>;
}

test('a click whose fetch finishes after this page got its reply', async () => {
  render(
    <MemoryRouter initialEntries={['/node/1']} useTransitions={false}>
      <Where />
      <Routes><Route path="/node/:id" element={<NodeDetailWrapper />} /></Routes>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('click 2'));
  fireEvent.click(screen.getByText('reply continues on 9'));
  await act(async () => { calls[0].resolve({ data: { id: 2 } }); });
  // With the router's transitions on (React Router 7's default) this ends on
  // '/node/9?awaitLlm=9': the reply's navigation overrides the click.
  expect(screen.getByTestId('where').textContent).toBe('/node/2');
});
