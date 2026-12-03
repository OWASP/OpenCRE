import './commonRequirementEnumeration.scss';

import axios from 'axios';
import React, { useEffect, useMemo, useState } from 'react';
import { useLocation, useParams } from 'react-router-dom';
import { Icon } from 'semantic-ui-react';

import { DocumentNode } from '../../components/DocumentNode';
import { ClearFilterButton, FilterButton } from '../../components/FilterButton/FilterButton';
import { LoadingAndErrorIndicator } from '../../components/LoadingAndErrorIndicator';
import { DOCUMENT_TYPES } from '../../const';
import { useEnvironment } from '../../hooks';
import { applyFilters, filterContext } from '../../hooks/applyFilters';
import { Document } from '../../types';
import { groupLinksByType, scrollMountToTop } from '../../utils';
import { getDocumentDisplayName, getDocumentTypeText, orderLinksByType } from '../../utils/document';

const MAX_LENGTH_FOR_AUTO_EXPAND = 5;

export const CommonRequirementEnumeration = () => {
  const { id } = useParams<{ id: string }>();
  const { search } = useLocation();
  const { apiUrl } = useEnvironment();
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | Object | null>(null);
  const [data, setData] = useState<Document | null>();
  const [showAll, setShowAll] = useState<Record<string, boolean>>({});
  const source = useMemo(() => {
    const sourceParam = new URLSearchParams(search).get('source');
    return sourceParam && sourceParam.trim().length > 0 ? sourceParam : null;
  }, [search]);
  const name = useMemo(() => {
    const nameParam = new URLSearchParams(search).get('name');
    return nameParam && nameParam.trim().length > 0 ? nameParam : null;
  }, [search]);

  useEffect(() => {
    let ignore = false;
    setLoading(true);
    setShowAll({});
    scrollMountToTop();

    const requestParams: Record<string, string> = {};
    if (source) {
      requestParams.source = source;
    }
    if (name) {
      requestParams.name = name;
    }
    const config = Object.keys(requestParams).length > 0 ? { params: requestParams } : undefined;
    axios
      .get(`${apiUrl}/id/${id}`, config)
      .then(function (response) {
        if (ignore) {
          return;
        }
        setError(null);
        setData(response?.data?.data);
      })
      .catch(function (axiosError) {
        if (ignore) {
          return;
        }
        if (axiosError?.response?.status === 404) {
          setError('CRE does not exist in the DB, please check your search parameters');
        } else {
          setError(axiosError?.response ?? 'Failed to fetch CRE');
        }
      })
      .finally(() => {
        if (ignore) {
          return;
        }
        setLoading(false);
      });

    return () => {
      ignore = true;
    };
  }, [id, name, source, apiUrl]);

  const cre = data;
  let filteredCRE;
  if (cre != undefined) {
    filteredCRE = applyFilters(JSON.parse(JSON.stringify(cre))); // dirty deepcopy
  }
  const currentUrlParams = useMemo(() => new URLSearchParams(search), [search]);
  let display: Document;
  display = currentUrlParams.get('applyFilters') === 'true' ? filteredCRE : cre;

  const linksByType = useMemo(() => (display ? orderLinksByType(groupLinksByType(display)) : {}), [display]);
  return (
    <div className="cre-page">
      <LoadingAndErrorIndicator loading={loading} error={error} />
      {!loading && !error && display && (
        <>
          <h4 className="cre-page__heading">{display.name}</h4>
          <h5 className="cre-page__sub-heading">ID: {display.id}</h5>
          <div className="cre-page__description">{display.description}</div>
          {display && display.hyperlink && (
            <>
              <span>Reference: </span>
              <a href={display?.hyperlink} target="_blank" rel="noopener noreferrer">
                {' '}
                {display.hyperlink}
              </a>
              <a
                href={display?.hyperlink}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Open reference in new tab"
              >
                <Icon name="external" />
              </a>
            </>
          )}

          {currentUrlParams.get('applyFilters') === 'true' ? (
            <div className="cre-page__filters">
              Filtering on:{' '}
              {currentUrlParams.getAll('filters').map((filter) => (
                <b key={filter}>{filter.replace('s:', '').replace('c:', '')}, </b>
              ))}
              <ClearFilterButton />
            </div>
          ) : (
            ''
          )}
          <div className="cre-page__links-container">
            {Object.keys(linksByType).length > 0 &&
              Object.entries(linksByType).map(([type, links]) => {
                const sortedResults = links.sort((a, b) =>
                  getDocumentDisplayName(a.document).localeCompare(getDocumentDisplayName(b.document))
                );
                const allLinksAreCres =
                  sortedResults.length > 0 &&
                  sortedResults.every((link) => link.document.doctype === DOCUMENT_TYPES.TYPE_CRE);
                const visibleResults =
                  allLinksAreCres || showAll[type]
                    ? sortedResults
                    : sortedResults.slice(0, MAX_LENGTH_FOR_AUTO_EXPAND);
                return (
                  <div className="cre-page__links" key={type}>
                    <div className="cre-page__links-eader">
                      <b>Which {getDocumentTypeText(type, links[0].document.doctype)}</b>:
                      {/* Risk of mixed doctype in here causing odd output */}
                    </div>
                    {visibleResults.map((link, i) => (
                      <div
                        key={i}
                        className="accordion ui fluid styled cre-page__links-container"
                        style={{ marginBottom: '4px' }}
                      >
                        <DocumentNode node={link.document} linkType={type} />
                        <FilterButton document={link.document} />
                      </div>
                    ))}
                    {!allLinksAreCres && sortedResults.length > MAX_LENGTH_FOR_AUTO_EXPAND && (
                      <button
                        onClick={() => setShowAll((prev) => ({ ...prev, [type]: !prev[type] }))}
                        style={{ marginTop: '8px', cursor: 'pointer' }}
                      >
                        {showAll[type] ? 'Show less ▲' : 'Show more ▼'}
                      </button>
                    )}
                  </div>
                );
              })}
          </div>
        </>
      )}
    </div>
  );
};
