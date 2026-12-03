import { render, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { MemoryRouter, Route } from 'react-router-dom';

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

  it('keeps default CRE URLs unchanged unless includeCreName is enabled', () => {
    const doc = { doctype: 'CRE', id: '940-001', name: 'SharedExt Beta' };
    expect(getInternalUrl(doc)).toBe('/cre/940-001');
    expect(getInternalUrl(doc, true)).toBe('/cre/940-001?name=SharedExt%20Beta');
  });
});
