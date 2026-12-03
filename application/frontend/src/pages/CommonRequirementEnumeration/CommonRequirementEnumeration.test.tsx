import { act, fireEvent, render, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { Link, MemoryRouter, Route } from 'react-router-dom';

import { getInternalUrl } from '../../utils/document';
import { CommonRequirementEnumeration } from './CommonRequirementEnumeration';

jest.mock('axios');
jest.mock('../../hooks', () => ({
  useEnvironment: () => ({ apiUrl: '/rest/v1' }),
}));
jest.mock('../../hooks/applyFilters', () => ({
  applyFilters: (node: unknown) => node,
}));
jest.mock('../../utils', () => ({
  groupLinksByType: () => ({}),
  scrollMountToTop: jest.fn(),
}));

const mockedAxios = axios as jest.Mocked<typeof axios>;

describe('CommonRequirementEnumeration', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('passes the optional name query param when fetching a CRE by id', async () => {
    mockedAxios.get.mockResolvedValueOnce({
      data: {
        data: {
          doctype: 'CRE',
          id: '940-001',
          name: 'SharedExt Beta',
          description: 'Beta desc',
          links: [],
        },
      },
    });

    const { getByText } = render(
      <MemoryRouter initialEntries={['/cre/940-001?name=SharedExt%20Beta']}>
        <Route path="/cre/:id" component={CommonRequirementEnumeration} />
      </MemoryRouter>
    );

    await waitFor(() =>
      expect(mockedAxios.get).toHaveBeenCalledWith('/rest/v1/id/940-001', {
        params: { name: 'SharedExt Beta' },
      })
    );
    await waitFor(() => expect(getByText('SharedExt Beta')).toBeTruthy());
  });

  it('ignores stale responses when navigating between CRE names with the same id', async () => {
    let resolveFirst!: (value: unknown) => void;
    let resolveSecond!: (value: unknown) => void;
    mockedAxios.get
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          })
      );

    const { getByText, queryByText } = render(
      <MemoryRouter initialEntries={['/cre/940-001?name=SharedExt%20Alpha']}>
        <Link to="/cre/940-001?name=SharedExt%20Beta">Switch</Link>
        <Route path="/cre/:id" component={CommonRequirementEnumeration} />
      </MemoryRouter>
    );

    await waitFor(() => expect(mockedAxios.get).toHaveBeenCalledTimes(1));
    fireEvent.click(getByText('Switch'));
    await waitFor(() => expect(mockedAxios.get).toHaveBeenCalledTimes(2));

    await act(async () => {
      resolveSecond({
        data: {
          data: {
            doctype: 'CRE',
            id: '940-001',
            name: 'SharedExt Beta',
            description: 'Beta desc',
            links: [],
          },
        },
      });
    });

    await waitFor(() => expect(queryByText('SharedExt Beta')).not.toBeNull());

    await act(async () => {
      resolveFirst({
        data: {
          data: {
            doctype: 'CRE',
            id: '940-001',
            name: 'SharedExt Alpha',
            description: 'Alpha desc',
            links: [],
          },
        },
      });
    });

    expect(queryByText('SharedExt Beta')).not.toBeNull();
    expect(queryByText('SharedExt Alpha')).toBeNull();
  });

  it('keeps default CRE URLs unchanged unless includeCreName is enabled', () => {
    const doc = { doctype: 'CRE', id: '940-001', name: 'SharedExt Beta' };
    expect(getInternalUrl(doc)).toBe('/cre/940-001');
    expect(getInternalUrl(doc, true)).toBe('/cre/940-001?name=SharedExt%20Beta');
  });
});
