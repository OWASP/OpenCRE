import { render } from '@testing-library/react';
import axios from 'axios';
import React from 'react';

import { SearchName } from './SearchName';

jest.mock('axios');
jest.mock('react-router-dom', () => ({
  useParams: () => ({ searchTerm: 'security' }),
}));
jest.mock('../../hooks', () => ({
  useEnvironment: () => ({ apiUrl: '/rest/v1' }),
}));

// The real utils module opens IndexedDB on import, which jsdom does not provide.
jest.mock('../../utils', () => ({
  scrollMountToTop: jest.fn(),
}));

// Result rendering is not under test, and its absolute imports do not resolve in Jest.
jest.mock('./components/SearchResults', () => ({
  SearchResults: () => null,
}));

const mockGet = axios.get as jest.Mock;

describe('SearchName request errors', () => {
  afterEach(() => jest.clearAllMocks());

  it('shows a connection message when there is no HTTP response', async () => {
    mockGet.mockRejectedValue(new Error('Network Error'));
    const { findByText } = render(<SearchName />);
    expect(await findByText('Could not reach the server. Check your connection and try again.')).toBeTruthy();
  });

  it('keeps the no-results message for a 404', async () => {
    mockGet.mockRejectedValue({ response: { status: 404 } });
    const { findByText } = render(<SearchName />);
    expect(await findByText('No results match your search term')).toBeTruthy();
  });

  it('keeps the generic message for other HTTP errors', async () => {
    mockGet.mockRejectedValue({ response: { status: 500 } });
    const { findByText } = render(<SearchName />);
    expect(await findByText('Document could not be loaded')).toBeTruthy();
  });
});
