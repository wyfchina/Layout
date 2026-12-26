import { useEffect } from 'react';

import { BottomDrawer } from './components/BottomDrawer';
import { CanvasStage } from './components/CanvasStage';
import { CaseAuthoringDialogs } from './components/CaseAuthoringDialogs';
import { CloneDialog } from './components/CloneDialog';
import { DeleteConfirmDialog } from './components/DeleteConfirmDialog';
import { DiagDrawer } from './components/DiagDrawer';
import { DxfExportDialog } from './components/DxfExportDialog';
import { DxfImportDialog } from './components/DxfImportDialog';
import { ElementDialogs } from './components/ElementDialogs';
import { FloorplanDialog } from './components/FloorplanDialog';
import { Inspector } from './components/Inspector';
import { LeftRail } from './components/LeftRail';
import { Toaster } from './components/Toaster';
import { TopBar } from './components/TopBar';
import { ComparePage } from './pages/ComparePage';
import { FlowsPage } from './pages/FlowsPage';
import { GovernancePage } from './pages/GovernancePage';
import { LedgerPage } from './pages/LedgerPage';
import { OptimizePage } from './pages/OptimizePage';
import { canSave, useWorkbench, type NavKey } from './store/useWorkbench';

function ModuleView({ nav }: { nav: Exclude<NavKey, 'canvas'> }) {
  switch (nav) {
    case 'flows':
      return <FlowsPage />;
    case 'ledger':
      return <LedgerPage />;
    case 'compare':
      return <ComparePage />;
    case 'governance':
      return <GovernancePage />;
    case 'optimize':
      return <OptimizePage />;
    default:
      return <FlowsPage />;
  }
}

function CanvasWorkspace() {
  const inspectorCollapsed = useWorkbench((s) => s.inspectorCollapsed);
  const loading = useWorkbench((s) => s.loading);
  const error = useWorkbench((s) => s.error);
  const layout = useWorkbench((s) => s.layout);
  const bootstrap = useWorkbench((s) => s.bootstrap);

  return (
    <div className={`canvas-workspace${inspectorCollapsed ? ' inspector-collapsed' : ''}`}>
      {layout ? (
        <CanvasStage />
      ) : (
        <div className="canvas-stage">
          <div
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 10,
              color: 'var(--color-text-muted)',
            }}
          >
            <div style={{ fontSize: 13 }}>
              {error ? `加载失败：${error}` : loading ? '正在加载案例与评估回执…' : '尚未选择情景'}
            </div>
            {error ? (
              <button type="button" className="btn btn-primary" onClick={() => void bootstrap()}>
                重试
              </button>
            ) : null}
          </div>
        </div>
      )}
      <BottomDrawer />
      <Inspector />
    </div>
  );
}

export default function App() {
  const nav = useWorkbench((s) => s.nav);
  const bootstrap = useWorkbench((s) => s.bootstrap);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      const state = useWorkbench.getState();
      const key = event.key.toLowerCase();
      const mod = event.ctrlKey || event.metaKey;

      if (mod && key === 'z' && !event.shiftKey) {
        event.preventDefault();
        state.undo();
        return;
      }
      if ((mod && key === 'y') || (mod && key === 'z' && event.shiftKey)) {
        event.preventDefault();
        state.redo();
        return;
      }
      if (mod && key === 's') {
        event.preventDefault();
        // 与保存按钮、save() 入口共用同一守卫：只读基准 / 无未保存改动 / 保存中 / 元素增删中一律安静返回
        if (canSave(state)) void state.save();
        return;
      }
      if (mod) return;

      if (event.shiftKey && event.code === 'Digit1') {
        event.preventDefault();
        state.requestFit();
        return;
      }

      if (key === '?') {
        event.preventDefault();
        state.setHelpOpen(!state.helpOpen);
        return;
      }

      if (state.nav !== 'canvas') return;

      switch (key) {
        case 'v':
          state.setTool('select');
          break;
        case 'h':
          state.setTool('pan');
          break;
        case 'm':
          state.setTool('ruler');
          break;
        case 'a':
          state.setPaletteOpen(!state.paletteOpen);
          break;
        case 'l':
          state.setLayerPopoverOpen(!state.layerPopoverOpen);
          break;
        case 'd':
          state.setDiagOpen(!state.diagOpen);
          break;
        case 't':
          state.setDrawerOpen(!state.drawerOpen);
          break;
        case 'delete':
          state.requestDelete();
          break;
        case 'escape':
          state.setPendingPlace(null);
          state.setPendingCorridorFrom(null);
          state.clearRuler();
          state.select(null);
          state.setPaletteOpen(false);
          state.setLayerPopoverOpen(false);
          state.setDiagOpen(false);
          break;
        default:
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  return (
    <div className="app-shell">
      <LeftRail />
      <div className="main-col">
        <TopBar />
        <div className="view-container">
          {nav === 'canvas' ? <CanvasWorkspace /> : <ModuleView nav={nav} />}
        </div>
      </div>
      <DiagDrawer />
      <CloneDialog />
      <ElementDialogs />
      <DeleteConfirmDialog />
      <CaseAuthoringDialogs />
      <FloorplanDialog />
      <DxfImportDialog />
      <DxfExportDialog />
      <Toaster />
    </div>
  );
}
