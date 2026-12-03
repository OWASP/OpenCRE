import { SEARCH } from '../../const';

export const buildSearchLocation = (term: string): string => {
  const params = new URLSearchParams({ text: term });
  return `${SEARCH}?${params.toString()}`;
};

const safeDecodeURI = (value: string): string => {
  try {
    return decodeURI(value);
  } catch {
    return value;
  }
};

const safeDecodeURIComponent = (value: string): string => {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
};

export const parseSearchTerm = (
  search: string,
  routeSearchTerm?: string,
  pathname?: string,
  rawPathname?: string
): string => {
  const queryTerm = new URLSearchParams(search).get('text');
  if (queryTerm !== null) {
    return queryTerm;
  }
  const searchPrefix = `${SEARCH}/`;
  const browserPathname = rawPathname ?? (typeof window !== 'undefined' ? window.location.pathname : '');
  if (
    browserPathname.startsWith(searchPrefix) &&
    (!pathname || safeDecodeURI(browserPathname) === pathname)
  ) {
    const rawSegment = browserPathname.slice(searchPrefix.length).split('/', 1)[0];
    return safeDecodeURIComponent(rawSegment);
  }
  if (!routeSearchTerm) {
    return '';
  }
  return safeDecodeURIComponent(routeSearchTerm);
};
