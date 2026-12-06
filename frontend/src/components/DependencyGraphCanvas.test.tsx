import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DependencyGraphCanvas from './DependencyGraphCanvas';

const fileGraphFixture = {
  repo_id: 1,
  level: 'file',
  file_id: null,
  symbol_id: null,
  total_files: 2,
  total_symbols: 5,
  total_edges: 1,
  nodes: [
    {
      id: 'file:10',
      level: 'file',
      label: 'api.py',
      subtitle: 'backend · 2 symbols',
      file_id: 10,
      file_path: 'backend/api.py',
      symbol_id: null,
      kind: 'file',
      start_line: null,
      end_line: null,
      symbol_count: 2,
      in_degree: 0,
      out_degree: 1,
      is_hotspot: false,
    },
    {
      id: 'file:11',
      level: 'file',
      label: 'service.py',
      subtitle: '3 symbols · hotspot',
      file_id: 11,
      file_path: 'backend/service.py',
      symbol_id: null,
      kind: 'file',
      start_line: null,
      end_line: null,
      symbol_count: 3,
      in_degree: 1,
      out_degree: 0,
      is_hotspot: true,
    },
  ],
  edges: [
    {
      id: 'file:10->11',
      source: 'file:10',
      target: 'file:11',
      kinds: ['CALLS'],
      weight: 2,
      confidence: 0.95,
      samples: [
        { source_name: 'endpoint_handler', target_name: 'compute_plan', kind: 'CALLS' },
      ],
    },
  ],
};

const functionGraphFixture = {
  repo_id: 1,
  level: 'function',
  file_id: 10,
  symbol_id: null,
  total_files: 2,
  total_symbols: 5,
  total_edges: 1,
  nodes: [
    {
      id: 'sym:101',
      level: 'function',
      label: 'endpoint_handler',
      subtitle: 'api.py:L10 · endpoint',
      file_id: 10,
      file_path: 'backend/api.py',
      symbol_id: 101,
      kind: 'endpoint',
      start_line: 10,
      end_line: 20,
      symbol_count: 1,
      in_degree: 0,
      out_degree: 1,
      is_hotspot: false,
    },
    {
      id: 'sym:102',
      level: 'function',
      label: 'compute_plan',
      subtitle: 'service.py:L5 · function',
      file_id: 11,
      file_path: 'backend/service.py',
      symbol_id: 102,
      kind: 'function',
      start_line: 5,
      end_line: 30,
      symbol_count: 1,
      in_degree: 1,
      out_degree: 0,
      is_hotspot: false,
    },
  ],
  edges: [
    {
      id: 'sym:101->102',
      source: 'sym:101',
      target: 'sym:102',
      kinds: ['CALLS'],
      weight: 1,
      confidence: 0.95,
      samples: [
        { source_name: 'endpoint_handler', target_name: 'compute_plan', kind: 'CALLS' },
      ],
    },
  ],
};

function renderGraph(props: Partial<React.ComponentProps<typeof DependencyGraphCanvas>> = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <DependencyGraphCanvas repoId={1} variant="full" {...props} />
    </QueryClientProvider>,
  );
}

describe('DependencyGraphCanvas', () => {
  it('renders file-level nodes with arrows and drills down to file functions', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(fileGraphFixture), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(functionGraphFixture), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { container } = renderGraph();

    const apiLabels = await screen.findAllByText('api.py');
    expect(apiLabels.length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('service.py').length).toBeGreaterThanOrEqual(1);
    expect(container.querySelectorAll('path[marker-end]').length).toBeGreaterThan(0);

    // Click api.py node
    fireEvent.click(apiLabels[0]);
    expect(await screen.findByText(/backend\/api\.py/, { selector: 'p' })).toBeInTheDocument();
    expect(screen.getByText(/endpoint_handler → compute_plan/)).toBeInTheDocument();

    // Drill into functions of api.py
    fireEvent.click(screen.getByRole('button', { name: /Drill into functions in this file/i }));

    await waitFor(() =>
      expect(screen.getAllByText('endpoint_handler').length).toBeGreaterThanOrEqual(1),
    );
    expect(screen.getAllByText('compute_plan').length).toBeGreaterThanOrEqual(1);
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining('/api/repos/1/graph?level=function&limit=45&file_id=10'),
      expect.any(Object),
    );
  });

  it('switches directly between File and Function view', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(fileGraphFixture), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ...functionGraphFixture, file_id: null }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    renderGraph();
    await screen.findAllByText('api.py');

    fireEvent.click(screen.getByRole('button', { name: /Functions \(Low-level\)/i }));
    await waitFor(() =>
      expect(screen.getAllByText('compute_plan').length).toBeGreaterThanOrEqual(1),
    );
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining('/api/repos/1/graph?level=function&limit=45'),
      expect.any(Object),
    );
  });
});
