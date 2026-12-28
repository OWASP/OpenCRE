import { render, waitFor } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { MemoryRouter, Route, Switch } from 'react-router-dom';

import { StandardSection } from '../pages/Standard/StandardSection';
import { Document } from '../types';
import { getApiEndpoint, getInternalUrl } from './document';

jest.mock('idb', () => ({
  openDB: jest.fn(() => Promise.resolve({})),
}));
jest.mock('axios');
jest.mock('../hooks', () => ({
  useEnvironment: () => ({ apiUrl: '/rest/v1' }),
}));
jest.mock('../components/DocumentNode', () => ({
  DocumentNode: ({ node }: { node: Document }) => <span>{node.name}</span>,
}));

const mockedAxios = axios as jest.Mocked<typeof axios>;

describe('getInternalUrl and getApiEndpoint', () => {
  it('prefers sectionid route when both section title and sectionID are present', () => {
    const first: Document = {
      doctype: 'Standard',
      name: 'BIML',
      section: 'Hosting',
      sectionID: 'inference:4',
    };
    const second: Document = {
      doctype: 'Standard',
      name: 'BIML',
      section: 'Hosting',
      sectionID: 'inference:9',
    };

    expect(getInternalUrl(first)).toBe('/node/standard/BIML/sectionid/inference%3A4');
    expect(getInternalUrl(second)).toBe('/node/standard/BIML/sectionid/inference%3A9');
    expect(getApiEndpoint(first, '/rest/v1')).toBe('/rest/v1/standard/BIML/sectionid/inference%3A4');
    expect(getApiEndpoint(second, '/rest/v1')).toBe('/rest/v1/standard/BIML/sectionid/inference%3A9');
  });

  it('preserves subsection once without duplicating the segment', () => {
    const doc: Document = {
      doctype: 'Standard',
      name: 'BIML',
      section: 'Hosting',
      sectionID: 'inference:4',
      subsection: 'sub-1',
    };

    expect(getInternalUrl(doc)).toBe('/node/standard/BIML/sectionid/inference%3A4/subsection/sub-1');
    expect(getApiEndpoint(doc, '/rest/v1')).toBe(
      '/rest/v1/standard/BIML/sectionid/inference%3A4/subsection/sub-1'
    );
  });

  it('continues supporting title-only links when sectionID is absent', () => {
    const doc: Document = {
      doctype: 'Standard',
      name: 'ASVS',
      section: 'Authentication',
    };

    expect(getInternalUrl(doc)).toBe('/node/standard/ASVS/section/Authentication');
    expect(getApiEndpoint(doc, '/rest/v1')).toBe('/rest/v1/standard/ASVS/section/Authentication');
  });

  it('returns CRE route for CRE documents', () => {
    const doc: Document = {
      doctype: 'CRE',
      id: '123-456',
      name: 'Example CRE',
    };

    expect(getInternalUrl(doc)).toBe('/cre/123-456');
    expect(getApiEndpoint(doc, '/rest/v1')).toBe('/rest/v1/id/123-456');
  });
});

describe('StandardSection route resolution with matching titles and distinct sectionIDs', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    window.scrollTo = jest.fn();
  });

  it('navigates each entry to its own sectionID and displays its linked CRE', async () => {
    const entryA: Document = {
      doctype: 'Standard',
      name: 'BIML',
      section: 'Hosting',
      sectionID: 'inference:4',
      links: [
        {
          ltype: 'Linked To',
          document: { doctype: 'CRE', id: '111-111', name: 'CRE Alpha' },
        },
      ],
    };
    const entryB: Document = {
      doctype: 'Standard',
      name: 'BIML',
      section: 'Hosting',
      sectionID: 'inference:9',
      links: [
        {
          ltype: 'Linked To',
          document: { doctype: 'CRE', id: '222-222', name: 'CRE Beta' },
        },
      ],
    };

    // Match backend web_main.py behavior: Flask parses query arg, then urllib.parse.unquote runs on sectionID.
    mockedAxios.get.mockImplementation(async (url: string) => {
      const parsed = new URL(url, 'http://localhost');
      const rawSectionID = parsed.searchParams.get('sectionID');
      const sectionID = rawSectionID ? decodeURIComponent(rawSectionID) : null;
      if (sectionID === 'inference:4') {
        return { data: { standards: [entryA], total_pages: 1 } };
      }
      if (sectionID === 'inference:9') {
        return { data: { standards: [entryB], total_pages: 1 } };
      }
      return { data: { standards: [entryA, entryB], total_pages: 1 } };
    });

    const renderRoute = (initialPath: string) =>
      render(
        <MemoryRouter initialEntries={[initialPath]}>
          <Switch>
            <Route path="/node/standard/:id/sectionid/:sectionID" component={StandardSection} />
            <Route path="/node/standard/:id/section/:section" component={StandardSection} />
          </Switch>
        </MemoryRouter>
      );

    const viewA = renderRoute(getInternalUrl(entryA));
    await waitFor(() => {
      expect(viewA.getByText(/inference:4/)).toBeTruthy();
      expect(viewA.getByText(/CRE Alpha/)).toBeTruthy();
    });
    expect(viewA.queryByText(/CRE Beta/)).toBeNull();
    viewA.unmount();

    const viewB = renderRoute(getInternalUrl(entryB));
    await waitFor(() => {
      expect(viewB.getByText(/inference:9/)).toBeTruthy();
      expect(viewB.getByText(/CRE Beta/)).toBeTruthy();
    });
    expect(viewB.queryByText(/CRE Alpha/)).toBeNull();
    viewB.unmount();
  });
});
