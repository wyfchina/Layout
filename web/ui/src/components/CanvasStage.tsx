import * as ContextMenu from '@radix-ui/react-context-menu';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';

import type { Point } from '../api/types';
import {
  useWorkbench,
  type PlaceKind,
  type SelectionType,
} from '../store/useWorkbench';
import {
  backgroundMatrixAttr,
  computeBackgroundTransform,
  fitViewport,
  rectBBox,
  screenToWorld,
  worldToScreen,
  zoomAt,
  type Viewport,
} from '../utils/coords';
import { fmt, QUICK_EDGE_WIDTHS } from '../utils/labels';
import { feasibilityTipText, matchHoveredCell } from '../utils/stage5b';
import {
  AisleLayer,
  CanvasDefs,
  FeasibilityLayer,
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
import { CanvasToolbar } from './CanvasToolbar';
import { DragEconomicsCard } from './DragEconomicsCard';
import { KpiOverlay } from './KpiOverlay';
import { LayerPopover } from './LayerPopover';
import { PalettePanel } from './PalettePanel';

interface DragState {
  kind: 'pan' | 'role' | 'node';
  roleId?: string;
  nodeId?: string;
  startX: number;
  startY: number;
  origX?: number;
  origY?: number;
  origVp?: Viewport;
  moved: boolean;
}

interface CtxTarget {
  type: SelectionType | 'blank';
  id?: string;
  point: Point;
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

/* ------------------------------- 主画布专属图层 ------------------------------- */

/**
 * 底图垫图层（阶段 4A-2）：画布最底层，按两点校准的相似变换矩阵渲染。
 * 仅供视觉描图，不参与几何碰撞与寻路；pointerEvents 关闭以免污染画布交互。
 */
function BackgroundLayer() {
  const background = useWorkbench((s) => s.layout?.backgroundLayer ?? null);
  const vp = useWorkbench((s) => s.vp);
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);

  useEffect(() => {
    const uri = background?.sourceUri;
    if (!uri) {
      setNatural(null);
      return;
    }
    let cancelled = false;
    const image = new Image();
    image.onload = () => {
      if (!cancelled) setNatural({ w: image.naturalWidth, h: image.naturalHeight });
    };
    image.onerror = () => {
      if (!cancelled) setNatural(null);
    };
    image.src = uri;
    return () => {
      cancelled = true;
    };
  }, [background?.sourceUri]);

  if (!background || !natural) return null;
  const result = computeBackgroundTransform(background.calibrationPoints, natural.w, natural.h, vp);
  if (!result.ok) return null;

  return (
    <image
      href={background.sourceUri}
      width={natural.w}
      height={natural.h}
      opacity={background.opacity ?? 0.35}
      preserveAspectRatio="none"
      transform={backgroundMatrixAttr(result.transform)}
      pointerEvents="none"
      style={{ pointerEvents: 'none' }}
    />
  );
}

function RulerLayer() {
  const vp = useWorkbench((s) => s.vp);
  const rulerPts = useWorkbench((s) => s.rulerPts);
  if (rulerPts.length === 0) return null;
  const p1 = worldToScreen(vp, rulerPts[0].x, rulerPts[0].y);
  const p2 = rulerPts.length >= 2 ? worldToScreen(vp, rulerPts[1].x, rulerPts[1].y) : null;
  const dx = rulerPts.length >= 2 ? Math.abs(rulerPts[1].x - rulerPts[0].x) : 0;
  const dy = rulerPts.length >= 2 ? Math.abs(rulerPts[1].y - rulerPts[0].y) : 0;

  return (
    <g style={{ pointerEvents: 'none' }}>
      <circle
        cx={p1.x}
        cy={p1.y}
        r={5}
        style={{ fill: 'var(--ruler-stroke)', stroke: 'var(--color-surface)', strokeWidth: 1.5 }}
      />
      {p2 ? (
        <>
          <line
            x1={p1.x}
            y1={p1.y}
            x2={p2.x}
            y2={p2.y}
            strokeDasharray="5 4"
            style={{ stroke: 'var(--ruler-stroke)', strokeWidth: 2 }}
          />
          <circle
            cx={p2.x}
            cy={p2.y}
            r={5}
            style={{ fill: 'var(--ruler-stroke)', stroke: 'var(--color-surface)', strokeWidth: 1.5 }}
          />
          <rect
            x={(p1.x + p2.x) / 2 - 62}
            y={(p1.y + p2.y) / 2 - 22}
            width={124}
            height={20}
            rx={6}
            style={{ fill: 'var(--ruler-label-bg)' }}
          />
          <text
            x={(p1.x + p2.x) / 2}
            y={(p1.y + p2.y) / 2 - 12}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={10.5}
            fontWeight={600}
            className="num"
            style={{ fill: 'var(--ruler-label-text)' }}
          >
            {`${fmt(Math.hypot(dx, dy), 2)} m (Δx ${fmt(dx, 1)}, Δy ${fmt(dy, 1)})`}
          </text>
        </>
      ) : null}
    </g>
  );
}

/* ------------------------------- 舞台主体 ------------------------------- */

export function CanvasStage() {
  const stageRef = useRef<HTMLDivElement>(null);
  const readoutRef = useRef<HTMLSpanElement>(null);
  const dragRef = useRef<DragState | null>(null);
  const dragMovedRef = useRef(false);
  // 记录 pointerdown 命中的元素：拖拽捕获指针后 click 的 target 会被重定向到画布容器，
  // 需要回退到按下时命中的元素，否则单击未锁定工位会被误判为空白点击而取消选中。
  const pointerDownCtxRef = useRef<Element | null>(null);

  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const tool = useWorkbench((s) => s.tool);
  const fitTick = useWorkbench((s) => s.fitTick);
  const scenario = useWorkbench((s) => s.scenario);
  const layers = useWorkbench((s) => s.layers);
  const pendingPlace = useWorkbench((s) => s.pendingPlace);
  const pendingCorridorFrom = useWorkbench((s) => s.pendingCorridorFrom);
  const inspectorCollapsed = useWorkbench((s) => s.inspectorCollapsed);
  const previewError = useWorkbench((s) => s.previewError);
  const evaluation = useWorkbench((s) => s.evaluation);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const selection = useWorkbench((s) => s.selection);
  const hoverFlowId = useWorkbench((s) => s.hoverFlowId);
  const viewMode = useWorkbench((s) => s.viewMode);
  const routeMode = useWorkbench((s) => s.routeMode);
  const modeFilter = useWorkbench((s) => s.modeFilter);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const comparison = useWorkbench((s) => s.comparison);
  const isPreview = useWorkbench((s) => s.isPreview);

  // ---- 阶段 5B-2：可行域内存态（纯内存，不入撤回栈、不落盘） ----
  const feasibilityEnabled = useWorkbench((s) => s.feasibilityEnabled);
  const feasibilityData = useWorkbench((s) => s.feasibilityData);
  const hoveredFeasibilityCell = useWorkbench((s) => s.hoveredFeasibilityCell);
  const setHoveredFeasibilityCell = useWorkbench((s) => s.setHoveredFeasibilityCell);
  const refreshFeasibility = useWorkbench((s) => s.refreshFeasibility);
  /** 悬停格去重键：仅在命中格变化时才写 store，避免每次 pointermove 触发重渲染 */
  const hoveredKeyRef = useRef('');

  const setViewport = useWorkbench((s) => s.setViewport);
  const select = useWorkbench((s) => s.select);
  const pushHistory = useWorkbench((s) => s.pushHistory);
  const moveRole = useWorkbench((s) => s.moveRole);
  const moveAisleNode = useWorkbench((s) => s.moveAisleNode);
  const addRulerPoint = useWorkbench((s) => s.addRulerPoint);
  const placeElement = useWorkbench((s) => s.placeElement);
  const setPendingPlace = useWorkbench((s) => s.setPendingPlace);
  const setPendingCorridorFrom = useWorkbench((s) => s.setPendingCorridorFrom);
  const addCorridor = useWorkbench((s) => s.addCorridor);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);
  const rotateRole = useWorkbench((s) => s.rotateRole);
  const toggleRoleLock = useWorkbench((s) => s.toggleRoleLock);
  const toggleEdgeOneWay = useWorkbench((s) => s.toggleEdgeOneWay);
  const setEdgeWidth = useWorkbench((s) => s.setEdgeWidth);
  const requestDelete = useWorkbench((s) => s.requestDelete);
  const openElementDialog = useWorkbench((s) => s.openElementDialog);
  const toggleInspector = useWorkbench((s) => s.toggleInspector);
  const pushToast = useWorkbench((s) => s.pushToast);

  const [ctx, setCtx] = useState<CtxTarget>({ type: 'blank', point: { x: 0, y: 0 } });

  const isReadOnly = scenario?.isReadOnly ?? true;

  // 图层统一由 canvasScene 提供（主画布与只读联动预览共用），主画布额外注入编辑相关状态。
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
      tool,
      isReadOnly,
      pendingPlace,
      pendingCorridorFrom,
      interactive: true,
      idPrefix: '',
      feasibilityData,
      hoveredFeasibilityCell,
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
      tool,
      isReadOnly,
      pendingPlace,
      pendingCorridorFrom,
      feasibilityData,
      hoveredFeasibilityCell,
    ],
  );

  const fit = useCallback(() => {
    const element = stageRef.current;
    const currentLayout = useWorkbench.getState().layout;
    if (!element || !currentLayout) return;
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const bbox = rectBBox(currentLayout.floorBoundary);
    const draft = !(useWorkbench.getState().scenario?.isReadOnly ?? true);
    useWorkbench
      .getState()
      .setViewport(
        fitViewport(bbox, rect.width, rect.height, {
          left: 44,
          right: 44,
          top: draft ? 124 : 92,
          bottom: 92,
        }),
      );
  }, []);

  const fitRef = useRef(fit);
  fitRef.current = fit;

  useEffect(() => {
    fitRef.current();
  }, [fitTick]);

  // 阶段 5B-2：选中工位 / 内存平面 / 情景变化时防抖刷新可行域（开关关闭时由 store 自行清空）
  useEffect(() => {
    if (!feasibilityEnabled) return;
    refreshFeasibility();
  }, [feasibilityEnabled, layout, selection?.type, selection?.id, scenarioId, refreshFeasibility]);

  useEffect(() => {
    const element = stageRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = element.getBoundingClientRect();
      const state = useWorkbench.getState();
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      state.setViewport(
        zoomAt(state.vp, event.clientX - rect.left, event.clientY - rect.top, factor),
      );
    };
    const onResize = () => fitRef.current();
    element.addEventListener('wheel', onWheel, { passive: false });
    window.addEventListener('resize', onResize);
    return () => {
      element.removeEventListener('wheel', onWheel);
      window.removeEventListener('resize', onResize);
    };
  }, []);

  const toWorld = (clientX: number, clientY: number): Point => {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    const world = screenToWorld(vp, clientX - rect.left, clientY - rect.top);
    return { x: round2(world.x), y: round2(world.y) };
  };

  const handlePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    const element = stageRef.current;
    if (!element) return;
    dragMovedRef.current = false;
    const target = event.target as Element;
    const ctxElement = target.closest('[data-ctx-type]');
    const ctxType = ctxElement?.getAttribute('data-ctx-type');
    const ctxId = ctxElement?.getAttribute('data-ctx-id') ?? '';
    pointerDownCtxRef.current = ctxElement ?? null;

    if (ctxType === 'role' && event.button === 0 && tool === 'select' && !pendingPlace && !isReadOnly) {
      const placement = layout?.placements.find((item) => item.targetRef.id === ctxId);
      if (placement && !placement.isLocked) {
        try {
          element.setPointerCapture(event.pointerId);
        } catch {
          // 合成事件或无活动指针时捕获失败，不影响拖拽本身
        }
        dragRef.current = {
          kind: 'role',
          roleId: ctxId,
          startX: event.clientX,
          startY: event.clientY,
          origX: placement.posX,
          origY: placement.posY,
          moved: false,
        };
        select({ type: 'role', id: ctxId });
        return;
      }
    }

    // 草稿态拖动走廊节点：与工位拖拽同一套 0.5m 吸附 / Alt 自由拖拽，不与连走廊模式冲突
    if (ctxType === 'node' && event.button === 0 && tool === 'select' && !pendingPlace && !isReadOnly) {
      const node = layout?.aisleGraph.nodes.find((item) => item.nodeId === ctxId);
      if (node) {
        try {
          element.setPointerCapture(event.pointerId);
        } catch {
          // 同上：捕获失败不阻断拖拽
        }
        dragRef.current = {
          kind: 'node',
          nodeId: ctxId,
          startX: event.clientX,
          startY: event.clientY,
          origX: node.x,
          origY: node.y,
          moved: false,
        };
        select({ type: 'node', id: ctxId });
        return;
      }
    }

    if (tool === 'pan' || event.button === 1) {
      try {
        element.setPointerCapture(event.pointerId);
      } catch {
        // 同上：捕获失败不阻断平移
      }
      dragRef.current = {
        kind: 'pan',
        startX: event.clientX,
        startY: event.clientY,
        origVp: vp,
        moved: false,
      };
      return;
    }

    if (tool === 'ruler' && event.button === 0) {
      addRulerPoint(toWorld(event.clientX, event.clientY));
    }
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const world = toWorld(event.clientX, event.clientY);
    if (readoutRef.current) {
      readoutRef.current.textContent = `X: ${fmt(world.x, 1)} m · Y: ${fmt(world.y, 1)} m`;
    }
    // 阶段 5B-2：光标命中可行域栅格（仅在命中格变化时写 store）
    if (feasibilityData) {
      const cell = matchHoveredCell(
        feasibilityData.cells,
        world,
        feasibilityData.effectiveGridStepM,
      );
      const key = cell ? `${cell.x},${cell.y}` : '';
      if (key !== hoveredKeyRef.current) {
        hoveredKeyRef.current = key;
        setHoveredFeasibilityCell(cell);
      }
    }
    const drag = dragRef.current;
    if (!drag) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    if (!drag.moved) {
      drag.moved = true;
      dragMovedRef.current = true;
      if (drag.kind === 'role' || drag.kind === 'node') pushHistory();
    }
    if (drag.kind === 'pan' && drag.origVp) {
      setViewport({
        ...drag.origVp,
        originX: drag.origVp.originX + dx,
        originY: drag.origVp.originY + dy,
      });
      return;
    }
    if (drag.kind === 'role' && drag.roleId && drag.origX !== undefined && drag.origY !== undefined) {
      const worldDx = dx / vp.scale;
      const worldDy = -dy / vp.scale;
      moveRole(drag.roleId, drag.origX + worldDx, drag.origY + worldDy, !event.altKey);
    }
    if (drag.kind === 'node' && drag.nodeId && drag.origX !== undefined && drag.origY !== undefined) {
      const worldDx = dx / vp.scale;
      const worldDy = -dy / vp.scale;
      // 松手前持续重算相连走廊长度；撤回栈只在拖拽起点压一次
      moveAisleNode(drag.nodeId, drag.origX + worldDx, drag.origY + worldDy, !event.altKey);
    }
  };

  const handlePointerUp = () => {
    dragRef.current = null;
  };

  /** 阶段 5B-2：光标移出画布即清空悬停格 */
  const handlePointerLeave = () => {
    if (!hoveredKeyRef.current) return;
    hoveredKeyRef.current = '';
    setHoveredFeasibilityCell(null);
  };

  const handleClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (dragMovedRef.current) {
      dragMovedRef.current = false;
      pointerDownCtxRef.current = null;
      return;
    }
    const target = event.target as Element;
    const ctxElement = target.closest('[data-ctx-type]') ?? pointerDownCtxRef.current;
    pointerDownCtxRef.current = null;
    const world = toWorld(event.clientX, event.clientY);

    // 放置模式优先于选中已有元素：禁行区/隔墙/通道节点可直接投放在走廊或工位上方
    if (pendingPlace) {
      placeElement(pendingPlace, world);
      return;
    }

    if (ctxElement) {
      const type = ctxElement.getAttribute('data-ctx-type') as SelectionType;
      const id = ctxElement.getAttribute('data-ctx-id') ?? '';
      if (tool === 'corridor' && type === 'node') {
        if (!pendingCorridorFrom) {
          setPendingCorridorFrom(id);
          pushToast('已选择走廊起点，请点击另一个通道节点', 'info');
        } else if (pendingCorridorFrom === id) {
          setPendingCorridorFrom(null);
        } else {
          addCorridor(pendingCorridorFrom, id);
        }
        return;
      }
      select({ type, id });
      return;
    }

    if (tool === 'ruler') return;
    if (tool === 'select') select(null);
  };

  const handleContextMenu = (event: ReactMouseEvent<HTMLDivElement>) => {
    const target = event.target as Element;
    const ctxElement = target.closest('[data-ctx-type]');
    const type = (ctxElement?.getAttribute('data-ctx-type') as SelectionType | undefined) ?? 'blank';
    const id = ctxElement?.getAttribute('data-ctx-id') ?? undefined;
    setCtx({ type, id, point: toWorld(event.clientX, event.clientY) });
    if (type !== 'blank' && id) select({ type, id });
  };

  const placeAtCtx = (kind: PlaceKind) => {
    placeElement(kind, ctx.point);
  };

  const contextItems = useMemo(() => {
    if (ctx.type === 'blank') {
      if (isReadOnly) {
        return (
          <>
            <ContextMenu.Item className="ctx-item primary-hint" onSelect={() => setCloneOpen(true)}>
              <span>克隆为草稿后可在任意位置新增元素</span>
            </ContextMenu.Item>
            <ContextMenu.Separator className="ctx-sep" />
            <ContextMenu.Item className="ctx-item" disabled>
              <span>在此新建工位</span>
              <span className="ctx-k">只读</span>
            </ContextMenu.Item>
          </>
        );
      }
      return (
        <>
          <ContextMenu.Item className="ctx-item" onSelect={() => placeAtCtx('station')}>
            <span>在此新建工位…</span>
            <span className="ctx-k">X {ctx.point.x} · Y {ctx.point.y}</span>
          </ContextMenu.Item>
          <ContextMenu.Item className="ctx-item" onSelect={() => placeAtCtx('wall')}>
            <span>在此新建隔墙</span>
          </ContextMenu.Item>
          <ContextMenu.Item className="ctx-item" onSelect={() => placeAtCtx('no_go_zone')}>
            <span>在此新建禁行区</span>
          </ContextMenu.Item>
          <ContextMenu.Item className="ctx-item" onSelect={() => placeAtCtx('node')}>
            <span>在此新建通道节点</span>
          </ContextMenu.Item>
          <ContextMenu.Item className="ctx-item" onSelect={() => placeAtCtx('flow')}>
            <span>在此新建流线…</span>
          </ContextMenu.Item>
        </>
      );
    }

    if (ctx.type === 'role' && ctx.id) {
      return (
        <>
          <ContextMenu.Item className="ctx-item" onSelect={() => select({ type: 'role', id: ctx.id! })}>
            <span>查看工位详情</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item"
            disabled={isReadOnly}
            onSelect={() => rotateRole(ctx.id!)}
          >
            <span>旋转 90°</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item"
            disabled={isReadOnly}
            onSelect={() => toggleRoleLock(ctx.id!)}
          >
            <span>锁定 / 解锁位置</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item"
            disabled={isReadOnly}
            onSelect={() =>
              openElementDialog({ kind: 'flow', point: ctx.point, presetRoleId: ctx.id })
            }
          >
            <span>以此工位为起点新建流线…</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item danger"
            disabled={isReadOnly}
            onSelect={() => requestDelete({ type: 'role', id: ctx.id! })}
          >
            <span>移除该工位</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
          {isReadOnly ? (
            <>
              <ContextMenu.Separator className="ctx-sep" />
              <ContextMenu.Item className="ctx-item primary-hint" onSelect={() => setCloneOpen(true)}>
                <span>克隆为草稿后可拖动与旋转</span>
              </ContextMenu.Item>
            </>
          ) : null}
        </>
      );
    }

    if (ctx.type === 'edge' && ctx.id) {
      const currentWidth = layout?.aisleGraph.edges.find((e) => e.edgeId === ctx.id)?.widthM;
      return (
        <>
          <ContextMenu.Item className="ctx-item" onSelect={() => select({ type: 'edge', id: ctx.id! })}>
            <span>查看通道段详情</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item"
            disabled={isReadOnly}
            onSelect={() => toggleEdgeOneWay(ctx.id!)}
          >
            <span>切换单行 / 双向</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
          <ContextMenu.Separator className="ctx-sep" />
          {QUICK_EDGE_WIDTHS.map((width) => (
            <ContextMenu.Item
              key={width}
              className="ctx-item"
              disabled={isReadOnly}
              onSelect={() => setEdgeWidth(ctx.id!, width)}
            >
              <span>{`净宽 ${width.toFixed(1)} m`}</span>
              <span className="ctx-k">
                {currentWidth === width
                  ? '当前'
                  : width < 2.5
                    ? '仅手推车 / 人行'
                    : '全方式通行'}
              </span>
            </ContextMenu.Item>
          ))}
          <ContextMenu.Separator className="ctx-sep" />
          <ContextMenu.Item
            className="ctx-item danger"
            disabled={isReadOnly}
            onSelect={() => requestDelete({ type: 'edge', id: ctx.id! })}
          >
            <span>删除该走廊</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
        </>
      );
    }

    if (ctx.type === 'node' && ctx.id) {
      return (
        <>
          <ContextMenu.Item className="ctx-item" onSelect={() => select({ type: 'node', id: ctx.id! })}>
            <span>查看通道节点详情</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item"
            disabled={isReadOnly}
            onSelect={() => {
              setPendingCorridorFrom(ctx.id!);
              pushToast('已选择走廊起点，请点击另一个通道节点', 'info');
            }}
          >
            <span>从此节点开始连走廊</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item danger"
            disabled={isReadOnly}
            onSelect={() => requestDelete({ type: 'node', id: ctx.id! })}
          >
            <span>删除节点及其走廊</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
        </>
      );
    }

    if (ctx.type === 'obstacle' && ctx.id) {
      return (
        <>
          <ContextMenu.Item
            className="ctx-item"
            onSelect={() => select({ type: 'obstacle', id: ctx.id! })}
          >
            <span>查看障碍详情</span>
          </ContextMenu.Item>
          <ContextMenu.Item
            className="ctx-item danger"
            disabled={isReadOnly}
            onSelect={() => requestDelete({ type: 'obstacle', id: ctx.id! })}
          >
            <span>删除该障碍</span>
            <span className="ctx-k">草稿</span>
          </ContextMenu.Item>
        </>
      );
    }

    return (
      <>
        <ContextMenu.Item className="ctx-item" onSelect={() => ctx.id && select({ type: 'flow', id: ctx.id })}>
          <span>查看流线详情</span>
        </ContextMenu.Item>
        <ContextMenu.Item
          className="ctx-item danger"
          disabled={isReadOnly || !ctx.id}
          onSelect={() => ctx.id && requestDelete({ type: 'flow', id: ctx.id })}
        >
          <span>移除该流线</span>
          <span className="ctx-k">草稿</span>
        </ContextMenu.Item>
      </>
    );
  }, [
    ctx,
    isReadOnly,
    layout,
    openElementDialog,
    pushToast,
    requestDelete,
    select,
    setCloneOpen,
    setEdgeWidth,
    setPendingCorridorFrom,
    toggleEdgeOneWay,
  ]);

  const stageClass = [
    'canvas-stage',
    tool === 'pan' ? 'mode-pan' : '',
    tool === 'ruler' ? 'mode-ruler' : '',
  ]
    .filter(Boolean)
    .join(' ');

  /** 阶段 5B-2：可行域悬停浮条定位（跟随命中格） */
  const feasTipPos = hoveredFeasibilityCell
    ? worldToScreen(vp, hoveredFeasibilityCell.x, hoveredFeasibilityCell.y)
    : null;

  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild>
        <div
          ref={stageRef}
          className={stageClass}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onPointerLeave={handlePointerLeave}
          onClick={handleClick}
          onContextMenu={handleContextMenu}
        >
          <KpiOverlay />

          {!isReadOnly ? (
            <div className="draft-hint-banner">
              <span>
                草稿预览：可拖动未锁定工位（0.5m 吸附，按住 Alt 取消）、右键旋转 90°；路径、违约与 KPI 均由后端实时重算，保存后落盘。
              </span>
            </div>
          ) : null}

          {pendingPlace ? (
            <div className="draft-hint-banner" style={{ top: 116 }}>
              <span>
                放置模式：点击画布放置元素
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={(event) => {
                    event.stopPropagation();
                    setPendingPlace(null);
                  }}
                >
                  取消（Esc）
                </button>
              </span>
            </div>
          ) : null}

          {previewError ? (
            <div className="draft-hint-banner" style={{ top: 150, borderColor: 'var(--color-bad)' }}>
              <span>草稿未通过契约校验：{previewError}</span>
            </div>
          ) : null}

          <svg className="layout-svg" xmlns="http://www.w3.org/2000/svg">
            <CanvasDefs />
            <SceneProvider value={scene}>
              <g id="layer-background">{layers.background ? <BackgroundLayer /> : null}</g>
              <g id="layer-floor">{layers.floor ? <FloorLayer /> : null}</g>
              <g id="layer-obstacles">{layers.obstacles ? <ObstacleLayer /> : null}</g>
              <g id="layer-aisles">{layers.aisles ? <AisleLayer /> : null}</g>
              {/* 阶段 5B-2：可行域红黄绿栅格（插在通道与工位之间，不拦截指针） */}
              <g id="layer-feasibility" style={{ pointerEvents: 'none' }}>
                <FeasibilityLayer />
              </g>
              <g id="layer-stations">{layers.stations ? <StationLayer /> : null}</g>
              <g id="layer-heatmap">{layers.heatmap ? <HeatmapLayer /> : null}</g>
              <g id="layer-flows">{layers.flows ? <FlowLayer /> : null}</g>
              <g id="layer-violations">{layers.violations ? <ViolationLayer /> : null}</g>
              <g id="layer-spotlight">
                <SpotlightOverlay />
              </g>
              <g id="layer-ruler">
                <RulerLayer />
              </g>
            </SceneProvider>
          </svg>

          <div className="canvas-legend">
            <span className="leg-item">
              <span className="leg-line" style={{ background: 'var(--flow-forklift)' }} />
              叉车
            </span>
            <span className="leg-item">
              <span className="leg-line" style={{ background: 'var(--flow-cart)' }} />
              手推车
            </span>
            <span className="leg-item">
              <span className="leg-line" style={{ background: 'var(--flow-subjective)' }} />
              主观关系
            </span>
            <span className="leg-item">
              <span
                className="leg-swatch"
                style={{
                  background: 'var(--canvas-overlap-hatch-bg)',
                  borderColor: 'var(--color-bad)',
                }}
              />
              违规/断路
            </span>
          </div>

          <span className="cursor-readout num" ref={readoutRef}>
            X: — m · Y: — m
          </span>

          {/* 阶段 5B-2：可行域悬停浮条（纯中文状态与原因；工程视角附加工程码） */}
          {hoveredFeasibilityCell && feasTipPos ? (
            <div
              className="feas-tip"
              style={{ left: feasTipPos.x + 14, top: feasTipPos.y + 14 }}
            >
              <div>{feasibilityTipText(hoveredFeasibilityCell)}</div>
              {viewMode === 'engineering' && hoveredFeasibilityCell.reasonCodes.length > 0 ? (
                <div className="feas-tip-codes mono">
                  {hoveredFeasibilityCell.reasonCodes.join(' / ')}
                </div>
              ) : null}
            </div>
          ) : null}

          <LayerPopover />
          <PalettePanel />
          <CanvasToolbar />
          <DragEconomicsCard />

          <button
            type="button"
            className="collapse-insp-btn"
            title="收起/展开属性栏"
            onClick={(event) => {
              event.stopPropagation();
              toggleInspector();
            }}
          >
            {inspectorCollapsed ? '‹' : '›'}
          </button>
        </div>
      </ContextMenu.Trigger>

      <ContextMenu.Portal>
        <ContextMenu.Content className="context-menu">{contextItems}</ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  );
}
