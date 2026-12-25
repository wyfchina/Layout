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

import type { Placement, Point } from '../api/types';
import {
  findFlowSpec,
  findRole,
  useWorkbench,
  type PlaceKind,
  type SelectionType,
} from '../store/useWorkbench';
import {
  backgroundMatrixAttr,
  computeBackgroundTransform,
  distance,
  fitViewport,
  polygonCentroid,
  rectBBox,
  screenToWorld,
  worldPolygon,
  worldPortPoint,
  worldToScreen,
  zoomAt,
  type Viewport,
} from '../utils/coords';
import {
  flowMarkerId,
  flowStrokeColor,
  fmt,
  isSubjectiveFlow,
  QUICK_EDGE_WIDTHS,
  roleSpaceStyle,
} from '../utils/labels';
import { CanvasToolbar } from './CanvasToolbar';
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

function resolvePortPoint(placement: Placement, portId: string | undefined, prefer: 'in' | 'out'): Point {
  const ports = placement.ioPorts ?? [];
  let port = portId ? ports.find((item) => item.portId === portId) : undefined;
  if (!port) {
    const preferred = prefer === 'out' ? ['out', 'bidirectional'] : ['in', 'bidirectional'];
    port = ports.find((item) => preferred.includes(item.portType)) ?? ports[0];
  }
  if (!port) {
    return polygonCentroid(
      worldPolygon(placement.footprintPolygon, placement.posX, placement.posY, placement.rotationDeg),
    );
  }
  return worldPortPoint(placement.posX, placement.posY, placement.rotationDeg, port.localX, port.localY);
}

