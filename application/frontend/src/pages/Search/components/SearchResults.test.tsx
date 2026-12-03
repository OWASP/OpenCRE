import { render } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';

import { DocumentNode } from '../../../components/DocumentNode/DocumentNode';
import { SearchResults } from './SearchResults';

jest.mock('application/frontend/src/const', () => jest.requireActual('../../../const'), { virtual: true });
jest.mock('application/frontend/src/utils/document', () => jest.requireActual('../../../utils/document'), {
  virtual: true,
});
jest.mock('../../../hooks', () => ({
  useEnvironment: () => ({ apiUrl: '/rest/v1' }),
}));
jest.mock('../../../hooks/applyFilters', () => ({
  applyFilters: (node: unknown) => node,
}));
jest.mock('../../../utils', () => ({
  groupLinksByType: jest.requireActual('../../../utils/document').groupLinksByType,
}));

describe('SearchResults and DocumentNode CRE identity links', () => {
  it('preserves distinct navigation URLs for CREs sharing an external id in SearchResults', () => {
    const alpha = { doctype: 'CRE', id: '940-001', name: 'SharedExt Alpha' };
    const beta = { doctype: 'CRE', id: '940-001', name: 'SharedExt Beta' };

    const { getByText } = render(
      <MemoryRouter>
        <SearchResults results={[alpha, beta]} />
      </MemoryRouter>
    );

    expect(getByText('SharedExt Alpha').closest('a')?.getAttribute('href')).toBe(
      '/cre/940-001?name=SharedExt%20Alpha'
    );
    expect(getByText('SharedExt Beta').closest('a')?.getAttribute('href')).toBe(
      '/cre/940-001?name=SharedExt%20Beta'
    );
  });

  it('keeps default /cre/:id links when includeNameInCreUrl is omitted', () => {
    const cre = { doctype: 'CRE', id: '558-807', name: 'Mutually authenticate' };
    const { getByText } = render(
      <MemoryRouter>
        <DocumentNode node={cre} linkType="Standard" />
      </MemoryRouter>
    );

    expect(getByText('Mutually authenticate').closest('a')?.getAttribute('href')).toBe('/cre/558-807');
  });
});
