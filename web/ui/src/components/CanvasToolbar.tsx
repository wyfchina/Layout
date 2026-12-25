import {
  Hand,
  Layers,
  MousePointer,
  Plus,
  Redo2,
  Ruler,
  Undo2,
  Waypoints,
} from 'lucide-react';

import { useWorkbench } from '../store/useWorkbench';
import { fmt } from '../utils/labels';

export function CanvasToolbar() {
  const tool = useWorkbench((s) => s.tool);
  const routeMode = useWorkbench((s) => s.routeMode);
  const modeFilter = useWorkbench((s) => s.modeFilter);
  const vp = useWorkbench((s) => s.vp);
  const historyCount = useWorkbench((s) => s.history.length);
  const futureCount = useWorkbench((s) => s.future.length);
  const paletteOpen = useWorkbench((s) => s.paletteOpen);
  const layerPopoverOpen = useWorkbench((s) => s.layerPopoverOpen);
  const setTool = useWorkbench((s) => s.setTool);
  const setRouteMode = useWorkbench((s) => s.setRouteMode);
  const setModeFilter = useWorkbench((s) => s.setModeFilter);
  const setPaletteOpen = useWorkbench((s) => s.setPaletteOpen);
  const setLayerPopoverOpen = useWorkbench((s) => s.setLayerPopoverOpen);
  const undo = useWorkbench((s) => s.undo);
  const redo = useWorkbench((s) => s.redo);
  const requestFit = useWorkbench((s) => s.requestFit);

  return (
    <div
      className="canvas-toolbar"
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
    >
      <button
        type="button"
        className={`tb-btn${paletteOpen ? ' active' : ''}`}
        title="新增元素库（A）"
        onClick={() => setPaletteOpen(!paletteOpen)}
      >
        <Plus size={14} strokeWidth={2.2} />
        <span>新增</span>
      </button>
      <div className="tb-sep" />
      <button
        type="button"
        className={`tb-btn${tool === 'select' ? ' active' : ''}`}
        title="选择工具（V）"
        onClick={() => setTool('select')}
      >
        <MousePointer size={14} />
        <span>选择</span>
      </button>
      <button
        type="button"
        className={`tb-btn${tool === 'pan' ? ' active' : ''}`}
        title="平移画布（H）"
        onClick={() => setTool('pan')}
      >
        <Hand size={14} />
        <span>平移</span>
      </button>
      <button
        type="button"
        className={`tb-btn${tool === 'ruler' ? ' active' : ''}`}
        title="两点测距标尺（M）"
        onClick={() => setTool('ruler')}
      >
        <Ruler size={14} />
        <span>测距</span>
      </button>
      <button
        type="button"
        className={`tb-btn${tool === 'corridor' ? ' active' : ''}`}
        title="依次点击两个通道节点新建走廊（草稿）"
        onClick={() => setTool('corridor')}
      >
        <Waypoints size={14} />
        <span>连走廊</span>
      </button>
      <button
        type="button"
        className={`tb-btn${layerPopoverOpen ? ' active' : ''}`}
        title="图层开关（L）"
        onClick={() => setLayerPopoverOpen(!layerPopoverOpen)}
      >
        <Layers size={14} />
        <span>图层</span>
      </button>
      <div className="tb-sep" />
      <select
        className="tb-select"
        title="路径显示方式"
        value={routeMode}
        onChange={(event) => setRouteMode(event.target.value as 'actual' | 'euclid' | 'both')}
      >
        <option value="actual">实际避障路径</option>
        <option value="euclid">直线参考对照</option>
        <option value="both">叠加对比</option>
      </select>
      <select
        className="tb-select"
        title="按搬运方式筛选"
        value={modeFilter}
        onChange={(event) => setModeFilter(event.target.value)}
      >
        <option value="all">全部方式</option>
        <option value="forklift">仅看叉车</option>
        <option value="manual_cart">仅看手推车</option>
        <option value="subjective">仅看主观关系</option>
      </select>
      <div className="tb-sep" />
      <button
        type="button"
        className="tb-btn"
        title="撤回（Ctrl+Z）"
        disabled={historyCount === 0}
        onClick={undo}
      >
        <Undo2 size={14} />
      </button>
      <button
        type="button"
        className="tb-btn"
        title="重做（Ctrl+Y）"
        disabled={futureCount === 0}
        onClick={redo}
      >
        <Redo2 size={14} />
      </button>
      <span className="zoom-pct num" title="当前缩放比例">
        {fmt(vp.scale, 1)} px/m
      </span>
      <button
        type="button"
        className="tb-btn"
        title="适应画布（Shift+1）"
        onClick={requestFit}
      >
        适应
      </button>
    </div>
  );
}
