import { act, fireEvent, render } from '@testing-library/react';
import axios from 'axios';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';

import { GapAnalysis } from './GapAnalysis';

jest.mock('../../hooks/useEnvironment', () => ({
  useEnvironment: () => ({ name: 'test', apiUrl: '/rest/v1' }),
}));

jest.mock('../../utils', () => ({
  getDocumentDisplayName: (document: { name?: string }) => document.name ?? '',
}));

jest.mock('../../utils/document', () => ({
  getInternalUrl: () => '#',
}));

jest.mock('axios');

const mockGet = axios.get as jest.Mock;
const jobResultsUrl = '/rest/v1/ma_job_results?id=job-123';

const mockResultPayload = (name = 'Analysis Result', extra = 0) => ({
  data: {
    result: {
      resultKey: {
        start: { doctype: 'standard', name },
        paths: {},
        extra,
      },
    },
  },
});

const mockWeakLinksPayload = () => ({
  data: {
    result: {
      paths: {
        weakLink: {
          end: { id: 'weak-link', doctype: 'standard', name: 'Weak Link Result' },
          score: 6,
          path: [],
        },
      },
    },
  },
});

const renderGapAnalysis = () =>
  render(
    <MemoryRouter initialEntries={['/map_analysis?base=ASVS&compare=CWE']}>
      <GapAnalysis />
    </MemoryRouter>
  );

const flushPromises = async () => {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
};

const pollRequests = (url = jobResultsUrl) => mockGet.mock.calls.filter(([calledUrl]) => calledUrl === url);