function pathD(points: Point[]): string {
  return points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)},${point.y.toFixed(2)}`)
    .join(' ');
}

/* ------------------------------- 图层组件 ------------------------------- */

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

function FloorLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  // 阶段 4A-2：底图垫图位于本图层之下（#layer-background 在 #layer-floor 之前），
  // 厂房面若保持不透明填充会把垫图完全盖住；因此底图可见时改为半透明白底，网格与边框照常绘制。
  const backgroundVisible = useWorkbench(
    (s) => s.layers.background && Boolean(s.layout?.backgroundLayer?.sourceUri),
  );
  if (!layout) return null;
  const bb = rectBBox(layout.floorBoundary);
  const topLeft = worldToScreen(vp, bb.minX, bb.maxY);
  const bottomRight = worldToScreen(vp, bb.maxX, bb.minY);
  const xs: number[] = [];
  for (let x = Math.ceil(bb.minX); x <= Math.floor(bb.maxX); x += 1) xs.push(x);
  const ys: number[] = [];
  for (let y = Math.ceil(bb.minY); y <= Math.floor(bb.maxY); y += 1) ys.push(y);
  const topMid = worldToScreen(vp, (bb.minX + bb.maxX) / 2, bb.maxY);

  return (
    <g>
      <rect
        x={topLeft.x}
        y={topLeft.y}
        width={bottomRight.x - topLeft.x}
        height={bottomRight.y - topLeft.y}
        rx={3}
        style={{
          fill: 'var(--canvas-floor-fill)',
          fillOpacity: backgroundVisible ? 0.18 : 1,
          stroke: 'var(--canvas-floor-stroke)',
          strokeWidth: 1.6,
        }}
      />
      {xs.map((x) => {
        const major = x % 5 === 0;
        const a = worldToScreen(vp, x, bb.minY);
        const b = worldToScreen(vp, x, bb.maxY);
        return (
          <g key={`grid-x-${x}`}>
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              style={{
                stroke: major ? 'var(--canvas-grid-major)' : 'var(--canvas-grid-minor)',
                strokeWidth: major ? 1 : 0.7,
              }}
            />
            {major ? (
              <text
                x={a.x}
                y={a.y + 14}
                textAnchor="middle"
                fontSize={10.5}
                className="num"
                style={{ fill: 'var(--canvas-axis-text)' }}
              >
                {x}m
              </text>
            ) : null}
          </g>
        );
      })}
      {ys.map((y) => {
        const major = y % 5 === 0;
        const a = worldToScreen(vp, bb.minX, y);
        const b = worldToScreen(vp, bb.maxX, y);
        return (
          <g key={`grid-y-${y}`}>
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              style={{
                stroke: major ? 'var(--canvas-grid-major)' : 'var(--canvas-grid-minor)',
                strokeWidth: major ? 1 : 0.7,
              }}
            />
            {major ? (
              <text
                x={a.x - 8}
                y={a.y + 3.5}
                textAnchor="end"
                fontSize={10.5}
                className="num"
                style={{ fill: 'var(--canvas-axis-text)' }}
              >
                {y}m
              </text>
            ) : null}
          </g>
        );
      })}
      <text
        x={topMid.x}
        y={topMid.y - 8}
        textAnchor="middle"
        fontSize={11}
        fontWeight={500}
        style={{ fill: 'var(--canvas-axis-text)' }}
      >
        厂房边界 {bb.maxX - bb.minX}m × {bb.maxY - bb.minY}m（右手系 SI：原点左下角，+Y 向北）
      </text>
    </g>
  );
}

function ObstacleLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const selection = useWorkbench((s) => s.selection);
  if (!layout) return null;

  return (
    <g>
      {layout.obstacles.map((obstacle) => {
        const points = obstacle.polygon.map((pt) => worldToScreen(vp, pt.x, pt.y));
        const isSelected = selection?.type === 'obstacle' && selection.id === obstacle.obstacleId;
        const isNoGo = obstacle.obstacleType === 'no_go_zone';
        const bbox = rectBBox(obstacle.polygon);
        const center = worldToScreen(vp, (bbox.minX + bbox.maxX) / 2, (bbox.minY + bbox.maxY) / 2);
        const tall = bbox.maxY - bbox.minY > (bbox.maxX - bbox.minX) * 1.4;
        return (
          <g
            key={obstacle.obstacleId}
            data-ctx-type="obstacle"
            data-ctx-id={obstacle.obstacleId}
            style={{ cursor: 'pointer' }}
          >
            <path
              d={`${pathD(points)} Z`}
              style={{
                fill: isNoGo ? 'var(--obstacle-nogo-fill)' : 'url(#wallHatch)',
                stroke: isSelected
                  ? 'var(--color-primary)'
                  : isNoGo
                    ? 'var(--obstacle-nogo-stroke)'
                    : 'var(--obstacle-stroke)',
                strokeWidth: isSelected ? 2.4 : 1.3,
                strokeDasharray: isNoGo ? '5 3' : undefined,
              }}
            />
            <text
              x={center.x}
              y={center.y}
              textAnchor="middle"
              dominantBaseline="central"
              fontSize={10}
              fontWeight={600}
              transform={tall ? `rotate(-90 ${center.x} ${center.y})` : undefined}
              style={{
                fill: isNoGo ? 'var(--obstacle-nogo-text)' : 'var(--obstacle-text)',
                pointerEvents: 'none',
              }}
            >
              {obstacle.displayName}
            </text>
          </g>
        );
      })}
    </g>
  );
}

function AisleLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const evaluation = useWorkbench((s) => s.evaluation);
  const selection = useWorkbench((s) => s.selection);
  const aisleLoad = useWorkbench((s) => s.layers.aisleLoad);
  const viewMode = useWorkbench((s) => s.viewMode);
  const pendingCorridorFrom = useWorkbench((s) => s.pendingCorridorFrom);
  if (!layout) return null;

  const nodesById = new Map(layout.aisleGraph.nodes.map((node) => [node.nodeId, node]));
  const loadById = new Map((evaluation?.edgeLoads ?? []).map((load) => [load.edgeId, load]));
  const maxTrips = Math.max(1, ...(evaluation?.edgeLoads ?? []).map((load) => load.totalTrips));
  const doorEdge = layout.aisleGraph.edges.find((edge) => edge.edgeId === 'e-door');
  const doorFrom = doorEdge ? nodesById.get(doorEdge.fromNodeId) : undefined;
  const doorTo = doorEdge ? nodesById.get(doorEdge.toNodeId) : undefined;

  return (
    <g>
      {layout.aisleGraph.edges.map((edge) => {
        const from = nodesById.get(edge.fromNodeId);
        const to = nodesById.get(edge.toNodeId);
        if (!from || !to) return null;
        const a = worldToScreen(vp, from.x, from.y);
        const b = worldToScreen(vp, to.x, to.y);
        const load = loadById.get(edge.edgeId);
        const trips = load?.totalTrips ?? 0;
        const isSelected = selection?.type === 'edge' && selection.id === edge.edgeId;

        let bandColor = 'var(--aisle-band)';
        let centerColor = 'var(--aisle-center)';
        let strokeWidth = Math.max(4, edge.widthM * vp.scale * 0.48);

        if (aisleLoad) {
          const ratio = trips / maxTrips;
          if (trips === 0) {
            bandColor = 'var(--aisle-load-zero-band)';
            centerColor = 'var(--aisle-load-zero-center)';
          } else if (ratio < 0.45) {
            bandColor = 'var(--aisle-load-low-band)';
            centerColor = 'var(--aisle-load-low-center)';
          } else if (ratio < 0.78) {
            bandColor = 'var(--aisle-load-mid-band)';
            centerColor = 'var(--aisle-load-mid-center)';
          } else {
            bandColor = 'var(--aisle-load-high-band)';
            centerColor = 'var(--aisle-load-high-center)';
          }
          strokeWidth = Math.max(5, 4 + ratio * 12);
        } else if (edge.edgeId === 'e-door') {
          bandColor = 'var(--aisle-door-band)';
          centerColor = 'var(--aisle-door-center)';
        }
        if (isSelected) {
          bandColor = 'var(--aisle-band-selected)';
          centerColor = 'var(--aisle-center-selected)';
        }

        const midX = (a.x + b.x) / 2;
        const midY = (a.y + b.y) / 2;

        return (
          <g key={edge.edgeId} data-ctx-type="edge" data-ctx-id={edge.edgeId} style={{ cursor: 'pointer' }}>
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              strokeLinecap="round"
              style={{ stroke: bandColor, strokeWidth }}
            />
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              strokeLinecap="round"
              strokeDasharray="4 4"
              style={{ stroke: centerColor, strokeWidth: isSelected ? 1.8 : 1 }}
            />
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              style={{ stroke: 'var(--canvas-hit)', strokeWidth: 14 }}
            />
            {aisleLoad && trips > 0 ? (
              <g style={{ pointerEvents: 'none' }}>
                <rect
                  x={midX - 18}
                  y={midY - 8}
                  width={36}
                  height={15}
                  rx={4}
                  style={{
                    fill: 'var(--color-surface)',
                    fillOpacity: 0.92,
                    stroke: centerColor,
                    strokeWidth: 0.9,
                  }}
                />
                <text
                  x={midX}
                  y={midY}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={9.5}
                  fontWeight={600}
                  className="num"
                  style={{ fill: 'var(--color-text)' }}
                >
                  {fmt(trips, 0)}
                </text>
              </g>
            ) : null}
          </g>
        );
      })}

      {layout.aisleGraph.nodes.map((node) => {
        const point = worldToScreen(vp, node.x, node.y);
        const isolated = !layout.aisleGraph.edges.some(
          (edge) => edge.fromNodeId === node.nodeId || edge.toNodeId === node.nodeId,
        );
        const isPending = pendingCorridorFrom === node.nodeId;
        return (
          <g key={node.nodeId} data-ctx-type="node" data-ctx-id={node.nodeId} style={{ cursor: 'pointer' }}>
            <circle
              cx={point.x}
              cy={point.y}
              r={isolated || isPending ? 5 : 2.8}
              style={{
                fill: isolated
                  ? 'var(--aisle-node-isolated)'
                  : isPending
                    ? 'var(--color-primary)'
                    : 'var(--color-surface)',
                stroke: isolated ? 'var(--aisle-node-isolated-stroke)' : 'var(--aisle-center)',
                strokeWidth: isolated || isPending ? 1.5 : 1.1,
              }}
            />
            <circle cx={point.x} cy={point.y} r={9} style={{ fill: 'var(--canvas-hit)' }} />
            {viewMode === 'engineering' ? (
              <text
                x={point.x + 5}
                y={point.y - 5}
                fontSize={9}
                className="mono"
                style={{
                  fill: isolated ? 'var(--color-bad)' : 'var(--canvas-axis-text)',
                  pointerEvents: 'none',
                }}
              >
                {node.nodeId}
              </text>
            ) : null}
          </g>
        );
      })}

      {/* 窄门徽标绘制在通道层末尾，避免底边被走廊灰带遮挡 */}
      {doorFrom && doorTo ? (
        <g style={{ pointerEvents: 'none' }}>
          <rect
            x={worldToScreen(vp, (doorFrom.x + doorTo.x) / 2, (doorFrom.y + doorTo.y) / 2).x - 28}
            y={worldToScreen(vp, (doorFrom.x + doorTo.x) / 2, (doorFrom.y + doorTo.y) / 2).y - 24}
            width={56}
            height={16}
            rx={4}
            style={{
              fill: 'var(--door-badge-bg)',
              stroke: 'var(--door-badge-stroke)',
              strokeWidth: 1,
            }}
          />
          <text
            x={worldToScreen(vp, (doorFrom.x + doorTo.x) / 2, (doorFrom.y + doorTo.y) / 2).x}
            y={worldToScreen(vp, (doorFrom.x + doorTo.x) / 2, (doorFrom.y + doorTo.y) / 2).y - 16}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={9.5}
            fontWeight={600}
            style={{ fill: 'var(--door-badge-text)' }}
          >
            {doorEdge ? `${doorEdge.widthM}m 窄门` : '窄门'}
          </text>
        </g>
      ) : null}
    </g>
  );
}

function StationLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const selection = useWorkbench((s) => s.selection);
  const viewMode = useWorkbench((s) => s.viewMode);
  const tool = useWorkbench((s) => s.tool);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const pendingPlace = useWorkbench((s) => s.pendingPlace);
  if (!layout) return null;

  return (
    <g>
      {layout.placements.map((placement) => {
        const roleId = placement.targetRef.id;
        const role = findRole(caseDetail, roleId);
        const style = roleSpaceStyle(role);
        const worldPts = worldPolygon(
          placement.footprintPolygon,
          placement.posX,
          placement.posY,
          placement.rotationDeg,
        );
        const screenPts = worldPts.map((pt) => worldToScreen(vp, pt.x, pt.y));
        const isSelected = selection?.type === 'role' && selection.id === roleId;
        const canDrag = !isReadOnly && !placement.isLocked && tool === 'select' && !pendingPlace;
        const center = worldToScreen(vp, placement.posX, placement.posY);
        const bbox = rectBBox(screenPts);

        return (
          <g
            key={roleId}
            data-ctx-type="role"
            data-ctx-id={roleId}
            style={{ cursor: canDrag ? 'move' : 'pointer' }}
          >
            <path
              d={`${pathD(screenPts)} Z`}
              style={{
                fill: style.fill,
                fillOpacity: 0.94,
                stroke: isSelected ? 'var(--color-primary)' : style.stroke,
                strokeWidth: isSelected ? 2.6 : 1.4,
              }}
            />
            <text
              x={center.x}
              y={viewMode === 'engineering' ? center.y - 5 : center.y}
              textAnchor="middle"
              dominantBaseline="central"
              fontSize={Math.max(10, Math.min(12.5, vp.scale * 0.62))}
              fontWeight={700}
              style={{ fill: style.text, pointerEvents: 'none' }}
            >
              {role?.displayName ?? roleId}
            </text>
            {viewMode === 'engineering' ? (
              <text
                x={center.x}
                y={center.y + 9}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={9.5}
                className="mono"
                style={{ fill: style.text, opacity: 0.78, pointerEvents: 'none' }}
              >
                {`${roleId} (${placement.posX},${placement.posY})`}
              </text>
            ) : null}

            {placement.isLocked ? (
              <g style={{ pointerEvents: 'none' }}>
                <circle
                  cx={bbox.maxX - 11}
                  cy={bbox.minY + 10}
                  r={7}
                  style={{
                    fill: 'var(--color-surface)',
                    fillOpacity: 0.92,
                    stroke: 'var(--color-border-strong)',
                    strokeWidth: 0.9,
                  }}
                />
                <rect
                  x={bbox.maxX - 14}
                  y={bbox.minY + 9}
                  width={6}
                  height={4.5}
                  rx={1}
                  style={{ fill: 'var(--color-text-muted)' }}
                />
                <path
                  d={`M${bbox.maxX - 12.8},${bbox.minY + 9} v-1.6 a1.8,1.8 0 0 1 3.6,0 v1.6`}
                  style={{ fill: 'none', stroke: 'var(--color-text-muted)', strokeWidth: 1.1 }}
                />
              </g>
            ) : null}

            {placement.ioPorts.map((port) => {
              const portWorld = worldPortPoint(
                placement.posX,
                placement.posY,
                placement.rotationDeg,
                port.localX,
                port.localY,
              );
              const portScreen = worldToScreen(vp, portWorld.x, portWorld.y);
              return (
                <circle
                  key={port.portId}
                  cx={portScreen.x}
                  cy={portScreen.y}
                  r={3.8}
                  style={{
                    fill: 'var(--color-surface)',
                    stroke: style.stroke,
                    strokeWidth: 1.5,
                    pointerEvents: 'none',
                  }}
                />
              );
            })}
          </g>
        );
      })}
    </g>
  );
}

function HeatmapLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const evaluation = useWorkbench((s) => s.evaluation);
  const heatmapMode = useWorkbench((s) => s.layers.heatmapMode);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const comparison = useWorkbench((s) => s.comparison);
  const isPreview = useWorkbench((s) => s.isPreview);
  if (!layout || !evaluation) return null;

  const placementsById = new Map(layout.placements.map((p) => [p.targetRef.id, p]));
  const maxIntensity = Math.max(
    1,
    ...evaluation.heatmapSummary.map((entry) => entry.totalIntensity),
  );

  // 「较现状增减」：已保存情景读对比接口对应情景行的 deltaTotalIntensity（后端口径）；
  // 草稿预览时对比接口尚无该草稿行，用当前预览回执强度减对比基线工位强度（两条后端回执相减，仅作展示）。
  const currentRow = comparison?.scenarios.find((row) => row.scenarioId === scenarioId);
  const baselineRow = comparison?.scenarios.find(
    (row) => row.scenarioId === comparison?.baselineScenarioId,
  );
  const baselineIntensity = new Map(
    (baselineRow?.heatmapSummary ?? []).map((entry) => [entry.roleId, entry.totalIntensity]),
  );
  const deltaByRole = new Map<string, number>();
  if (heatmapMode === 'delta') {
    for (const entry of evaluation.heatmapSummary) {
      const fromCompare = isPreview
        ? undefined
        : currentRow?.heatmapSummary.find((row) => row.roleId === entry.roleId)
            ?.deltaTotalIntensity;
      const base = baselineIntensity.get(entry.roleId);
      const delta = fromCompare ?? (base === undefined ? undefined : entry.totalIntensity - base);
      if (delta !== undefined) deltaByRole.set(entry.roleId, delta);
    }
  }

  return (
    <g style={{ pointerEvents: 'none' }}>
      {evaluation.heatmapSummary.map((entry) => {
        const placement = placementsById.get(entry.roleId);
        if (!placement) return null;
        const center = worldToScreen(vp, placement.posX, placement.posY);

        if (heatmapMode === 'delta') {
          const delta = deltaByRole.get(entry.roleId) ?? 0;
          if (Math.abs(delta) < 0.01) return null;
          const radius = Math.min(48, 12 + Math.abs(delta) * 0.45);
          const color = delta > 0 ? 'var(--heat-delta-up)' : 'var(--heat-delta-down)';
          return (
            <g key={entry.roleId}>
              <circle
                cx={center.x}
                cy={center.y}
                r={radius}
                style={{ fill: color, fillOpacity: 0.22, stroke: color, strokeWidth: 1.5 }}
              />
              <rect
                x={center.x - 19}
                y={center.y + 13}
                width={38}
                height={15}
                rx={4}
                style={{ fill: 'var(--color-surface)', stroke: color, strokeWidth: 0.9 }}
              />
              <text
                x={center.x}
                y={center.y + 20.5}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={9.5}
                fontWeight={700}
                className="num"
                style={{ fill: color }}
              >
                {`${delta > 0 ? '+' : ''}${fmt(delta, 0)}`}
              </text>
            </g>
          );
        }

        const ratio = entry.totalIntensity / maxIntensity;
        const radius = 14 + ratio * Math.min(34, vp.scale * 1.9);
        const fill = ratio > 0.7 ? 'var(--heat-high)' : ratio > 0.4 ? 'var(--heat-mid)' : 'var(--heat-low)';
        const stroke =
          ratio > 0.7
            ? 'var(--heat-high-stroke)'
            : ratio > 0.4
              ? 'var(--heat-mid-stroke)'
              : 'var(--heat-low-stroke)';
        return (
          <circle
            key={entry.roleId}
            cx={center.x}
            cy={center.y}
            r={radius}
            style={{ fill, fillOpacity: 0.2 + ratio * 0.16, stroke, strokeWidth: 1.2 }}
          />
        );
      })}
    </g>
  );
}

function FlowLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const evaluation = useWorkbench((s) => s.evaluation);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const routeMode = useWorkbench((s) => s.routeMode);
  const modeFilter = useWorkbench((s) => s.modeFilter);
  const selection = useWorkbench((s) => s.selection);
  const hoverFlowId = useWorkbench((s) => s.hoverFlowId);
  if (!layout || !evaluation) return null;

  const placementsById = new Map(layout.placements.map((p) => [p.targetRef.id, p]));
  const nodesById = new Map(layout.aisleGraph.nodes.map((n) => [n.nodeId, n]));
  const focusFlowId =
    hoverFlowId ?? (selection?.type === 'flow' ? selection.id : null);

  const flows = evaluation.flows.filter((flow) => {
    if (modeFilter === 'all') return true;
    if (modeFilter === 'subjective') return isSubjectiveFlow(flow);
    return flow.transportMode === modeFilter && !isSubjectiveFlow(flow);
  });

  return (
    <g>
      {flows.map((flow) => {
        const source = placementsById.get(flow.fromRoleId);
        const target = placementsById.get(flow.toRoleId);
        if (!source || !target) return null;
        const spec = findFlowSpec(caseDetail, flow.flowId);
        const startWorld = resolvePortPoint(source, spec?.fromPortId, 'out');
        const endWorld = resolvePortPoint(target, spec?.toPortId, 'in');
        const isFocus = focusFlowId === flow.flowId;
        const dimOthers = Boolean(focusFlowId) && !isFocus;
        const strokeColor = flowStrokeColor(flow, isFocus);
        const marker = flowMarkerId(flow, isFocus);
        const width = isFocus ? 3.8 : Math.max(1.4, Math.min(3.4, 1.1 + flow.intensity * 0.045));
        const opacity = dimOthers ? 0.14 : isFocus ? 1 : 0.62;

        if (!flow.reachable) {
          // 不可达流线只标红断路警示，严禁画穿墙直线
          const s1 = worldToScreen(vp, startWorld.x, startWorld.y);
          const s2 = worldToScreen(vp, endWorld.x, endWorld.y);
          return (
            <g
              key={flow.flowId}
              data-ctx-type="flow"
              data-ctx-id={flow.flowId}
              opacity={opacity}
              style={{ cursor: 'pointer' }}
            >
              {[
                { point: s1, tag: '起点断路' },
                { point: s2, tag: '终点无接入' },
              ].map((markerPoint) => (
                <g key={markerPoint.tag}>
                  <circle
                    cx={markerPoint.point.x}
                    cy={markerPoint.point.y}
                    r={9}
                    strokeDasharray="3 2"
                    style={{
                      fill: 'var(--unreachable-bg)',
                      stroke: 'var(--unreachable-stroke)',
                      strokeWidth: 2,
                    }}
                  />
                  <line
                    x1={markerPoint.point.x - 3.5}
                    y1={markerPoint.point.y - 3.5}
                    x2={markerPoint.point.x + 3.5}
                    y2={markerPoint.point.y + 3.5}
                    style={{ stroke: 'var(--unreachable-cross)', strokeWidth: 2 }}
                  />
                  <line
                    x1={markerPoint.point.x + 3.5}
                    y1={markerPoint.point.y - 3.5}
                    x2={markerPoint.point.x - 3.5}
                    y2={markerPoint.point.y + 3.5}
                    style={{ stroke: 'var(--unreachable-cross)', strokeWidth: 2 }}
                  />
                </g>
              ))}
              <rect
                x={s2.x - 38}
                y={s2.y + 12}
                width={76}
                height={18}
                rx={9}
                style={{
                  fill: 'var(--unreachable-bg)',
                  stroke: 'var(--unreachable-stroke)',
                  strokeWidth: 1.1,
                }}
              />
              <text
                x={s2.x}
                y={s2.y + 21}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={10}
                fontWeight={700}
                style={{ fill: 'var(--unreachable-text)' }}
              >
                路径不可达
              </text>
            </g>
          );
        }

        const nodePoints = (flow.nodePath ?? [])
          .map((nodeId) => nodesById.get(nodeId))
          .filter((node): node is NonNullable<typeof node> => Boolean(node))
          .map((node) => ({ x: node.x, y: node.y }));
        const routedWorld = [startWorld, ...nodePoints, endWorld];
        const routedScreen = routedWorld.map((pt) => worldToScreen(vp, pt.x, pt.y));
        const s1 = worldToScreen(vp, startWorld.x, startWorld.y);
        const s2 = worldToScreen(vp, endWorld.x, endWorld.y);
        const routedD = pathD(routedScreen);

        return (
          <g
            key={flow.flowId}
            data-ctx-type="flow"
            data-ctx-id={flow.flowId}
            opacity={opacity}
            style={{ cursor: 'pointer' }}
          >
            {routeMode !== 'actual' ? (
              <>
                <line
                  x1={s1.x}
                  y1={s1.y}
                  x2={s2.x}
                  y2={s2.y}
                  strokeDasharray={routeMode === 'both' ? '4 4' : undefined}
                  opacity={routeMode === 'both' ? 0.5 : 1}
                  markerEnd={routeMode === 'euclid' ? marker : undefined}
                  style={{ stroke: strokeColor, strokeWidth: routeMode === 'both' ? 1.1 : width }}
                />
                {routeMode === 'euclid' ? (
                  <line
                    x1={s1.x}
                    y1={s1.y}
                    x2={s2.x}
                    y2={s2.y}
                    style={{ stroke: 'var(--canvas-hit)', strokeWidth: 12 }}
                  />
                ) : null}
              </>
            ) : null}

            {routeMode !== 'euclid' ? (
              <>
                <path
                  d={routedD}
                  className={isFocus ? 'flow-animated' : undefined}
                  markerEnd={marker}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                  strokeDasharray={isFocus ? '7 5' : isSubjectiveFlow(flow) ? '3 3' : undefined}
                  style={{ fill: 'none', stroke: strokeColor, strokeWidth: width }}
                />
                <path d={routedD} style={{ fill: 'none', stroke: 'var(--canvas-hit)', strokeWidth: 12 }} />
              </>
            ) : null}
          </g>
        );
      })}
    </g>
  );
}

function ViolationLayer() {
  const layout = useWorkbench((s) => s.layout);
  const vp = useWorkbench((s) => s.vp);
  const evaluation = useWorkbench((s) => s.evaluation);
  if (!layout || !evaluation) return null;

  const placementsById = new Map(layout.placements.map((p) => [p.targetRef.id, p]));

  return (
    <g style={{ pointerEvents: 'none' }}>
      {evaluation.receipt.violations.map((violation, index) => {
        const roles = violation.affectedRoles ?? [];
        if (roles.length < 2) return null;
        const first = placementsById.get(roles[0].id);
        const second = placementsById.get(roles[1].id);
        if (!first || !second) return null;

        if (violation.violationType === 'STATION_OVERLAP') {
          const a = rectBBox(worldPolygon(first.footprintPolygon, first.posX, first.posY, first.rotationDeg));
          const b = rectBBox(worldPolygon(second.footprintPolygon, second.posX, second.posY, second.rotationDeg));
          const ix1 = Math.max(a.minX, b.minX);
          const iy1 = Math.max(a.minY, b.minY);
          const ix2 = Math.min(a.maxX, b.maxX);
          const iy2 = Math.min(a.maxY, b.maxY);
          if (ix2 <= ix1 || iy2 <= iy1) return null;
          const s1 = worldToScreen(vp, ix1, iy2);
          const s2 = worldToScreen(vp, ix2, iy1);
          const midX = (s1.x + s2.x) / 2;
          const midY = (s1.y + s2.y) / 2;
          return (
            <g key={`violation-${index}`}>
              <rect
                x={s1.x}
                y={s1.y}
                width={s2.x - s1.x}
                height={s2.y - s1.y}
                style={{
                  fill: 'url(#overlapHatch)',
                  stroke: 'var(--violation-hard)',
                  strokeWidth: 2.2,
                }}
              />
              <rect
                x={midX - 38}
                y={midY - 10}
                width={76}
                height={19}
                rx={9}
                style={{ fill: 'var(--color-bad)' }}
              />
              <text
                x={midX}
                y={midY}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={10}
                fontWeight={700}
                className="num"
                style={{ fill: 'var(--violation-badge-text)' }}
              >
                {`重叠 ${fmt(violation.measuredValueM, 1)}m²`}
              </text>
            </g>
          );
        }

        if (violation.violationType === 'MIN_DISTANCE_VIOLATION') {
          const polyA = worldPolygon(first.footprintPolygon, first.posX, first.posY, first.rotationDeg);
          const polyB = worldPolygon(second.footprintPolygon, second.posX, second.posY, second.rotationDeg);
          const pair = closestPair(polyA, polyB);
          const s1 = worldToScreen(vp, pair.a.x, pair.a.y);
          const s2 = worldToScreen(vp, pair.b.x, pair.b.y);
          const isHard = violation.severity === 'hard_gate';
          const color = isHard ? 'var(--violation-hard)' : 'var(--violation-warn)';
          const midX = (s1.x + s2.x) / 2;
          const midY = (s1.y + s2.y) / 2;
          return (
            <g key={`violation-${index}`}>
              <line
                x1={s1.x}
                y1={s1.y}
                x2={s2.x}
                y2={s2.y}
                strokeDasharray="5 3"
                style={{ stroke: color, strokeWidth: 2 }}
              />
              <circle cx={s1.x} cy={s1.y} r={3.5} style={{ fill: color }} />
              <circle cx={s2.x} cy={s2.y} r={3.5} style={{ fill: color }} />
              <rect
                x={midX - 42}
                y={midY - 9}
                width={84}
                height={17}
                rx={8}
                style={{ fill: 'var(--color-surface)', stroke: color, strokeWidth: 1.3 }}
              />
              <text
                x={midX}
                y={midY}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={9.5}
                fontWeight={700}
                className="num"
                style={{ fill: isHard ? 'var(--violation-hard-text)' : 'var(--violation-warn-text)' }}
              >
                {`${fmt(violation.measuredValueM, 2)}m < ${fmt(violation.requiredValueM, 1)}m`}
              </text>
            </g>
          );
        }

        return null;
      })}
    </g>
  );
}

function closestPointOnSegment(p: Point, a: Point, b: Point): { point: Point; d: number } {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const lengthSq = dx * dx + dy * dy;
  let t = lengthSq > 1e-12 ? ((p.x - a.x) * dx + (p.y - a.y) * dy) / lengthSq : 0;
  t = Math.max(0, Math.min(1, t));
  const point = { x: a.x + t * dx, y: a.y + t * dy };
  return { point, d: distance(p, point) };
}

function closestPair(polyA: Point[], polyB: Point[]): { a: Point; b: Point; d: number } {
  let best = { a: polyA[0], b: polyB[0], d: Number.POSITIVE_INFINITY };
  for (const p of polyA) {
    for (let j = 0; j < polyB.length; j += 1) {
      const q = closestPointOnSegment(p, polyB[j], polyB[(j + 1) % polyB.length]);
      if (q.d < best.d) best = { a: p, b: q.point, d: q.d };
    }
  }
  for (const q of polyB) {
    for (let i = 0; i < polyA.length; i += 1) {
      const hit = closestPointOnSegment(q, polyA[i], polyA[(i + 1) % polyA.length]);
      if (hit.d < best.d) best = { a: hit.point, b: q, d: hit.d };
    }
  }
  return best;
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
            <defs>
              <pattern
                id="wallHatch"
                width="8"
                height="8"
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(45)"
              >
                <rect width="8" height="8" style={{ fill: 'var(--canvas-wall-hatch-bg)' }} />
                <line
                  x1="0"
                  y1="0"
                  x2="0"
                  y2="8"
                  style={{ stroke: 'var(--canvas-wall-hatch-line)', strokeWidth: 2 }}
                />
              </pattern>
              <pattern
                id="overlapHatch"
                width="7"
                height="7"
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(-45)"
              >
                <rect width="7" height="7" style={{ fill: 'var(--canvas-overlap-hatch-bg)' }} />
                <line
                  x1="0"
                  y1="0"
                  x2="0"
                  y2="7"
                  style={{ stroke: 'var(--canvas-overlap-hatch-line)', strokeWidth: 2 }}
                />
              </pattern>
              <marker id="arrowForklift" markerWidth="7" markerHeight="7" refX="5.5" refY="3.5" orient="auto">
                <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-forklift)' }} />
              </marker>
              <marker id="arrowCart" markerWidth="7" markerHeight="7" refX="5.5" refY="3.5" orient="auto">
                <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-cart)' }} />
              </marker>
              <marker id="arrowActive" markerWidth="7" markerHeight="7" refX="5.5" refY="3.5" orient="auto">
                <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-active)' }} />
              </marker>
              <marker id="arrowSubj" markerWidth="7" markerHeight="7" refX="5.5" refY="3.5" orient="auto">
                <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-subjective)' }} />
              </marker>
            </defs>
            <g id="layer-background">{layers.background ? <BackgroundLayer /> : null}</g>
            <g id="layer-floor">{layers.floor ? <FloorLayer /> : null}</g>
            <g id="layer-obstacles">{layers.obstacles ? <ObstacleLayer /> : null}</g>
            <g id="layer-aisles">{layers.aisles ? <AisleLayer /> : null}</g>
            <g id="layer-stations">{layers.stations ? <StationLayer /> : null}</g>
            <g id="layer-heatmap">{layers.heatmap ? <HeatmapLayer /> : null}</g>
            <g id="layer-flows">{layers.flows ? <FlowLayer /> : null}</g>
            <g id="layer-violations">{layers.violations ? <ViolationLayer /> : null}</g>
            <g id="layer-ruler">
              <RulerLayer />
            </g>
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

          <LayerPopover />
          <PalettePanel />
          <CanvasToolbar />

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
