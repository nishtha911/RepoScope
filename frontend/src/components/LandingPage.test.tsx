import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import LandingPage from './LandingPage';

function renderWithQuery(onSelectRepository = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    onSelectRepository,
    ...render(
      <QueryClientProvider client={client}>
        <LandingPage onSelectRepository={onSelectRepository} />
      </QueryClientProvider>,
    ),
  };
}

describe('LandingPage', () => {
  it('lists previously indexed repositories and opens one when clicked', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify([
          {
            id: 33,
            url: 'https://github.com/nishtha911/reposcope',
            name: 'nishtha911/reposcope',
            status: 'ready',
            head_sha: 'a8745347579eda59787f18ee1faf5174d37ec6ce',
            snapshot_id: 9,
            file_count: 42,
            symbol_count: 310,
            indexed_at: '2026-12-06T00:00:00Z',
            ingestion_job_id: 11,
            ingestion_status: 'succeeded',
            ingestion_progress_percent: 100,
            ingestion_stage: 'ready',
            ingestion_error: null,
            total_chunks: 100,
            embedded_chunks: 100,
            embedding_status: 'succeeded',
            embedding_progress_percent: 100,
            embedding_error: null,
          },
        ]),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const { onSelectRepository } = renderWithQuery();

    expect(await screen.findByText('nishtha911/reposcope')).toBeInTheDocument();
    expect(screen.getByText('READY')).toBeInTheDocument();
    expect(screen.getByText(/42 files · 310 symbols/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /OPEN/i }));
    expect(onSelectRepository).toHaveBeenCalledWith(33);
  });

  it('queues re-index for an existing repository and opens its workspace', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 33,
              url: 'https://github.com/nishtha911/reposcope',
              name: 'nishtha911/reposcope',
              status: 'ready',
              head_sha: 'a8745347579eda59787f18ee1faf5174d37ec6ce',
              snapshot_id: 9,
              file_count: 42,
              symbol_count: 310,
              indexed_at: '2026-12-06T00:00:00Z',
              ingestion_job_id: 11,
              ingestion_status: 'succeeded',
              ingestion_progress_percent: 100,
              ingestion_stage: 'ready',
              ingestion_error: null,
              total_chunks: 100,
              embedded_chunks: 100,
              embedding_status: 'succeeded',
              embedding_progress_percent: 100,
              embedding_error: null,
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            repo_id: 33,
            status: 'pending',
            message: 'Re-indexing queued; ingestion job 91 is queued',
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { onSelectRepository } = renderWithQuery();

    await screen.findByText('nishtha911/reposcope');
    fireEvent.click(screen.getByRole('button', { name: /RE-INDEX/i }));

    await waitFor(() => expect(onSelectRepository).toHaveBeenCalledWith(33));
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/api/repos/33/reindex',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('submits reindex=true when the re-index checkbox is enabled', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify([]), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            repo_id: 44,
            status: 'pending',
            message: 'Re-indexing queued; ingestion job 12 is queued',
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { onSelectRepository } = renderWithQuery();

    await screen.findByText(/No repositories have been indexed yet/i);
    fireEvent.change(screen.getByLabelText(/GitHub repository URL/i), {
      target: { value: 'https://github.com/nishtha911/RepoScope' },
    });
    fireEvent.click(screen.getByLabelText(/Re-index from latest commit/i));
    fireEvent.click(screen.getByRole('button', { name: /CONNECT REPOSITORY/i }));

    await waitFor(() => expect(onSelectRepository).toHaveBeenCalledWith(44));
    const [, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      url: 'https://github.com/nishtha911/RepoScope',
      reindex: true,
    });
  });

  it('shows progress bar and calls /cancel when STOP is clicked for a running repo', async () => {
    const runningRepo = {
      id: 42,
      url: 'https://github.com/django/django',
      name: 'django/django',
      status: 'pending',
      head_sha: null,
      snapshot_id: null,
      file_count: 0,
      symbol_count: 0,
      indexed_at: null,
      ingestion_job_id: 47,
      ingestion_status: 'running',
      ingestion_progress_percent: 38,
      ingestion_stage: 'parsing',
      ingestion_error: null,
      total_chunks: 0,
      embedded_chunks: 0,
      embedding_status: null,
      embedding_progress_percent: 0,
      embedding_error: null,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify([runningRepo]), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ repo_id: 42, status: 'pending', message: 'Stopped indexing job 47' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([{ ...runningRepo, ingestion_status: 'failed', ingestion_stage: 'stopped', ingestion_error: 'Stopped by user' }]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);

    renderWithQuery();

    expect(await screen.findByText(/parsing · 38%/i)).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '38');

    fireEvent.click(screen.getByRole('button', { name: /^STOP$/i }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenNthCalledWith(
        2,
        '/api/repos/42/cancel',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
    expect(await screen.findByText(/Stopped by user/i)).toBeInTheDocument();
  });

  it('shows background embedding progress and non-blocking failure notice when graph is ready', async () => {
    const baseRepo = {
      id: 42,
      url: 'https://github.com/django/django',
      name: 'django/django',
      status: 'ready',
      head_sha: 'abc1234',
      snapshot_id: 9,
      file_count: 1500,
      symbol_count: 12000,
      indexed_at: '2026-12-06T00:00:00Z',
      ingestion_job_id: 47,
      ingestion_status: 'succeeded',
      ingestion_progress_percent: 100,
      ingestion_stage: 'ready',
      ingestion_error: null,
      total_chunks: 1000,
      embedded_chunks: 250,
      embedding_status: 'running',
      embedding_progress_percent: 25,
      embedding_error: null,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify([baseRepo]), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ repo_id: 42, status: 'ready', message: 'Stopped embedding job 55' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              ...baseRepo,
              embedding_status: 'failed',
              embedding_error: 'Gemini quota exceeded',
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);

    renderWithQuery();

    expect(await screen.findByText(/embedding · 250 \/ 1000 \(25%\)/i)).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');

    fireEvent.click(screen.getByRole('button', { name: /^STOP$/i }));

    expect(await screen.findByText(/Embeddings paused\/failed \(250\/1000\)/i)).toBeInTheDocument();
    expect(screen.getByText(/graph & lexical search work normally/i)).toBeInTheDocument();
  });
});
