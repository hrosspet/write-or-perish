// The switch for taking part in Introductions, on the Intentions page and in
// Settings: off until the person turns it on.
import {
  act, fireEvent, render, screen,
} from '@testing-library/react';
import api from '../../api';
import MatchingSwitch from './MatchingSwitch';
import { MATCHING } from '../../utils/intentionsPage';

jest.mock('../../api', () => ({ __esModule: true, default: { put: jest.fn() } }));
let mockCtx;
jest.mock('../../contexts/UserContext', () => ({ useUser: () => mockCtx }));

const show = (user) => {
  mockCtx = {
    user: { introductions_available: true, intention_matching: false, default_ai_usage: 'chat', ...user },
    setUser: jest.fn(),
  };
  return render(<MatchingSwitch />);
};
const theSwitch = () => screen.getByRole('switch', { name: MATCHING.label });

beforeEach(() => jest.clearAllMocks());

test('is not there where Introductions is not available', () => {
  expect(show({ introductions_available: false }).container).toBeEmptyDOMElement();
  mockCtx = null;
  expect(render(<MatchingSwitch />).container).toBeEmptyDOMElement();
});

test('off and on, each says what it means', () => {
  const { unmount } = show();
  expect(theSwitch()).not.toBeChecked();
  expect(screen.getByText(MATCHING.off)).toBeInTheDocument();
  unmount();
  show({ intention_matching: true });
  expect(theSwitch()).toBeChecked();
  expect(screen.getByText(MATCHING.on)).toBeInTheDocument();
});

test('saves, and shows what the server saved', async () => {
  api.put.mockResolvedValue({ data: { user: { id: 1, intention_matching: true } } });
  show();
  await act(async () => { fireEvent.click(theSwitch()); });
  expect(api.put).toHaveBeenCalledWith('/dashboard/user', { intention_matching: true });
  expect(mockCtx.setUser).toHaveBeenCalledWith({ id: 1, intention_matching: true });
});

test('a save that failed says so, with the reason of the server', async () => {
  api.put.mockRejectedValueOnce(new Error('offline'));
  show();
  await act(async () => { fireEvent.click(theSwitch()); });
  expect(screen.getByRole('alert')).toHaveTextContent(MATCHING.failed);
  expect(theSwitch()).not.toBeChecked();
  api.put.mockRejectedValueOnce({ response: { data: { code: 'ai_off', error: 'AI is off.' } } });
  await act(async () => { fireEvent.click(theSwitch()); });
  expect(screen.getByRole('alert')).toHaveTextContent('AI is off.');
});

test('with AI usage off it is locked and says why', () => {
  show({ default_ai_usage: 'none' });
  expect(theSwitch()).toBeDisabled();
  expect(screen.getByText(MATCHING.aiOff)).toBeInTheDocument();
});
