import { act, render, screen, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { MemoryRouter, Route } from 'react-router-dom';

import { SearchName } from './SearchName';

jest.mock('axios');
jest.mock('../../hooks/useEnvironment', () => ({
  useEnvironment: () => ({ name: 'test', apiUrl: '/rest/v1' }),
}));
jest.mock('../../utils', () => ({ scrollMountToTop: jest.fn() }));
jest.mock('./components/SearchResults', () => ({
  SearchResults: ({ results }: { results: { name: string }[] }) => (
    <ul>
      {results.map((r) => (
        <li key={r.name}>{r.name}</li>
      ))}
    </ul>
  ),
}));

const mockedAxios = axios as jest.Mocked<typeof axios>;

interface Deferred {
  resolve: (value: unknown) => void;
  reject: (reason: unknown) => void;
}

const cre = (name: string) => ({ doctype: 'CRE', name, section: '' });

const renderAt = (term: string) => {
  let history: any;
  render(
    <MemoryRouter initialEntries={[`/search/${term}`]}>
      <Route
        path="/search/:searchTerm"
        render={(props) => {
          history = props.history;
          return <SearchName />;
        }}
      />
    </MemoryRouter>
  );
  return history;
};

describe('SearchName', () => {
  let pending: Record<string, Deferred>;
  let cancel: jest.Mock;

  beforeEach(() => {
    pending = {};
    cancel = jest.fn();
    (mockedAxios as any).CancelToken = { source: () => ({ token: {}, cancel }) };
    (mockedAxios as any).isCancel = jest.fn().mockReturnValue(false);
    mockedAxios.get.mockImplementation(
      (_url: string, config?: any) =>
        new Promise((resolve, reject) => {
          pending[config.params.text] = { resolve, reject };
        }) as any
    );
  });

  afterEach(() => jest.clearAllMocks());

  it('ignores an earlier response that resolves after a newer search term', async () => {
    const history = renderAt('crypto');
    await waitFor(() => expect(pending.crypto).toBeDefined());

    act(() => {
      history.push('/search/authentication');
    });
    await waitFor(() => expect(pending.authentication).toBeDefined());
    expect(cancel).toHaveBeenCalledTimes(1);

    // Newer request finishes first...
    await act(async () => {
      pending.authentication.resolve({ data: [cre('Authentication result')] });
    });
    expect(screen.getByText('Authentication result')).toBeTruthy();

    // ...then the stale, slower request finishes and must not replace it.
    await act(async () => {
      pending.crypto.resolve({ data: [cre('Crypto result')] });
    });
    expect(screen.getByText('Authentication result')).toBeTruthy();
    expect(screen.queryByText('Crypto result')).toBeNull();
  });

  it('keeps loading while the current request is pending even if a stale one settles', async () => {
    const history = renderAt('crypto');
    await waitFor(() => expect(pending.crypto).toBeDefined());

    act(() => {
      history.push('/search/authentication');
    });
    await waitFor(() => expect(pending.authentication).toBeDefined());

    await act(async () => {
      pending.crypto.reject({ response: { status: 404 } });
    });
    expect(screen.queryByText('No results match your search term')).toBeNull();
    expect(screen.queryByText('Matching CREs')).toBeNull();

    await act(async () => {
      pending.authentication.resolve({ data: [cre('Authentication result')] });
    });
    expect(screen.getByText('Authentication result')).toBeTruthy();
  });

  it('still shows the no-results message for the current term', async () => {
    renderAt('nothing');
    await waitFor(() => expect(pending.nothing).toBeDefined());

    await act(async () => {
      pending.nothing.reject({ response: { status: 404 } });
    });
    expect(screen.getByText('No results match your search term')).toBeTruthy();
  });
});
