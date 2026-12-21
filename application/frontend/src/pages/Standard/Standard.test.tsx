import { fireEvent, render, waitFor } from '@testing-library/react';
import axios from 'axios';
import { History, createMemoryHistory } from 'history';
import React from 'react';
import { Route, Router } from 'react-router-dom';

import { Standard } from './Standard';

jest.mock('axios');
jest.mock('../../utils', () => ({
  scrollMountToTop: jest.fn(),
}));
jest.mock('semantic-ui-react', () => ({
  Pagination: ({
    activePage,
    onPageChange,
  }: {
    activePage?: number;
    onPageChange: (event: null, data: { activePage: number }) => void;
  }) => (
    <button
      type="button"
      data-testid="goto-page-2"
      data-active={activePage}
      onClick={() => onPageChange(null, { activePage: 2 })}
    >
      2
    </button>
  ),
}));
jest.mock('../../components/DocumentNode', () => ({
  DocumentNode: ({ node }: { node: { section?: string } }) => (
    <div className="document-node">{node.section}</div>
  ),
}));
jest.mock('../../components/LoadingAndErrorIndicator', () => ({
  LoadingAndErrorIndicator: ({ error }: { error?: string | object | null }) =>
    typeof error === 'string' ? <div className="load-error">{error}</div> : null,
}));

const mockedGet = axios.get as jest.Mock;

function payload(section: string, totalPages: number) {
  return {
    data: {
      standards: [{ doctype: 'Standard', name: 'ASVS', section, id: '' }],
      total_pages: totalPages,
    },
  };
}

function renderAt(path: string): History {
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <Router history={history}>
      <Route path="/node/:type/:id">
        <Standard />
      </Route>
    </Router>
  );
  return history;
}

describe('Standard page URL', () => {
  beforeEach(() => {
    mockedGet.mockImplementation((url: string) => {
      const parsed = new URL(url);
      const id = decodeURIComponent(parsed.pathname.split('/').pop() || '');
      const requested = parsed.searchParams.get('page') || '1';
      if (id === 'NIST') {
        if (requested !== '1') {
          return Promise.reject({ response: { status: 404 } });
        }
        return Promise.resolve(payload('AC-1', 1));
      }
      if (requested === '2') {
        return Promise.resolve(payload('V2', 3));
      }
      if (requested === '1') {
        return Promise.resolve(payload('V1', 3));
      }
      return Promise.reject({ response: { status: 404 } });
    });
  });

  afterEach(() => jest.clearAllMocks());

  it('opens page 1 when the URL has no page parameter', async () => {
    const history = renderAt('/node/standard/ASVS');
    expect(await screenSection()).toBe('V1');
    expect(history.location.search).toBe('');
    expect(mockedGet).toHaveBeenCalledWith(expect.stringContaining('/standard/ASVS?page=1'));
  });

  it('loads the page named in the URL', async () => {
    const history = renderAt('/node/standard/ASVS?page=2');
    expect(await screenSection()).toBe('V2');
    expect(history.location.search).toBe('?page=2');
    expect(mockedGet).toHaveBeenCalledWith(expect.stringContaining('/standard/ASVS?page=2'));
  });

  it('writes the selected page into the URL', async () => {
    const history = renderAt('/node/standard/ASVS');
    await screenSection();
    fireEvent.click(document.querySelector('[data-testid="goto-page-2"]') as HTMLElement);
    await waitFor(() => expect(history.location.search).toBe('?page=2'));
    expect(await screenSection()).toBe('V2');
  });

  it('drops an out-of-range page so it is not kept for that standard', async () => {
    const history = renderAt('/node/standard/ASVS?page=99');
    expect(await screenSection()).toBe('V1');
    await waitFor(() => expect(history.location.search).toBe(''));
  });

  it('drops a page number that cannot be represented safely before fetching', async () => {
    const history = renderAt('/node/standard/ASVS?page=1000000000000000000000');
    expect(await screenSection()).toBe('V1');
    await waitFor(() => expect(history.location.search).toBe(''));
    expect(mockedGet).toHaveBeenCalledTimes(1);
    expect(new URL(String(mockedGet.mock.calls[0][0])).searchParams.get('page')).toBe('1');
  });

  it('removes a page parameter that already means page 1', async () => {
    const history = renderAt('/node/standard/ASVS?page=1');
    expect(await screenSection()).toBe('V1');
    await waitFor(() => expect(history.location.search).toBe(''));
    expect(mockedGet).toHaveBeenCalledTimes(1);
    expect(new URL(String(mockedGet.mock.calls[0][0])).searchParams.get('page')).toBe('1');
  });

  it('shows an error instead of the previous page when the request has no response', async () => {
    renderAt('/node/standard/ASVS');
    expect(await screenSection()).toBe('V1');
    mockedGet.mockImplementation(() => Promise.reject(new Error('network')));
    fireEvent.click(document.querySelector('[data-testid="goto-page-2"]') as HTMLElement);
    await waitFor(() =>
      expect(document.querySelector('.load-error')?.textContent).toBe(
        'Standard could not be loaded, please try again'
      )
    );
    expect(document.querySelector('.document-node')).toBeNull();
  });

  it('drops a page number the newly opened standard does not have', async () => {
    const history = renderAt('/node/standard/NIST?page=2');
    expect(await screenSection()).toBe('AC-1');
    await waitFor(() => expect(history.location.search).toBe(''));
    expect(mockedGet).toHaveBeenCalledWith(expect.stringContaining('/standard/NIST?page=1'));
  });
});

function screenSection(): Promise<string> {
  return waitFor(() => {
    const node = document.querySelector('.document-node');
    if (!node || !node.textContent) {
      throw new Error('section not rendered');
    }
    return node.textContent;
  });
}