describe('GapAnalysis background job polling', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockGet.mockReset();
    mockGet.mockImplementation((url: string) => {
      if (url === '/rest/v1/ga_standards') {
        return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
      }
      if (url.startsWith('/rest/v1/map_analysis?')) {
        return Promise.resolve({ data: { job_id: 'job-123' } });
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });
  });

  afterEach(() => {
    jest.clearAllTimers();
    jest.useRealTimers();
    jest.clearAllMocks();
  });

  it('stops polling and displays the error on a terminal HTTP 500 job failure', async () => {
    const { container } = renderGapAnalysis();
    await flushPromises();

    expect(mockGet).toHaveBeenCalledWith('/rest/v1/map_analysis?standard=ASVS&standard=CWE');
    expect(container.querySelector('.ui.loader')).not.toBeNull();

    mockGet.mockImplementation((url: string) => {
      if (url === jobResultsUrl) {
        return Promise.reject({
          response: { status: 500, data: { message: 'Background job failed' } },
        });
      }
      return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
    });

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Background job failed');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(20000);
      await Promise.resolve();
    });
    expect(pollRequests()).toHaveLength(1);
  });

  it('stops polling and displays the error on a terminal HTTP 404 response', async () => {
    const { container } = renderGapAnalysis();
    await flushPromises();

    mockGet.mockImplementation((url: string) => {
      if (url === jobResultsUrl) {
        return Promise.reject({
          message: 'Request failed with status code 404',
          response: { status: 404, data: 'Resource Not found' },
        });
      }
      return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
    });

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Request failed with status code 404');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(20000);
      await Promise.resolve();
    });
    expect(pollRequests()).toHaveLength(1);
  });

  it('retries after a transient HTTP 503 error and clears the error once results arrive', async () => {
    const { container } = renderGapAnalysis();
    await flushPromises();

    let attempts = 0;
    mockGet.mockImplementation((url: string) => {
      if (url === jobResultsUrl) {
        attempts += 1;
        if (attempts === 1) {
          return Promise.reject({
            response: { status: 503, data: { message: 'Job queue unavailable' } },
          });
        }
        return Promise.resolve(mockResultPayload('Recovered Result'));
      }
      return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
    });

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Job queue unavailable');
    expect(container.querySelector('.ui.loader')).not.toBeNull();
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Recovered Result');
    expect(container.textContent).not.toContain('Job queue unavailable');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(pollRequests()).toHaveLength(2);

    await act(async () => {
      jest.advanceTimersByTime(20000);
      await Promise.resolve();
    });
    expect(pollRequests()).toHaveLength(2);
  });

  it('retries after a transient network error without an HTTP response and recovers', async () => {
    const { container } = renderGapAnalysis();
    await flushPromises();

    let attempts = 0;
    mockGet.mockImplementation((url: string) => {
      if (url === jobResultsUrl) {
        attempts += 1;
        if (attempts === 1) {
          return Promise.reject(new Error('Network unavailable'));
        }
        return Promise.resolve(mockResultPayload('Recovered After Network Drop'));
      }
      return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
    });

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Network unavailable');
    expect(container.querySelector('.ui.loader')).not.toBeNull();
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Recovered After Network Drop');
    expect(container.textContent).not.toContain('Network unavailable');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(pollRequests()).toHaveLength(2);
  });

  it('stops polling and displays results after a successful response', async () => {
    const { container } = renderGapAnalysis();
    await flushPromises();

    mockGet.mockImplementation((url: string) => {
      if (url === jobResultsUrl) {
        return Promise.resolve(mockResultPayload('Analysis Result'));
      }
      return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
    });

    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Analysis Result');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(20000);
      await Promise.resolve();
    });
    expect(pollRequests()).toHaveLength(1);
  });

  it('renders a cached result without polling and clears the previous job error', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url === '/rest/v1/ga_standards') {
        return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
      }
      if (url === '/rest/v1/map_analysis?standard=ASVS&standard=CWE') {
        return Promise.resolve({ data: { job_id: 'job-123' } });
      }
      if (url === jobResultsUrl) {
        return Promise.reject({
          response: { status: 500, data: { message: 'Background job failed' } },
        });
      }
      if (url === '/rest/v1/map_analysis?standard=ASVS&standard=NIST') {
        return Promise.resolve(mockResultPayload('Cached Result'));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    const { container, getAllByText } = renderGapAnalysis();
    await flushPromises();
    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    expect(container.textContent).toContain('Background job failed');

    fireEvent.click(getAllByText('NIST')[1]);
    await flushPromises();
    expect(container.textContent).toContain('Cached Result');
    expect(container.textContent).not.toContain('Background job failed');
    expect(container.querySelector('.ui.loader')).toBeNull();

    await act(async () => {
      jest.advanceTimersByTime(30000);
    });
    expect(mockGet.mock.calls.filter(([url]) => url.includes('/ma_job_results?'))).toHaveLength(1);
  });

  it.each(['failure', 'success'])('ignores a late %s from an obsolete job', async (outcome) => {
    let resolveJobA!: (result: unknown) => void;
    let rejectJobA!: (reason?: unknown) => void;
    const jobAPromise = new Promise((resolve, reject) => {
      resolveJobA = resolve;
      rejectJobA = reject;
    });

    let startJobB!: (result: unknown) => void;
    const jobBStart = new Promise((resolve) => {
      startJobB = resolve;
    });

    mockGet.mockImplementation((url: string) => {
      if (url === '/rest/v1/ga_standards') {
        return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
      }
      if (url === '/rest/v1/map_analysis?standard=ASVS&standard=CWE') {
        return Promise.resolve({ data: { job_id: 'job-A' } });
      }
      if (url === '/rest/v1/map_analysis?standard=ASVS&standard=NIST') {
        return jobBStart;
      }
      if (url === '/rest/v1/ma_job_results?id=job-A') {
        return jobAPromise;
      }
      if (url === '/rest/v1/ma_job_results?id=job-B') {
        return Promise.resolve(mockResultPayload('Job B Result'));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    const { container, getAllByText } = renderGapAnalysis();
    await flushPromises();

    // Trigger job-A's poll so its request is in flight
    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
    });
    expect(pollRequests('/rest/v1/ma_job_results?id=job-A')).toHaveLength(1);

    // Switch Compare standard to NIST so job-B becomes active
    const nistOptions = getAllByText('NIST');
    fireEvent.click(nistOptions[1]);
    await flushPromises();

    // Exercise both a confirmed replacement job and a replacement still being requested.
    if (outcome === 'failure') {
      await act(async () => {
        startJobB({ data: { job_id: 'job-B' } });
      });
    }

    await act(async () => {
      if (outcome === 'failure') {
        rejectJobA({ response: { status: 500, data: { message: 'Job A failed' } } });
      } else {
        resolveJobA(mockResultPayload('Obsolete Job A Result'));
      }
      await Promise.resolve();
      await Promise.resolve();
    });

    // Job A's failure must not show an error or clear Job B's loader/polling
    expect(container.textContent).not.toContain('Job A failed');
    expect(container.textContent).not.toContain('Obsolete Job A Result');
    expect(container.querySelector('.ui.loader')).not.toBeNull();

    if (outcome === 'success') {
      await act(async () => {
        startJobB({ data: { job_id: 'job-B' } });
      });
    }

    // Next tick should poll Job B and render its result
    await act(async () => {
      jest.advanceTimersByTime(10000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(pollRequests('/rest/v1/ma_job_results?id=job-A')).toHaveLength(1);
    expect(pollRequests('/rest/v1/ma_job_results?id=job-B')).toHaveLength(1);
    expect(container.textContent).toContain('Job B Result');
    expect(container.querySelector('.ui.loader')).toBeNull();
  });

  it('does not overlap polls and resumes after a status-only response', async () => {
    let finishPoll!: (result: unknown) => void;
    const firstPoll = new Promise((resolve) => {
      finishPoll = resolve;
    });

    const { container } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockReturnValueOnce(firstPoll).mockResolvedValueOnce(mockResultPayload());

    await act(async () => {
      jest.advanceTimersByTime(35000);
    });
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      finishPoll({ data: { status: 'started' } });
    });
    expect(container.querySelector('.ui.loader')).not.toBeNull();

    await act(async () => {
      jest.advanceTimersByTime(4999);
    });
    expect(pollRequests()).toHaveLength(1);

    await act(async () => {
      jest.advanceTimersByTime(1);
    });
    expect(pollRequests()).toHaveLength(2);
    expect(container.textContent).toContain('Analysis Result');
  });

  it.each(['failure', 'success'])(
    'ignores a late initial request %s after the replacement succeeds',
    async (outcome) => {
      let resolveInitial!: (result: unknown) => void;
      let rejectInitial!: (reason: Error) => void;
      const initialRequest = new Promise((resolve, reject) => {
        resolveInitial = resolve;
        rejectInitial = reject;
      });
      mockGet.mockImplementation((url: string) => {
        if (url === '/rest/v1/ga_standards') {
          return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
        }
        if (url === '/rest/v1/map_analysis?standard=ASVS&standard=CWE') {
          return initialRequest;
        }
        return Promise.resolve(mockResultPayload('Replacement Result'));
      });

      const { container, getAllByText } = renderGapAnalysis();
      await flushPromises();
      fireEvent.click(getAllByText('NIST')[1]);
      await flushPromises();

      await act(async () => {
        if (outcome === 'failure') {
          rejectInitial(new Error('Obsolete initial error'));
        } else {
          resolveInitial(mockResultPayload('Obsolete initial result'));
        }
      });

      expect(container.textContent).toContain('Replacement Result');
      expect(container.textContent).not.toContain('Obsolete initial');
      expect(container.querySelector('.ui.loader')).toBeNull();
    }
  );

  it.each(['NIST', '', 'ASVS'])(
    'clears a failed job error when Compare changes to "%s"',
    async (selection) => {
      const { container } = renderGapAnalysis();
      await flushPromises();
      mockGet.mockRejectedValueOnce({
        response: { status: 500, data: { message: 'Previous job failed' } },
      });
      await act(async () => {
        jest.advanceTimersByTime(10000);
      });
      expect(container.textContent).toContain('Previous job failed');

      const previousRequestCount = mockGet.mock.calls.length;
      const compareDropdown = container.querySelectorAll('.ui.dropdown')[1];
      const option = Array.from(compareDropdown.querySelectorAll('.menu .item')).find(
        (item) => item.textContent === selection
      );
      expect(option).toBeDefined();
      fireEvent.click(option!);
      await flushPromises();

      expect(container.textContent).not.toContain('Previous job failed');
      if (selection === 'NIST') {
        expect(container.querySelector('.ui.loader')).not.toBeNull();
        expect(mockGet).toHaveBeenLastCalledWith('/rest/v1/map_analysis?standard=ASVS&standard=NIST');
      } else {
        expect(container.querySelector('.ui.loader')).toBeNull();
        expect(mockGet.mock.calls).toHaveLength(previousRequestCount);
        expect(jest.getTimerCount()).toBe(0);
      }
    }
  );

  it('preserves a standards-loading error when analysis succeeds and the selection changes', async () => {
    mockGet.mockRejectedValueOnce({
      response: { data: { message: 'Standards unavailable' } },
    });
    const { container } = renderGapAnalysis();
    await flushPromises();
    expect(container.textContent).toContain('Standards unavailable');

    mockGet.mockResolvedValueOnce(mockResultPayload());
    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    expect(container.textContent).toContain('Analysis Result');
    expect(container.textContent).toContain('Standards unavailable');

    // The empty option remains available even though standards could not be loaded.
    fireEvent.click(container.querySelectorAll('.ui.dropdown')[1].querySelector('.menu .item')!);
    await flushPromises();
    expect(container.textContent).toContain('Standards unavailable');
    expect(container.querySelector('.ui.loader')).toBeNull();
  });

  it.each(['success', 'failure'])('ignores an in-flight poll %s after unmount', async (outcome) => {
    let resolvePoll!: (result: unknown) => void;
    let rejectPoll!: (reason: Error) => void;
    const pendingPoll = new Promise((resolve, reject) => {
      resolvePoll = resolve;
      rejectPoll = reject;
    });
    const { unmount } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockReturnValueOnce(pendingPoll);
    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    expect(pollRequests()).toHaveLength(1);
    unmount();

    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    try {
      await act(async () => {
        if (outcome === 'success') resolvePoll(mockResultPayload());
        else rejectPoll(new Error('Late polling error'));
      });
      await act(async () => {
        jest.advanceTimersByTime(30000);
      });
      expect(consoleError).not.toHaveBeenCalled();
      expect(jest.getTimerCount()).toBe(0);
      expect(pollRequests()).toHaveLength(1);
    } finally {
      consoleError.mockRestore();
    }
  });

  it('bounds polling requests and retries after a timeout without overlapping polls', async () => {
    let timeoutPoll!: (reason: unknown) => void;
    const stalledPoll = new Promise((resolve, reject) => {
      timeoutPoll = reject;
    });
    const { container } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockReturnValueOnce(stalledPoll).mockResolvedValueOnce(mockResultPayload('Timeout Recovery'));

    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    expect(mockGet).toHaveBeenLastCalledWith(jobResultsUrl, expect.objectContaining({ timeout: 30000 }));

    await act(async () => {
      jest.advanceTimersByTime(30000);
    });
    expect(pollRequests()).toHaveLength(1);

    // Axios rejects when its request timeout expires; the mock does not run its adapter.
    await act(async () => {
      timeoutPoll({ code: 'ECONNABORTED', message: 'timeout of 30000ms exceeded' });
    });
    expect(container.textContent).toContain('timeout of 30000ms exceeded');
    expect(container.querySelector('.ui.loader')).not.toBeNull();

    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    expect(pollRequests()).toHaveLength(2);
    expect(container.textContent).toContain('Timeout Recovery');
    expect(container.textContent).not.toContain('timeout of 30000ms exceeded');
    expect(container.querySelector('.ui.loader')).toBeNull();
    await act(async () => {
      jest.advanceTimersByTime(20000);
    });
    expect(pollRequests()).toHaveLength(2);
  });

  it('ignores a polling timeout after a replacement comparison succeeds', async () => {
    let timeoutPoll!: (reason: unknown) => void;
    const stalledPoll = new Promise((resolve, reject) => {
      timeoutPoll = reject;
    });
    const { container, getAllByText } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockReturnValueOnce(stalledPoll);
    await act(async () => {
      jest.advanceTimersByTime(10000);
    });
    mockGet.mockResolvedValueOnce(mockResultPayload('Replacement Result'));
    fireEvent.click(getAllByText('NIST')[1]);
    await flushPromises();

    await act(async () => {
      timeoutPoll({ code: 'ECONNABORTED', message: 'Obsolete polling timeout' });
    });
    expect(container.textContent).toContain('Replacement Result');
    expect(container.textContent).not.toContain('Obsolete polling timeout');
    expect(container.querySelector('.ui.loader')).toBeNull();
    expect(jest.getTimerCount()).toBe(0);
  });

  it.each(['replacement', 'revisited'])(
    'ignores obsolete weak links for a %s comparison with overlapping result keys',
    async (selection) => {
      let finishWeakLinks!: (result: unknown) => void;
      const pendingWeakLinks = new Promise((resolve) => {
        finishWeakLinks = resolve;
      });
      mockGet.mockImplementation((url: string) => {
        if (url === '/rest/v1/ga_standards') {
          return Promise.resolve({ data: ['ASVS', 'CWE', 'NIST'] });
        }
        if (url === '/rest/v1/map_analysis?standard=ASVS&standard=CWE') {
          return Promise.resolve(mockResultPayload('Comparison A', 1));
        }
        if (url === '/rest/v1/map_analysis?standard=ASVS&standard=NIST') {
          return Promise.resolve(mockResultPayload('Comparison B', 1));
        }
        if (url === '/rest/v1/map_analysis_weak_links?standard=ASVS&standard=CWE&key=resultKey') {
          return pendingWeakLinks;
        }
        return Promise.reject(new Error(`Unexpected request: ${url}`));
      });

      const { container, getByText, getAllByText } = renderGapAnalysis();
      await flushPromises();
      fireEvent.click(getByText('Show average and weak links (1)'));
      expect(mockGet).toHaveBeenLastCalledWith(
        '/rest/v1/map_analysis_weak_links?standard=ASVS&standard=CWE&key=resultKey'
      );
      fireEvent.click(getAllByText('NIST')[1]);
      await flushPromises();
      expect(container.textContent).toContain('Comparison B');

      if (selection === 'revisited') {
        fireEvent.click(getAllByText('CWE')[1]);
        await flushPromises();
        expect(container.textContent).toContain('Comparison A');
      }
      await act(async () => {
        finishWeakLinks(mockWeakLinksPayload());
      });
      expect(container.textContent).not.toContain('Weak Link Result');
      expect(getByText('Show average and weak links (1)')).toBeTruthy();

      // A fresh response for the current comparison must still be accepted.
      mockGet.mockResolvedValueOnce(mockWeakLinksPayload());
      fireEvent.click(getByText('Show average and weak links (1)'));
      await flushPromises();
      expect(container.textContent).toContain('Weak Link Result');
      expect(container.textContent).not.toContain('Show average and weak links (1)');
    }
  );

  it('merges weak links into the active comparison while preserving its existing result', async () => {
    mockGet
      .mockResolvedValueOnce({ data: ['ASVS', 'CWE', 'NIST'] })
      .mockResolvedValueOnce(mockResultPayload('Active Comparison', 1));
    const { container, getByText } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockResolvedValueOnce(mockWeakLinksPayload());
    fireEvent.click(getByText('Show average and weak links (1)'));
    await flushPromises();

    expect(container.textContent).toContain('Active Comparison');
    expect(container.textContent).toContain('Weak Link Result');
    expect(container.textContent).not.toContain('Show average and weak links (1)');
  });

  it('ignores a weak-link response after unmount', async () => {
    let finishWeakLinks!: (result: unknown) => void;
    const pendingWeakLinks = new Promise((resolve) => {
      finishWeakLinks = resolve;
    });
    mockGet
      .mockResolvedValueOnce({ data: ['ASVS', 'CWE', 'NIST'] })
      .mockResolvedValueOnce(mockResultPayload('Active Comparison', 1));
    const { unmount, getByText } = renderGapAnalysis();
    await flushPromises();
    mockGet.mockReturnValueOnce(pendingWeakLinks);
    fireEvent.click(getByText('Show average and weak links (1)'));
    unmount();

    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    try {
      await act(async () => {
        finishWeakLinks(mockWeakLinksPayload());
      });
      expect(consoleError).not.toHaveBeenCalled();
      expect(jest.getTimerCount()).toBe(0);
    } finally {
      consoleError.mockRestore();
    }
  });

  it('does not start polling when a job is returned after unmount', async () => {
    let startJob!: (result: unknown) => void;
    const pendingJob = new Promise((resolve) => {
      startJob = resolve;
    });
    mockGet.mockResolvedValueOnce({ data: ['ASVS', 'CWE'] }).mockReturnValueOnce(pendingJob);

    const { unmount } = renderGapAnalysis();
    await flushPromises();
    unmount();

    await act(async () => {
      startJob({ data: { job_id: 'job-123' } });
    });
    await act(async () => {
      jest.advanceTimersByTime(30000);
    });
    expect(jest.getTimerCount()).toBe(0);
    expect(pollRequests()).toHaveLength(0);
  });
});
