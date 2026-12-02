import { fireEvent, render, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { MemoryRouter, Route, Switch } from 'react-router-dom';

import { SEARCH } from '../../const';
import { SearchBar } from './components/SearchBar';
import { SearchName } from './SearchName';

jest.mock('axios');
jest.mock('../../utils', () => ({
  scrollMountToTop: jest.fn(),
}));
jest.mock('./components/SearchResults', () => ({
  SearchResults: () => null,
}));

const mockedAxios = axios as jest.Mocked<typeof axios>;

describe('SearchName', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockedAxios.get.mockResolvedValue({ data: [] });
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

  it('decodes legacy path-parameter search URLs without double-encoding', async () => {
    render(
      <MemoryRouter initialEntries={[`${SEARCH}/Standard%3ACWE`]}>
        <Route path={`${SEARCH}/:searchTerm`} component={SearchName} />
      </MemoryRouter>
    );

    await waitFor(() =>
      expect(mockedAxios.get).toHaveBeenCalledWith(expect.stringContaining('/text_search'), {
        params: { text: 'Standard:CWE' },
      })
    );
  });
});
