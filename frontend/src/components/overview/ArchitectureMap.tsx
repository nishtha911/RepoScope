import React, { useState } from 'react';
import { ExternalLink } from 'lucide-react';
import DependencyGraphCanvas from '../DependencyGraphCanvas';
import type { GraphLevel } from '../../api/graph';

interface ArchitectureMapProps {
  repoId: number;
  onOpenFullGraph?: (options?: {
    level?: GraphLevel;
    fileId?: number | null;
    symbolId?: number | null;
  }) => void;
  onInspectSymbol?: (symbolId: number) => void;
}

export const ArchitectureMap: React.FC<ArchitectureMapProps> = ({
  repoId,
  onOpenFullGraph,
  onInspectSymbol,
}) => {
  const [level, setLevel] = useState<GraphLevel>('file');

  return (
    <div className="reposcope-arch-card">
      <div className="reposcope-arch-card__header">
        <div>
          <h2 className="reposcope-arch-card__title">Architecture map</h2>
          <p className="reposcope-arch-card__subtitle">
            {level === 'file'
              ? 'File-level references across the repository.'
              : 'Function-level call graph across key symbols.'}
          </p>
        </div>

        <div className="dep-graph__segmented" role="group" aria-label="Architecture map view">
          <button
            type="button"
            className={`dep-graph__seg-btn ${level === 'file' ? 'dep-graph__seg-btn--active' : ''}`}
            onClick={() => setLevel('file')}
          >
            File view
          </button>
          <button
            type="button"
            className={`dep-graph__seg-btn ${level === 'function' ? 'dep-graph__seg-btn--active' : ''}`}
            onClick={() => setLevel('function')}
          >
            Function view
          </button>
        </div>
      </div>

      <DependencyGraphCanvas
        repoId={repoId}
        variant="overview"
        level={level}
        onLevelChange={setLevel}
        onOpenFullGraph={onOpenFullGraph}
        onInspectSymbol={onInspectSymbol}
      />

      <div className="reposcope-arch-card__footer">
        <span className="reposcope-arch-card__subtitle">
          Click any node to inspect connections
        </span>
        <button
          type="button"
          className="reposcope-arch-card__full-link"
          onClick={() => onOpenFullGraph?.({ level })}
        >
          <span>Open full graph</span>
          <ExternalLink size={13} strokeWidth={1.75} />
        </button>
      </div>
    </div>
  );
};

export default ArchitectureMap;
