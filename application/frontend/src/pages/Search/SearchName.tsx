import axios from 'axios';
import React, { useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';

import { LoadingAndErrorIndicator } from '../../components/LoadingAndErrorIndicator';
import { useEnvironment } from '../../hooks';
import { Document } from '../../types';
import { scrollMountToTop } from '../../utils';
import { groupBy } from '../../utils/document';
import { SearchResults } from './components/SearchResults';

const CRE = 'CRE';
const NODES = ['Standard', 'Tool', 'Code'];

export const SearchName = () => {
  const { searchTerm } = useParams<{ searchTerm: string }>();
  const { apiUrl } = useEnvironment();
  const [loading, setLoading] = useState<boolean>(false);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [error, setError] = useState<string | Object | null>(null);

  useEffect(() => {
    // Only the request for the current searchTerm may update state: when the
    // term changes, the cleanup below cancels the in-flight request and marks
    // it stale so a slower, earlier response cannot overwrite newer results.
    let isCurrent = true;
    const cancelSource = axios.CancelToken.source();

    scrollMountToTop();
    setLoading(true);
    axios
      .get(`${apiUrl}/text_search`, {
        params: { text: searchTerm },
        cancelToken: cancelSource.token,
      })
      .then(function (response) {
        if (!isCurrent) return;
        setError(null);
        setDocuments(response.data);
      })
      .catch(function (axiosError) {
        if (!isCurrent || axios.isCancel(axiosError)) return;
        // TODO: backend errors if no matches, should return
        //       proper error instead.
        if (axiosError.response.status === 404) {
          setError('No results match your search term');
        } else {
          setError(axiosError.response);
        }
      })
      .finally(() => {
        if (isCurrent) {
          setLoading(false);
        }
      });

    return () => {
      isCurrent = false;
      cancelSource.cancel();
    };
  }, [searchTerm]);

  const groupedByType = groupBy(documents, (doc) => doc.doctype);
  Object.keys(groupedByType).forEach((key) => {
    groupedByType[key] = groupedByType[key].sort((a, b) =>
      (a.name + a.section).localeCompare(b.name + b.section)
    );
  });
  const cres = groupedByType[CRE];

  let nodes;
  for (var NODE of NODES) {
    if (groupedByType[NODE]) {
      nodes = nodes ? nodes.concat(groupedByType[NODE]) : groupedByType[NODE];
    }
  }

  return (
    <div className="cre-page">
      <h1 className="standard-page__heading">
        Results matching : <i>{searchTerm}</i>
      </h1>
      <LoadingAndErrorIndicator loading={loading} error={error} />
      {!loading && !error && (
        <div className="ui grid">
          <div className="eight wide column">
            <h1 className="standard-page__heading">Matching CREs</h1>
            {cres && <SearchResults results={cres} />}
          </div>
          <div className="eight wide column">
            <h1 className="standard-page__heading">Matching sources</h1>
            {nodes && <SearchResults results={nodes} />}
          </div>
        </div>
      )}
    </div>
  );
};
