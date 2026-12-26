/**
 * 只读联动预览画布（前端体验补丁：流线与热力分析同屏联动）。
 *
 * 与主画布共用 canvasScene 的同一套图层组件，因此聚光灯强高亮在两处表现一致；
 * 本组件只提供缩放 / 平移 / 一键适应视口，**不含拖拽编辑与右键菜单**，
 * 选中对象由外部（表格行点击）驱动，不参与任何几何写盘。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';

import { useWorkbench } from '../store/useWorkbench';
import { fitViewport, rectBBox, zoomAt, type Viewport } from '../utils/coords';
import {
  AisleLayer,
  CanvasDefs,
  FloorLayer,
  FlowLayer,
  HeatmapLayer,
  ObstacleLayer,
  SceneProvider,
  SpotlightOverlay,
  StationLayer,
  ViolationLayer,
  type SceneData,
} from './canvasScene';

/** 同页第二套画布的 SVG defs id 前缀，避免与主画布冲突 */
const ID_PREFIX = 'preview-';

interface LinkedPreviewCanvasProps {
  title?: string;
  subtitle?: string;
  /** 标题栏右侧动作（如「去主画布编辑 ↗」），仅由调用方决定是否跳转 */
  actions?: ReactNode;
}

export function LinkedPreviewCanvas({
  title = '联动预览（只读）',
  subtitle,
  actions,
}: LinkedPreviewCanvasProps) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const panRef = useRef<{ startX: number; startY: number; orig: Viewport } | null>(null);
  const [vp, setVp] = useState<Viewport>({ originX: 60, originY: 380, scale: 14 });
  const [panning, setPanning] = useState(false);

  const layout = useWorkbench((s) => s.layout);
  const evaluation = useWorkbench((s) => s.evaluation);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const comparison = useWorkbench((s) => s.comparison);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const isPreview = useWorkbench((s) => s.isPreview);
  const selection = useWorkbench((s) => s.selection);
  const hoverFlowId = useWorkbench((s) => s.hoverFlowId);
  const layers = useWorkbench((s) => s.layers);
  const viewMode = useWorkbench((s) => s.viewMode);
  const routeMode = useWorkbench((s) => s.routeMode);
  const modeFilter = useWorkbench((s) => s.modeFilter);

  const fit = useCallback(() => {
    const element = bodyRef.current;
    if (!element || !layout) return;
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    setVp(
      fitViewport(rectBBox(layout.floorBoundary), rect.width, rect.height, {
        left: 28,
        right: 28,
        top: 28,
        bottom: 34,
      }),
    );
  }, [layout]);

  // 布局切换或首次挂载时自动适应视口
  useEffect(() => {
    fit();
  }, [fit]);

  // 容器尺寸变化（分栏/堆叠切换）时重新适应
  useEffect(() => {
    const element = bodyRef.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => fit());
    observer.observe(element);
    return () => observer.disconnect();
  }, [fit]);

  // 滚轮缩放：以光标位置为锚
  useEffect(() => {
    const element = bodyRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = element.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      setVp((prev) => zoomAt(prev, x, y, factor));
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, []);

  const scene = useMemo<SceneData>(
    () => ({
      layout,
      vp,
      evaluation,
      caseDetail,
      comparison,
      scenarioId,
      isPreview,
      selection,
      hoverFlowId,
      layers,
      viewMode,
      routeMode,
      modeFilter,
      tool: 'select',
      isReadOnly: true,
      pendingPlace: null,
      pendingCorridorFrom: null,
      interactive: false,
      idPrefix: ID_PREFIX,
    }),
    [
      layout,
      vp,
      evaluation,
      caseDetail,
      comparison,
      scenarioId,
      isPreview,
      selection,
      hoverFlowId,
      layers,
      viewMode,
      routeMode,
      modeFilter,
    ],
  );

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    // 工具条按钮等交互控件不得被画布平移接管：一旦在此 setPointerCapture，
    // 浏览器会把后续 pointerup 与 click 重定向到画布容器，按钮的 onClick 就永远不会触发。
    const target = event.target as HTMLElement | null;
    if (target?.closest('button, a, input, select, textarea, [data-no-pan]')) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    panRef.current = { startX: event.clientX, startY: event.clientY, orig: vp };
    setPanning(true);
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const pan = panRef.current;
    if (!pan) return;
    setVp({
      ...pan.orig,
      originX: pan.orig.originX + (event.clientX - pan.startX),
      originY: pan.orig.originY + (event.clientY - pan.startY),
    });
  };

  const endPan = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!panRef.current) return;
    panRef.current = null;
    setPanning(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const zoomBy = (factor: number) => {
    const element = bodyRef.current;
    const width = element?.clientWidth ?? 0;
    const height = element?.clientHeight ?? 0;
    setVp((prev) => zoomAt(prev, width / 2, height / 2, factor));
  };

  return (
    <div className="panel-card linked-preview">
      <div className="linked-preview-head">
        <div>
          <h3>{title}</h3>
          {subtitle ? <p className="linked-preview-sub">{subtitle}</p> : null}
        </div>
        {actions}
      </div>
      <div
        ref={bodyRef}
        className={`linked-preview-body${panning ? ' panning' : ''}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPan}
        onPointerCancel={endPan}
      >
        <div className="linked-preview-tools">
          <button type="button" className="btn btn-sm" onClick={() => zoomBy(1.15)} title="放大">
            放大
          </button>
          <button type="button" className="btn btn-sm" onClick={() => zoomBy(1 / 1.15)} title="缩小">
            缩小
          </button>
          <button type="button" className="btn btn-sm" onClick={fit} title="一键适应视口">
            适应视口
          </button>
        </div>
        {layout ? (
          <svg className="linked-svg" xmlns="http://www.w3.org/2000/svg">
            <CanvasDefs idPrefix={ID_PREFIX} />
            <SceneProvider value={scene}>
              <g id="preview-layer-floor">{layers.floor ? <FloorLayer /> : null}</g>
              <g id="preview-layer-obstacles">{layers.obstacles ? <ObstacleLayer /> : null}</g>
              <g id="preview-layer-aisles">{layers.aisles ? <AisleLayer /> : null}</g>
              <g id="preview-layer-stations">{layers.stations ? <StationLayer /> : null}</g>
              <g id="preview-layer-heatmap">{layers.heatmap ? <HeatmapLayer /> : null}</g>
              <g id="preview-layer-flows">{layers.flows ? <FlowLayer /> : null}</g>
              <g id="preview-layer-violations">{layers.violations ? <ViolationLayer /> : null}</g>
              <g id="preview-layer-spotlight">
                <SpotlightOverlay />
              </g>
            </SceneProvider>
          </svg>
        ) : (
          <div className="linked-preview-empty">当前情景暂无可预览的布局</div>
        )}
        <span className="linked-preview-hint">滚轮缩放 · 拖拽平移 · 只读预览，不参与编辑</span>
      </div>
    </div>
  );
}
