import './standard.scss';

import axios from 'axios';
import React, { useCallback, useEffect, useState } from 'react';
import { useHistory, useLocation, useParams } from 'react-router-dom';
import { Pagination } from 'semantic-ui-react';

import { DocumentNode } from '../../components/DocumentNode';
import { LoadingAndErrorIndicator } from '../../components/LoadingAndErrorIndicator';
import { useEnvironment } from '../../hooks';
import { PaginatedResponse } from '../../types';
import { scrollMountToTop } from '../../utils';
import { getDocumentDisplayName } from '../../utils/document';

// A positive integer that survives Number() unchanged. Values past
// Number.MAX_SAFE_INTEGER round, and the rounded form is not the page requested.
function positiveSafePage(raw: string): number | null {
  if (!/^[1-9]\d*$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || String(value) !== raw) {
    return null;
  }
  return value;
}

// Page 1 is the default and is not written into the URL.
function pageFromSearch(search: string): number {
  const raw = new URLSearchParams(search).get('page');
  if (raw == null || raw === '') {
    return 1;
  }
  return positiveSafePage(raw) ?? 1;
}

function pageParamIsUsable(search: string): boolean {
  const raw = new URLSearchParams(search).get('page');
  if (raw == null || raw === '') {
    return true;
  }
  return positiveSafePage(raw) !== null;
}

export const Standard = () => {
  let { type, id } = useParams<{ type: string; id: string }>();
  const { apiUrl } = useEnvironment();
  const location = useLocation();
  const history = useHistory();
  const page = pageFromSearch(location.search);
  const [loading, setLoading] = useState<boolean>(false);
  const [err, setErr] = useState<string | Object | null>(null);
  const [data, setData] = useState<PaginatedResponse | null>();

  if (!type) {
    type = 'standard';
  }

  const setPageInUrl = useCallback(
    (nextPage: number, method: 'push' | 'replace') => {
      const params = new URLSearchParams(location.search);
      if (nextPage <= 1) {
        params.delete('page');
      } else {
        params.set('page', String(nextPage));
      }
      const search = params.toString();
      const nextSearch = search ? `?${search}` : '';
      if (location.search === nextSearch) {
        return;
      }
      const target = { pathname: location.pathname, search: nextSearch };
      if (method === 'replace') {
        history.replace(target);
      } else {
        history.push(target);
      }
    },
    [history, location.pathname, location.search]
  );

  useEffect(() => {
    if (!pageParamIsUsable(location.search)) {
      setPageInUrl(1, 'replace');
      return;
    }
    // Page 1 is the default, including when someone opens ?page=1 or ?page= directly.
    if (page === 1 && new URLSearchParams(location.search).has('page')) {
      setPageInUrl(1, 'replace');
      return;
    }

    let cancelled = false;
    scrollMountToTop();
    setLoading(true);
    axios
      .get(`${apiUrl}/${type}/${id}?page=${page}`)
      .then(function (response) {
        if (cancelled) {
          return;
        }
        const totalPages = Number(response.data?.total_pages) || 0;
        // A page kept from a previous standard, or a hand-edited URL, must not stick
        // when this standard does not have that many pages.
        if (totalPages > 0 && page > totalPages) {
          setPageInUrl(1, 'replace');
          return;
        }
        setErr(null);
        setData(response.data);
      })
      .catch(function (axiosError) {
        if (cancelled) {
          return;
        }
        // An existing standard with no rows on this page is the same 404 as a
        // missing standard. Retry page 1 before reporting that the standard is gone.
        if (axiosError.response && axiosError.response.status === 404 && page > 1) {
          setPageInUrl(1, 'replace');
          return;
        }
        if (!axiosError.response) {
          setData(null);
          setErr('Standard could not be loaded, please try again');
          return;
        }
        if (axiosError.response && axiosError.response.status === 404) {
          setErr('Standard does not exist, please check your search parameters');
        } else {
          setErr(axiosError.response);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [apiUrl, id, type, page, location.search, setPageInUrl]);

  const documents = data?.standards || [];
  return (
    <>
      <div className="standard-page">
        <h4 className="standard-page__heading">{id}</h4>
        <LoadingAndErrorIndicator loading={loading} error={err} />
        {!loading &&
          !err &&
          documents
            .sort((a, b) => getDocumentDisplayName(a).localeCompare(getDocumentDisplayName(b)))
            .map((standard, i) => (
              <div key={i} className="accordion ui fluid styled standard-page__links-container">
                <DocumentNode node={standard} linkType={'Standard'} />
              </div>
            ))}
        {data && data.total_pages > 0 && (
          <div className="pagination-container">
            <Pagination
              activePage={page}
              onPageChange={(_, d) => {
                const next = Number(d.activePage);
                if (!Number.isInteger(next) || next < 1) {
                  return;
                }
                setPageInUrl(next, 'push');
              }}
              totalPages={data.total_pages}
            />
          </div>
        )}
      </div>
    </>
  );
};
