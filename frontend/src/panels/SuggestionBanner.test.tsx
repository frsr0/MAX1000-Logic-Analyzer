// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DecoderSuggestion } from '../api/types';
import { addSuggestedDecoderMock } from './suggestionBannerMocks';
import { useApp } from '../state/appStore';
import { useSuggestions } from '../state/decoderSuggestions';
import { session } from '../test/session';
import { SuggestionBanner } from './SuggestionBanner';

vi.mock('../state/decoderSuggestions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../state/decoderSuggestions')>()),
  addSuggestedDecoder: (...args: unknown[]) => addSuggestedDecoderMock(...args),
}));

const uart: DecoderSuggestion = { decoder_id: 'uart', name: 'UART', channels: { rx: 'd3' },
  settings: { baud: 9600 }, confidence: 0.9, reason: 'Idle-high line.' };
const can: DecoderSuggestion = { ...uart, decoder_id: 'can', name: 'CAN', settings: { bit_rate: 500000 } };

beforeEach(() => {
  addSuggestedDecoderMock.mockReset().mockResolvedValue(undefined);
  sessionStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ activeSession: session('s', { num_samples: 100 }) });
  useSuggestions.setState({ bySession: { s: [uart] }, dismissed: {} });
});
afterEach(cleanup);

it('says what the capture looks like and can add it', async () => {
  render(<SuggestionBanner onMore={vi.fn()} />);
  expect(screen.getByText('Looks like UART at 9600 Bd on d3').getAttribute('title')).toBe('Idle-high line.');
  expect(screen.queryByRole('button', { name: 'More decoder suggestions' })).toBeNull();
  const add = screen.getByRole('button', { name: 'Add and decode' });
  fireEvent.click(add);
  expect((add as HTMLButtonElement).disabled).toBe(true);
  await waitFor(() => expect((add as HTMLButtonElement).disabled).toBe(false));
  expect(addSuggestedDecoderMock).toHaveBeenCalledWith('s', uart);
});

it('names the channel the way the waveform does when it has a custom name', () => {
  useApp.setState({ activeSession: session('s', { num_samples: 100, channels: [
    { id: 'd3', name: 'MIL TX CH1', type: 'digital' }] as never[] }) });
  render(<SuggestionBanner onMore={vi.fn()} />);
  expect(screen.getByText('Looks like UART at 9600 Bd on MIL TX CH1 (d3)')).toBeTruthy();
});

it('offers More when there are several, and Dismiss hides it for that session only', () => {
  useSuggestions.setState({ bySession: { s: [uart, can], other: [uart] } });
  const onMore = vi.fn();
  const { container } = render(<SuggestionBanner onMore={onMore} />);
  fireEvent.click(screen.getByRole('button', { name: 'More decoder suggestions' }));
  expect(onMore).toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss suggestion' }));
  expect(container.firstChild).toBeNull();
  expect(useSuggestions.getState().dismissed).toEqual({ s: true });
  useApp.setState({ activeSession: session('other', { num_samples: 100 }) });
  expect(screen.queryByText('Looks like UART at 9600 Bd on d3')).toBeNull();
});

it.each([
  ['no session', () => useApp.setState({ activeSession: null })],
  ['no samples', () => useApp.setState({ activeSession: session('s', { num_samples: 0 }) })],
  ['decoders already added', () => useApp.setState({ activeSession: session('s', {
    num_samples: 100, decoders: [{ decoder_id: 'i2c', channels: {} } as never] }) })],
  ['a capture running', () => useApp.setState({ status: { capture_state: 'capturing' } as never })],
  ['nothing suggested', () => useSuggestions.setState({ bySession: { s: [] } })],
  ['not asked yet', () => useSuggestions.setState({ bySession: {} })],
])('is not shown with %s', (_name, arrange) => {
  arrange();
  const { container } = render(<SuggestionBanner onMore={vi.fn()} />);
  expect(container.firstChild).toBeNull();
});
