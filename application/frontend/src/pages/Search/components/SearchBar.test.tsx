import { fireEvent, render } from '@testing-library/react';
import React from 'react';
import { useHistory } from 'react-router-dom';

import { SearchBar } from './SearchBar';

jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useHistory: jest.fn(),
}));

const mockUseHistory = useHistory as jest.Mock;

describe('SearchBar', () => {
  it('encodes special characters like % and # in the search URL', () => {
    const push = jest.fn();
    mockUseHistory.mockReturnValue({ push });

    const { getByLabelText } = render(<SearchBar />);
    const input = getByLabelText('Search OpenCRE');

    fireEvent.change(input, { target: { value: 'C#' } });
    fireEvent.submit(input.closest('form')!);
    expect(push).toHaveBeenCalledWith('/search?text=C%23');

    fireEvent.change(input, { target: { value: '100%' } });
    fireEvent.submit(input.closest('form')!);
    expect(push).toHaveBeenCalledWith('/search?text=100%25');

    fireEvent.change(input, { target: { value: 'Standard:CWE' } });
    fireEvent.submit(input.closest('form')!);
    expect(push).toHaveBeenCalledWith('/search?text=Standard%3ACWE');

    fireEvent.change(input, { target: { value: '%23' } });
    fireEvent.submit(input.closest('form')!);
    expect(push).toHaveBeenCalledWith('/search?text=%2523');
  });
});
