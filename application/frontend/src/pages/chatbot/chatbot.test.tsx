import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';

import { Chatbot } from './chatbot';

jest.mock('../../hooks', () => ({
  useEnvironment: () => ({ apiUrl: '/rest/v1' }),
}));

jest.mock('react-syntax-highlighter/dist/esm/styles/prism', () => ({ oneLight: {} }));

test('retries a failed question in place and keeps Retry available after a second failure', async () => {
  const prompt = 'How should I secure a password reset flow?';
  const fetchMock = jest
    .fn()
    .mockResolvedValueOnce({ status: 200, text: async () => 'Test user' })
    .mockRejectedValueOnce(new Error('Offline'))
    .mockRejectedValueOnce(new Error('Still offline'))
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ response: 'Use a single-use token.', table: [], accurate: true }),
    });
  const originalFetch = window.fetch;
  window.fetch = fetchMock;

  try {
    const { container } = render(<Chatbot />);
    const input = screen.getByPlaceholderText('Type your infosec question here…');
    fireEvent.change(input, { target: { value: prompt } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));

    const retry = await screen.findByRole('button', { name: 'Retry' });
    const card = container.querySelector('.chat-message.user .message-card');
    if (!(card instanceof HTMLElement)) throw new Error('Expected a question card');
    expect(within(card).getByText(prompt)).toBeTruthy();
    expect(card?.contains(retry)).toBe(true);

    const banner = container.querySelector('.ui.negative.message');
    expect(banner?.textContent).toBe('ErrorOffline');
    expect(card.contains(banner)).toBe(false);
    fireEvent.click(retry);
    const retryAgain = await screen.findByRole('button', { name: 'Retry' });
    expect(container.querySelector('.ui.negative.message')?.textContent).toBe('ErrorStill offline');
    fireEvent.click(retryAgain);

    await screen.findByText('Use a single-use token.');
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull());
    expect(container.querySelector('.ui.negative.message')).toBeNull();
    expect(screen.getAllByText(prompt)).toHaveLength(1);
    expect(fetchMock.mock.calls.slice(1).map(([, options]) => JSON.parse(options.body))).toEqual([
      { prompt },
      { prompt },
      { prompt },
    ]);
  } finally {
    window.fetch = originalFetch;
  }
});

test('clears the previous error banner as soon as a retry starts and shows a new error if retry fails', async () => {
  const prompt = 'How should I secure a password reset flow?';
  let rejectRetry: (reason?: unknown) => void = () => {};
  const retryPromise = new Promise<Response>((_, reject) => {
    rejectRetry = reject;
  });

  const fetchMock = jest
    .fn()
    .mockResolvedValueOnce({ status: 200, text: async () => 'Test user' })
    .mockRejectedValueOnce(new Error('Offline'))
    .mockReturnValueOnce(retryPromise);
  const originalFetch = window.fetch;
  window.fetch = fetchMock;

  try {
    const { container } = render(<Chatbot />);
    const input = screen.getByPlaceholderText('Type your infosec question here…');
    fireEvent.change(input, { target: { value: prompt } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));

    const retry = await screen.findByRole('button', { name: 'Retry' });
    expect(container.querySelector('.ui.negative.message')?.textContent).toBe('ErrorOffline');

    fireEvent.click(retry);

    expect(screen.getByRole('status', { name: 'Waiting for an answer' })).toBeTruthy();
    expect(container.querySelector('.ui.negative.message')).toBeNull();

    rejectRetry(new Error('Gateway timeout'));

    await screen.findByRole('button', { name: 'Retry' });
    expect(container.querySelector('.ui.negative.message')?.textContent).toBe('ErrorGateway timeout');
  } finally {
    window.fetch = originalFetch;
  }
});
