import { SEARCH } from '../../const';

export const buildSearchLocation = (term: string): string => {
  const params = new URLSearchParams({ text: term });
  return `${SEARCH}?${params.toString()}`;
};

export const parseSearchTerm = (search: string, routeSearchTerm?: string): string => {
  const queryTerm = new URLSearchParams(search).get('text');
  if (queryTerm !== null) {
    return queryTerm;
  }
  if (!routeSearchTerm) {
    return '';
  }
  try {
    return decodeURIComponent(routeSearchTerm);
  } catch {
    return routeSearchTerm;
  }
};
