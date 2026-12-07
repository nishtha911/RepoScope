import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import BlastRadiusVisualizer from './BlastRadiusVisualizer';

const SYMBOLS = [
  {
    symbol_id: 1,
    name: 'compute',
    file_path: 'pkg/core.py',
    kind: 'function',
    depth: 0,
    weight: 1.0,
    seed_symbol_id: 1,
    relationship_path: [],
  },
  {
    symbol_id: 2,
    name: 'handle_request',
    file_path: 'pkg/api.py',
    kind: 'function',
    depth: 1,
    weight: 0.8,
    seed_symbol_id: 1,
    relationship_path: ['CALLS'],
  },
];

const EDGES = [{ source_id: 2, target_id: 1, kind: 'CALLS' }];

describe('BlastRadiusVisualizer', () => {
  it('renders ripple graph SVG and switches to impact heatmap', () => {
    const onInspect = vi.fn();
    render(<BlastRadiusVisualizer symbols={SYMBOLS} edges={EDGES} onInspectSymbol={onInspect} />);

    expect(screen.getByRole('img', { name: /Blast radius dependency graph/i })).toBeInTheDocument();
    expect(screen.getByText('D0 · MODIFIED')).toBeInTheDocument();
    expect(screen.getByText('D1 · RIPPLE')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /IMPACT HEATMAP/i }));
    expect(screen.getByText('pkg/api.py')).toBeInTheDocument();
    expect(screen.getByText('D1 · 80%')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /handle_request/i }));
    fireEvent.click(screen.getByRole('button', { name: /OPEN IN FULL GRAPH/i }));
    expect(onInspect).toHaveBeenCalledWith(2);
  });
});
