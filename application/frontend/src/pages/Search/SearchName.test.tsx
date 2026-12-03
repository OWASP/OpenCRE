import { act, fireEvent, render, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { BrowserRouter, Link, MemoryRouter, Route, Switch } from 'react-router-dom';

import { SEARCH } from '../../const';
import { SearchBar } from './components/SearchBar';
import { SearchName } from './SearchName';

jest.mock('axios');
jest.mock('../../utils', () => ({
  scrollMountToTop: jest.fn(),
}));
jest.mock('./components/SearchResults', () => ({
  SearchResults: ({ results }: { results: Array<{ name: string }> }) => (
    <div>{results.map((r) => r.name).join(',')}</div>
  ),
}));

const mockedAxios = axios as jest.Mocked<typeof axios>;

describe('SearchName', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockedAxios.get.mockResolvedValue({ data: [] });
  });

  afterEach(() => {
    window.history.pushState({}, '', '/');
  });

  it.each(['Standard:CWE', 'C#', '100%', '%23'])(
    'submits %s through SearchBar and sends the unescaped text param from SearchName',
    async (term) => {
      const { getByLabelText } = render(
        <MemoryRouter initialEntries={['/']}>
          <SearchBar />
          <Switch>
            <Route path={`${SEARCH}/:searchTerm`} component={SearchName} />
            <Route path={SEARCH} component={SearchName} />
          </Switch>
        </MemoryRouter>
      );

      const input = getByLabelText('Search OpenCRE');
      fireEvent.change(input, { target: { value: term } });
      fireEvent.submit(input.closest('form')!);

      await waitFor(() =>
        expect(mockedAxios.get).toHaveBeenCalledWith(expect.stringContaining('/text_search'), {
          params: { text: term },
        })
      );
    }
  );

  it.each([
    [`${SEARCH}/Standard%3ACWE`, 'Standard:CWE'],
    [`${SEARCH}/%2523`, '%23'],
  ])('decodes legacy BrowserRouter path %s once to %s', async (path, expectedTerm) => {
    window.history.pushState({}, '', path);
    render(
      <BrowserRouter>
        <Route path={`${SEARCH}/:searchTerm`} component={SearchName} />
      </BrowserRouter>
    );

    await waitFor(() =>
      expect(mockedAxios.get).toHaveBeenCalledWith(expect.stringContaining('/text_search'), {
        params: { text: expectedTerm },
      })
    );
  });

  it('ignores stale in-flight responses after navigating to a blank search while mounted', async () => {
    let resolveFirst!: (value: { data: unknown[] }) => void;
    mockedAxios.get.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        })
    );

    const { getByText, queryByText } = render(
      <MemoryRouter initialEntries={[`${SEARCH}?text=auth`]}>
        <Link to={`${SEARCH}?text=`}>Blank</Link>
        <Route path={SEARCH} component={SearchName} />
      </MemoryRouter>
    );

    await waitFor(() => expect(mockedAxios.get).toHaveBeenCalledTimes(1));

    // Navigating to a blank search keeps SearchName mounted and must ignore late resolution of the prior request.
    fireEvent.click(getByText('Blank'));

    await act(async () => {
      resolveFirst({
        data: [{ doctype: 'CRE', name: 'Stale Auth CRE', section: '' }],
      });
    });

    expect(queryByText('Stale Auth CRE')).toBeNull();
  });

  it('ignores stale errors and loading completion when superseded by a newer search', async () => {
    let rejectFirst!: (err: unknown) => void;
    let resolveSecond!: (value: { data: unknown[] }) => void;
    mockedAxios.get
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            rejectFirst = reject;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          })
      );

    const { getByText, queryByText } = render(
      <MemoryRouter initialEntries={[`${SEARCH}?text=first`]}>
        <Link to={`${SEARCH}?text=second`}>Next</Link>
        <Route path={SEARCH} component={SearchName} />
      </MemoryRouter>
    );

    await waitFor(() => expect(mockedAxios.get).toHaveBeenCalledTimes(1));
    fireEvent.click(getByText('Next'));
    await waitFor(() => expect(mockedAxios.get).toHaveBeenCalledTimes(2));

    await act(async () => {
      rejectFirst({ response: { status: 404 } });
    });

    expect(queryByText('No results match your search term')).toBeNull();
    expect(queryByText('Matching CREs')).toBeNull();

    await act(async () => {
      resolveSecond({
        data: [{ doctype: 'CRE', name: 'Fresh Second CRE', section: '' }],
      });
    });

    await waitFor(() => expect(queryByText('Fresh Second CRE')).not.toBeNull());
  });
});
