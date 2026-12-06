import { useState } from 'react';
import { ArrowLeft, GitBranch } from 'lucide-react';
import DependencyGraphCanvas from './DependencyGraphCanvas';
import SymbolDetail from './SymbolDetail';
import type { GraphLevel } from '../api/graph';

interface DependencyGraphScreenProps {
  repoId: number;
  repoName: string;
  initialLevel?: GraphLevel;
  initialFileId?: number | null;
  inspectedSymbolId: number | null;
  onSelectSymbol: (symbolId: number | null) => void;
  onBackToOverview: () => void;
}

export default function DependencyGraphScreen({
  repoId,
  repoName,
  initialLevel = 'file',
  initialFileId = null,
  inspectedSymbolId,
  onSelectSymbol,
  onBackToOverview,
}: DependencyGraphScreenProps) {
  const [level, setLevel] = useState<GraphLevel>(initialLevel);
  const [fileId, setFileId] = useState<number | null>(initialFileId);
  const [focusSymbolId, setFocusSymbolId] = useState<number | null>(null);
  const [showSymbolDetail, setShowSymbolDetail] = useState<boolean>(
    inspectedSymbolId !== null && inspectedSymbolId > 0,
  );

  if (showSymbolDetail && inspectedSymbolId !== null && inspectedSymbolId > 0) {
    return (
      <div className="dep-graph">
        <div className="dep-graph__toolbar">
          <div className="dep-graph__toolbar-group">
            <button
              type="button"
              className="bauhaus-btn"
              onClick={() => setShowSymbolDetail(false)}
            >
              <ArrowLeft size={14} /> Back to project dependency graph
            </button>
            <button
              type="button"
              className="bauhaus-btn-invert"
              onClick={() => {
                setLevel('function');
                setFileId(null);
                setFocusSymbolId(inspectedSymbolId);
                setShowSymbolDetail(false);
              }}
            >
              <GitBranch size={14} /> Show neighborhood in graph
            </button>
          </div>
        </div>
        <SymbolDetail
          symbolId={inspectedSymbolId}
          repoId={repoId}
          repoName={repoName}
          onSelectSymbol={(id) => onSelectSymbol(id)}
          onBackToOverview={onBackToOverview}
        />
      </div>
    );
  }

  return (
    <section aria-labelledby="dependency-graph-heading">
      <header className="reposcope-page-header">
        <div>
          <span className="reposcope-eyebrow">CODEBASE GRAPH // INTERACTIVE MAP</span>
          <h1 id="dependency-graph-heading" className="reposcope-page-title">
            Dependency graph
          </h1>
          <p className="reposcope-page-subtitle">
            Trace higher-level file references and lower-level function call arrows across{' '}
            {repoName}.
          </p>
        </div>
      </header>

      <DependencyGraphCanvas
        repoId={repoId}
        variant="full"
        level={level}
        onLevelChange={setLevel}
        fileId={fileId}
        onFileIdChange={setFileId}
        symbolId={focusSymbolId}
        onSymbolIdChange={setFocusSymbolId}
        onInspectSymbol={(symId) => {
          onSelectSymbol(symId);
          setShowSymbolDetail(true);
        }}
      />
    </section>
  );
}
