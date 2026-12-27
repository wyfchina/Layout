/**
 * 画布图层单一来源（厂房边界 / 障碍 / 通道 / 工位 / 热力 / 流线 / 违约）。
 *
 * 主画布（CanvasStage）与只读联动预览（LinkedPreviewCanvas）共用同一套图层组件，
 * 通过 SceneContext 注入数据与视口，避免重复写两套 SVG 图层。
 *
 * 聚光灯强高亮：选中工位 / 通道段 / 流线时，目标对象叠加「白底衬边 + 醒目橙红外框 + 脉动外环」，
 * 非目标对象压暗；所有色值与透明度一律引用 tokens.css 语义令牌，组件内禁止硬编码。
 */

import { createContext, useContext, useMemo, type ReactNode } from 'react';

import type {
  CaseDetail,
  ComparisonPayload,
  EvaluationPayload,
  FeasibilityCell,
  FeasibilityMapResponse,
  FlowEvaluation,
  Layout2D,
  Placement,
  Point,
} from '../api/types';
import {
  findFlowSpec,
  findRole,
  type Layers,
  type PlaceKind,
  type RouteMode,
  type Selection,
  type Tool,
  type ViewMode,
} from '../store/useWorkbench';
import {
  distance,
  isAxisAlignedRect,
  polygonCentroid,
  rectBBox,
  signedArea,
  worldPolygon,
  worldPortPoint,
  worldToScreen,
  type Viewport,
} from '../utils/coords';
import {
  flowMarkerId,
  flowStrokeColor,
  fmt,
  isSubjectiveFlow,
  roleSpaceStyle,
} from '../utils/labels';
import {
  DIM_OPACITY,
  FLOW_DIM_OPACITY,
  flowBadgeText,
  isEdgeTarget,
  isFlowDimmed,
  isFlowLit,
  isSpotlightActive,
  isSpotlightPair,
  pairBadgeText,
  polylineMidpoint,
  spotlightEndpointTag,
  stationBadgeText,
  stationSpotlight,
  tripsBadgeText,
} from '../utils/spotlight';

export interface SceneData {
  layout: Layout2D | null;
  vp: Viewport;
  evaluation: EvaluationPayload | null;
  caseDetail: CaseDetail | null;
  comparison: ComparisonPayload | null;
  scenarioId: string | null;
  isPreview: boolean;
  selection: Selection | null;
  hoverFlowId: string | null;
  layers: Layers;
  viewMode: ViewMode;
  routeMode: RouteMode;
  modeFilter: string;
  tool: Tool;
  isReadOnly: boolean;
  pendingPlace: PlaceKind | null;
  pendingCorridorFrom: string | null;
  /** 主画布为 true（保留 data-ctx-* 命中与编辑光标）；只读预览为 false */
  interactive: boolean;
  /** SVG defs id 前缀，避免同页两套画布 id 冲突 */
  idPrefix: string;
  /** 阶段 5B-2：可行域内存回执（主画布注入；只读联动预览不传即不渲染） */
  feasibilityData?: FeasibilityMapResponse | null;
  /** 阶段 5B-2：光标命中的栅格（悬停高亮） */
  hoveredFeasibilityCell?: FeasibilityCell | null;
}

const SceneContext = createContext<SceneData | null>(null);

export function SceneProvider({ value, children }: { value: SceneData; children: ReactNode }) {
  return <SceneContext.Provider value={value}>{children}</SceneContext.Provider>;
}

export function useScene(): SceneData {
  const scene = useContext(SceneContext);
  if (!scene) throw new Error('画布图层必须在 SceneProvider 内渲染');
  return scene;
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

export function pathD(points: Point[]): string {
  return points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)},${point.y.toFixed(2)}`)
    .join(' ');
}

/** 工位屏幕几何（主图层与聚光灯浮层共用，避免重复换算） */
function stationScreen(placement: Placement, vp: Viewport) {
  const worldPts = worldPolygon(
    placement.footprintPolygon,
    placement.posX,
    placement.posY,
    placement.rotationDeg,
  );
  const screenPts = worldPts.map((pt) => worldToScreen(vp, pt.x, pt.y));
  const center = worldToScreen(vp, placement.posX, placement.posY);
  const bbox = rectBBox(screenPts);
  return { screenPts, center, bbox, closedPath: `${pathD(screenPts)} Z` };
}

/** 浮出数据牌宽度（按字符数估算，避免依赖运行期测量） */
function badgeWidth(title: string, detail: string | null): number {
  const titleW = title.length * 12.5;
  const detailW = detail ? detail.length * 6.9 : 0;
  return Math.max(96, Math.ceil(Math.max(titleW, detailW) + 22));
}

/** 数值牌宽度：汉字按 11 px、其余按 6.4 px 估算（与工位牌 / 车次牌同一视觉口径） */
function plateWidth(text: string): number {
  let width = 0;
  for (const char of text) width += char.charCodeAt(0) > 0x2e80 ? 11 : 6.4;
  return Math.max(96, Math.ceil(width) + 20);
}

/* ------------------------------- defs ------------------------------- */

export function CanvasDefs({ idPrefix = '' }: { idPrefix?: string }) {
  return (
    <defs>
      <pattern
        id={`${idPrefix}wallHatch`}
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
        id={`${idPrefix}overlapHatch`}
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
      <marker
        id={`${idPrefix}arrowForklift`}
        markerWidth="7"
        markerHeight="7"
        refX="5.5"
        refY="3.5"
        orient="auto"
      >
        <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-forklift)' }} />
      </marker>
      <marker
        id={`${idPrefix}arrowCart`}
        markerWidth="7"
        markerHeight="7"
        refX="5.5"
        refY="3.5"
        orient="auto"
      >
        <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-cart)' }} />
      </marker>
      <marker
        id={`${idPrefix}arrowActive`}
        markerWidth="7"
        markerHeight="7"
        refX="5.5"
        refY="3.5"
        orient="auto"
      >
        <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-active)' }} />
      </marker>
      <marker
        id={`${idPrefix}arrowSubj`}
        markerWidth="7"
        markerHeight="7"
        refX="5.5"
        refY="3.5"
        orient="auto"
      >
        <path d="M0,1 L6,3.5 L0,6 z" style={{ fill: 'var(--flow-subjective)' }} />
      </marker>
    </defs>
  );
}

/* ------------------------------- 图层 ------------------------------- */

export function FloorLayer() {
  const { layout, vp, layers, idPrefix } = useScene();
  // 底图垫图位于本图层之下：厂房面若保持不透明填充会盖住垫图，因此底图可见时改为半透明白底。
  const backgroundVisible = layers.background && Boolean(layout?.backgroundLayer?.sourceUri);
  if (!layout) return null;
  const bb = rectBBox(layout.floorBoundary);
  const topLeft = worldToScreen(vp, bb.minX, bb.maxY);
  const bottomRight = worldToScreen(vp, bb.maxX, bb.minY);
  const xs: number[] = [];
  for (let x = Math.ceil(bb.minX); x <= Math.floor(bb.maxX); x += 1) xs.push(x);
  const ys: number[] = [];
  for (let y = Math.ceil(bb.minY); y <= Math.floor(bb.maxY); y += 1) ys.push(y);
  const topMid = worldToScreen(vp, (bb.minX + bb.maxX) / 2, bb.maxY);

  // 非矩形厂房（L 型 / 切角等）：按 floorBoundary 真实顶点绘制闭合 <path>，
  // 网格用同一轮廓的 <clipPath> 裁剪，做到「所见即所算」；矩形厂房保持既有 <rect rx=3> 外观。
  const isRect = isAxisAlignedRect(layout.floorBoundary);
  const floorPath = `${pathD(layout.floorBoundary.map((pt) => worldToScreen(vp, pt.x, pt.y)))} Z`;
  const areaM2 = Math.abs(signedArea(layout.floorBoundary));
  const floorStyle = {
    fill: 'var(--canvas-floor-fill)',
    fillOpacity: backgroundVisible ? 0.18 : 1,
    stroke: 'var(--canvas-floor-stroke)',
    strokeWidth: 1.6,
  };
  const title = isRect
    ? `厂房边界 ${bb.maxX - bb.minX}m × ${bb.maxY - bb.minY}m（右手系 SI：原点左下角，+Y 向北）`
    : `厂房边界 外包 ${bb.maxX - bb.minX}m × ${bb.maxY - bb.minY}m · 非矩形轮廓（${layout.floorBoundary.length} 顶点，实际面积 ${fmt(areaM2, 1)} m²）（右手系 SI：原点左下角，+Y 向北）`;

  return (
    <g>
      <defs>
        <clipPath id={`${idPrefix}floor-clip`}>
          <path d={floorPath} />
        </clipPath>
      </defs>
      {isRect ? (
        <rect
          x={topLeft.x}
          y={topLeft.y}
          width={bottomRight.x - topLeft.x}
          height={bottomRight.y - topLeft.y}
          rx={3}
          style={floorStyle}
        />
      ) : (
        <path d={floorPath} style={{ ...floorStyle, strokeLinejoin: 'round' }} />
      )}
      <g clipPath={`url(#${idPrefix}floor-clip)`}>
        {xs.map((x) => {
          const major = x % 5 === 0;
          const a = worldToScreen(vp, x, bb.minY);
          const b = worldToScreen(vp, x, bb.maxY);
          return (
            <line
              key={`grid-x-${x}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              style={{
                stroke: major ? 'var(--canvas-grid-major)' : 'var(--canvas-grid-minor)',
                strokeWidth: major ? 1 : 0.7,
              }}
            />
          );
        })}
        {ys.map((y) => {
          const major = y % 5 === 0;
          const a = worldToScreen(vp, bb.minX, y);
          const b = worldToScreen(vp, bb.maxX, y);
          return (
            <line
              key={`grid-y-${y}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              style={{
                stroke: major ? 'var(--canvas-grid-major)' : 'var(--canvas-grid-minor)',
                strokeWidth: major ? 1 : 0.7,
              }}
            />
          );
        })}
      </g>
      {xs.map((x) => {
        if (x % 5 !== 0) return null;
        const a = worldToScreen(vp, x, bb.minY);
        return (
          <text
            key={`axis-x-${x}`}
            x={a.x}
            y={a.y + 14}
            textAnchor="middle"
            fontSize={10.5}
            className="num"
            style={{ fill: 'var(--canvas-axis-text)' }}
          >
            {x}m
          </text>
        );
      })}
      {ys.map((y) => {
        if (y % 5 !== 0) return null;
        const a = worldToScreen(vp, bb.minX, y);
        return (
          <text
            key={`axis-y-${y}`}
            x={a.x - 8}
            y={a.y + 3.5}
            textAnchor="end"
            fontSize={10.5}
            className="num"
            style={{ fill: 'var(--canvas-axis-text)' }}
          >
            {y}m
          </text>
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
        {title}
      </text>
    </g>
  );
}

export function ObstacleLayer() {
  const { layout, vp, selection, interactive, idPrefix } = useScene();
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
            data-ctx-type={interactive ? 'obstacle' : undefined}
            data-ctx-id={interactive ? obstacle.obstacleId : undefined}
            style={{ cursor: interactive ? 'pointer' : 'default' }}
          >
            <path
              d={`${pathD(points)} Z`}
              style={{
                fill: isNoGo ? 'var(--obstacle-nogo-fill)' : `url(#${idPrefix}wallHatch)`,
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

export function AisleLayer() {
  const { layout, vp, evaluation, selection, layers, viewMode, pendingCorridorFrom, interactive } =
    useScene();
  if (!layout) return null;

  const nodesById = new Map(layout.aisleGraph.nodes.map((node) => [node.nodeId, node]));
  const loadById = new Map((evaluation?.edgeLoads ?? []).map((load) => [load.edgeId, load]));
  const maxTrips = Math.max(1, ...(evaluation?.edgeLoads ?? []).map((load) => load.totalTrips));
  const doorEdge = layout.aisleGraph.edges.find((edge) => edge.edgeId === 'e-door');
  const doorFrom = doorEdge ? nodesById.get(doorEdge.fromNodeId) : undefined;
  const doorTo = doorEdge ? nodesById.get(doorEdge.toNodeId) : undefined;
  const aisleLoad = layers.aisleLoad;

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
          <g
            key={edge.edgeId}
            data-ctx-type={interactive ? 'edge' : undefined}
            data-ctx-id={interactive ? edge.edgeId : undefined}
            style={{ cursor: interactive ? 'pointer' : 'default' }}
          >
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
          <g
            key={node.nodeId}
            data-ctx-type={interactive ? 'node' : undefined}
            data-ctx-id={interactive ? node.nodeId : undefined}
            style={{ cursor: interactive ? 'pointer' : 'default' }}
          >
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

export function StationLayer() {
  const {
    layout,
    vp,
    caseDetail,
    evaluation,
    selection,
    viewMode,
    tool,
    isReadOnly,
    pendingPlace,
    interactive,
  } = useScene();
  if (!layout) return null;

  const focusFlow =
    selection?.type === 'flow'
      ? (evaluation?.flows ?? []).find((flow) => flow.flowId === selection.id) ?? null
      : null;

  return (
    <g>
      {layout.placements.map((placement) => {
        const roleId = placement.targetRef.id;
        const role = findRole(caseDetail, roleId);
        const style = roleSpaceStyle(role);
        const { center, bbox, closedPath } = stationScreen(placement, vp);
        const spot = stationSpotlight(roleId, selection, focusFlow);
        const canDrag = interactive && !isReadOnly && !placement.isLocked && tool === 'select' && !pendingPlace;
        const title = role?.displayName ?? roleId;

        return (
          <g
            key={roleId}
            data-ctx-type={interactive ? 'role' : undefined}
            data-ctx-id={interactive ? roleId : undefined}
            style={{
              cursor: canDrag ? 'move' : interactive ? 'pointer' : 'default',
              opacity: spot === 'dim' ? DIM_OPACITY : 1,
            }}
          >
            <path
              d={closedPath}
              style={{
                fill: style.fill,
                fillOpacity: 0.94,
                stroke: style.stroke,
                strokeWidth: 1.4,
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
              {title}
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

export function HeatmapLayer() {
  const { layout, vp, evaluation, layers, scenarioId, comparison, isPreview } = useScene();
  if (!layout || !evaluation) return null;

  const heatmapMode = layers.heatmapMode;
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

export function FlowLayer() {
  const { layout, vp, evaluation, caseDetail, routeMode, modeFilter, selection, hoverFlowId, interactive, idPrefix } =
    useScene();
  if (!layout || !evaluation) return null;

  const placementsById = new Map(layout.placements.map((p) => [p.targetRef.id, p]));
  const nodesById = new Map(layout.aisleGraph.nodes.map((n) => [n.nodeId, n]));
  const spotlight = isSpotlightActive(selection) ? selection : null;
  const focusFlowId = hoverFlowId ?? (selection?.type === 'flow' ? selection.id : null);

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
        // 聚光灯（工位 / 通道段 / 流线）优先；无聚光灯时沿用悬停聚焦
        const isFocus = spotlight ? isFlowLit(flow, selection) : focusFlowId === flow.flowId;
        const dimOthers = spotlight
          ? isFlowDimmed(flow, selection)
          : Boolean(focusFlowId) && !isFocus;
        const strokeColor = flowStrokeColor(flow, isFocus);
        const marker = flowMarkerId(flow, isFocus, idPrefix);
        const width = isFocus ? 3.8 : Math.max(1.4, Math.min(3.4, 1.1 + flow.intensity * 0.045));
        const opacity = dimOthers ? FLOW_DIM_OPACITY : isFocus ? 1 : 0.62;

        if (!flow.reachable) {
          // 不可达流线只标红断路警示，严禁画穿墙直线
          const s1 = worldToScreen(vp, startWorld.x, startWorld.y);
          const s2 = worldToScreen(vp, endWorld.x, endWorld.y);
          return (
            <g
              key={flow.flowId}
              data-ctx-type={interactive ? 'flow' : undefined}
              data-ctx-id={interactive ? flow.flowId : undefined}
              opacity={opacity}
              style={{ cursor: interactive ? 'pointer' : 'default' }}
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
                    x1={markerPoint.point.x - 3.5}
                    y1={markerPoint.point.y + 3.5}
                    x2={markerPoint.point.x + 3.5}
                    y2={markerPoint.point.y - 3.5}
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
            data-ctx-type={interactive ? 'flow' : undefined}
            data-ctx-id={interactive ? flow.flowId : undefined}
            opacity={opacity}
            style={{ cursor: interactive ? 'pointer' : 'default' }}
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

export function ViolationLayer() {
  const { layout, vp, evaluation, idPrefix } = useScene();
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
                  fill: `url(#${idPrefix}overlapHatch)`,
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

/**
 * 聚光灯浮层：始终绘制在所有图层之上，避免高亮描边与数据牌被流线穿过。
 * - 选中工位：白底衬边 + 醒目橙红外框 + 脉动外环，正上方浮出高对比度数据牌；
 * - 选中通道段：加粗高亮通道带 + 端点标记 + 车次牌；
 * - 选中流线：起止工位保持高亮并贴「起」「终」角标。
 */
export function SpotlightOverlay() {
  const { layout, vp, evaluation, caseDetail, selection } = useScene();
  if (!layout || !isSpotlightActive(selection)) return null;

  const heatById = new Map((evaluation?.heatmapSummary ?? []).map((entry) => [entry.roleId, entry]));
  const loadById = new Map((evaluation?.edgeLoads ?? []).map((load) => [load.edgeId, load]));
  const nodesById = new Map(layout.aisleGraph.nodes.map((node) => [node.nodeId, node]));
  const placementsById = new Map(layout.placements.map((item) => [item.targetRef.id, item]));
  const focusFlow =
    selection.type === 'flow'
      ? (evaluation?.flows ?? []).find((flow) => flow.flowId === selection.id) ?? null
      : null;
  const targetEdge = layout.aisleGraph.edges.find((edge) => isEdgeTarget(edge.edgeId, selection));

  const edgeFrom = targetEdge ? nodesById.get(targetEdge.fromNodeId) : undefined;
  const edgeTo = targetEdge ? nodesById.get(targetEdge.toNodeId) : undefined;

  // 数值牌锚点：可达取实际路径中点；不可达在起点上方偏移处
  const anchorOfFlow = (flow: FlowEvaluation): { x: number; y: number } | null => {
    const source = placementsById.get(flow.fromRoleId);
    const target = placementsById.get(flow.toRoleId);
    if (!source || !target) return null;
    const spec = findFlowSpec(caseDetail, flow.flowId);
    const startWorld = resolvePortPoint(source, spec?.fromPortId, 'out');
    const endWorld = resolvePortPoint(target, spec?.toPortId, 'in');
    const startScreen = worldToScreen(vp, startWorld.x, startWorld.y);
    if (!flow.reachable) return { x: startScreen.x, y: startScreen.y - 28 };
    return polylineMidpoint(
      [
        startWorld,
        ...(flow.nodePath ?? [])
          .map((nodeId) => nodesById.get(nodeId))
          .filter((node): node is NonNullable<typeof node> => Boolean(node))
          .map((node) => ({ x: node.x, y: node.y })),
        endWorld,
      ].map((point) => worldToScreen(vp, point.x, point.y)),
    );
  };

  // 选中流线：路径中点（不可达则在起点上方偏移处）渲染数值牌
  const flowPlate = (() => {
    if (!focusFlow) return null;
    const anchor = anchorOfFlow(focusFlow);
    if (!anchor) return null;
    return { text: flowBadgeText(focusFlow), x: anchor.x, y: anchor.y };
  })();

  // 阶段 5A-2：选中起止工位对时在主路径中点浮出聚合数据牌（共 N 条 · 总强度 X.X）
  const pairPlate = (() => {
    if (!isSpotlightPair(selection)) return null;
    const litFlows = (evaluation?.flows ?? []).filter((flow) => isFlowLit(flow, selection));
    const text = pairBadgeText(litFlows, selection);
    if (!text) return null;
    const mainFlow =
      litFlows
        .filter((flow) => flow.reachable)
        .reduce<FlowEvaluation | null>(
          (best, flow) => (!best || flow.intensity > best.intensity ? flow : best),
          null,
        ) ?? litFlows[0];
    const anchor = anchorOfFlow(mainFlow);
    if (!anchor) return null;
    return { text, x: anchor.x, y: anchor.y };
  })();

  const plates: Array<{ key: string; text: string; x: number; y: number }> = [];
  if (flowPlate) plates.push({ key: 'flow', ...flowPlate });
  if (pairPlate) plates.push({ key: 'pair', ...pairPlate });

  return (
    <g style={{ pointerEvents: 'none' }}>
      {targetEdge && edgeFrom && edgeTo
        ? (() => {
            const a = worldToScreen(vp, edgeFrom.x, edgeFrom.y);
            const b = worldToScreen(vp, edgeTo.x, edgeTo.y);
            const midX = (a.x + b.x) / 2;
            const midY = (a.y + b.y) / 2;
            const trips = loadById.get(targetEdge.edgeId)?.totalTrips ?? 0;
            const bandWidth = Math.max(5, Math.max(4, targetEdge.widthM * vp.scale * 0.48));
            return (
              <g>
                <line
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  strokeLinecap="round"
                  className="focus-pulse"
                  style={{ stroke: 'var(--focus-glow)', strokeWidth: bandWidth + 12 }}
                />
                <line
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  strokeLinecap="round"
                  style={{ stroke: 'var(--focus-ring-inner)', strokeWidth: bandWidth + 6 }}
                />
                <line
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  strokeLinecap="round"
                  style={{ stroke: 'var(--focus-ring-outer)', strokeWidth: bandWidth + 2.5 }}
                />
                <line
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  strokeLinecap="round"
                  strokeDasharray="4 4"
                  style={{ stroke: 'var(--focus-ring-inner)', strokeWidth: 1.6 }}
                />
                {[a, b].map((point, index) => (
                  <circle
                    key={index}
                    cx={point.x}
                    cy={point.y}
                    r={6}
                    style={{
                      fill: 'var(--focus-ring-inner)',
                      stroke: 'var(--focus-ring-outer)',
                      strokeWidth: 2.2,
                    }}
                  />
                ))}
                <rect
                  x={midX - 34}
                  y={midY - 30}
                  width={68}
                  height={20}
                  rx={6}
                  style={{
                    fill: 'var(--focus-badge-bg)',
                    stroke: 'var(--focus-ring-outer)',
                    strokeWidth: 1.2,
                  }}
                />
                <text
                  x={midX}
                  y={midY - 20}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={10.5}
                  fontWeight={700}
                  className="num"
                  style={{ fill: 'var(--focus-badge-text)' }}
                >
                  {tripsBadgeText(trips)}
                </text>
              </g>
            );
          })()
        : null}

      {plates.map((plate) => (
        <g key={plate.key} data-focus-plate={plate.key}>
          <rect
            x={plate.x - plateWidth(plate.text) / 2}
            y={plate.y - 10}
            width={plateWidth(plate.text)}
            height={20}
            rx={6}
            style={{
              fill: 'var(--focus-badge-bg)',
              stroke: 'var(--focus-ring-outer)',
              strokeWidth: 1.2,
            }}
          />
          <text
            x={plate.x}
            y={plate.y}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={10.5}
            fontWeight={700}
            className="num"
            style={{ fill: 'var(--focus-badge-text)' }}
          >
            {plate.text}
          </text>
        </g>
      ))}

      {layout.placements.map((placement) => {
        const roleId = placement.targetRef.id;
        const spot = stationSpotlight(roleId, selection, focusFlow);
        if (spot !== 'target' && spot !== 'endpoint') return null;
        const { center, bbox, closedPath } = stationScreen(placement, vp);
        const title = findRole(caseDetail, roleId)?.displayName ?? roleId;
        const isTarget = spot === 'target';
        const detail = isTarget ? stationBadgeText(heatById.get(roleId)) : null;
        const badgeW = badgeWidth(title, detail);
        const badgeH = detail ? 34 : 20;
        const badgeX = center.x - badgeW / 2;
        const badgeY = Math.max(4, bbox.minY - badgeH - 9);
        const tag = spot === 'endpoint' ? spotlightEndpointTag(roleId, selection, focusFlow) : null;

        return (
          <g key={roleId}>
            {isTarget ? (
              <path
                d={closedPath}
                className="focus-pulse"
                style={{ fill: 'none', stroke: 'var(--focus-glow)', strokeWidth: 13 }}
              />
            ) : null}
            <path d={closedPath} style={{ fill: 'none', stroke: 'var(--focus-ring-inner)', strokeWidth: 6.5 }} />
            <path d={closedPath} style={{ fill: 'none', stroke: 'var(--focus-ring-outer)', strokeWidth: 3 }} />

            {isTarget ? (
              <g>
                <rect
                  x={badgeX}
                  y={badgeY}
                  width={badgeW}
                  height={badgeH}
                  rx={6}
                  style={{
                    fill: 'var(--focus-badge-bg)',
                    stroke: 'var(--focus-ring-outer)',
                    strokeWidth: 1.3,
                  }}
                />
                <text
                  x={center.x}
                  y={badgeY + (detail ? 11 : badgeH / 2)}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={11.5}
                  fontWeight={700}
                  style={{ fill: 'var(--focus-badge-text)' }}
                >
                  {title}
                </text>
                {detail ? (
                  <text
                    x={center.x}
                    y={badgeY + 24.5}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize={10.5}
                    fontWeight={600}
                    className="num"
                    style={{ fill: 'var(--focus-badge-accent)' }}
                  >
                    {detail}
                  </text>
                ) : null}
              </g>
            ) : null}

            {tag ? (
              <g>
                <rect
                  x={bbox.minX - 9}
                  y={bbox.minY - 9}
                  width={19}
                  height={19}
                  rx={5}
                  style={{
                    fill: 'var(--focus-tag-bg)',
                    stroke: 'var(--focus-ring-inner)',
                    strokeWidth: 1.4,
                  }}
                />
                <text
                  x={bbox.minX + 0.5}
                  y={bbox.minY + 0.5}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={11}
                  fontWeight={700}
                  style={{ fill: 'var(--focus-tag-text)' }}
                >
                  {tag}
                </text>
              </g>
            ) : null}
          </g>
        );
      })}
    </g>
  );
}

/* ------------------------------- 阶段 5B-2：可行域 ------------------------------- */

const FEAS_FILL: Record<string, string> = {
  feasible: 'var(--feas-ok-fill)',
  warning: 'var(--feas-warn-fill)',
  infeasible: 'var(--feas-bad-fill)',
};

const FEAS_STROKE: Record<string, string> = {
  feasible: 'var(--feas-ok-stroke)',
  warning: 'var(--feas-warn-stroke)',
  infeasible: 'var(--feas-bad-stroke)',
};

/**
 * 阶段 5B-2 可行域图层（#45）：
 * - 按 effectiveGridStepM 画半透明红 / 黄 / 绿栅格（色值一律引用 tokens.css 语义令牌）；
 * - 最近可行位画吸附虚线圆环 + 当前位置到它的引导线；
 * - 光标命中格加粗描边（悬停浮条由 CanvasStage 渲染）。
 *
 * 纯展示：状态与原因全部来自后端回执，组件内不做任何几何或可行性推断。
 */
export function FeasibilityLayer() {
  const { vp, feasibilityData, hoveredFeasibilityCell } = useScene();
  const data = feasibilityData ?? null;

  // 栅格最多 4000 格：按回执与视口记忆化，悬停只重绘高亮框
  const cells = useMemo(() => {
    if (!data) return null;
    const stepPx = data.effectiveGridStepM * vp.scale;
    return data.cells.map((cell) => {
      const center = worldToScreen(vp, cell.x, cell.y);
      return (
        <rect
          key={`${cell.x},${cell.y}`}
          x={center.x - stepPx / 2}
          y={center.y - stepPx / 2}
          width={stepPx}
          height={stepPx}
          style={{
            fill: FEAS_FILL[cell.status] ?? 'var(--feas-bad-fill)',
            stroke: FEAS_STROKE[cell.status] ?? 'var(--feas-bad-stroke)',
            strokeWidth: 0.6,
          }}
        />
      );
    });
  }, [data, vp]);

  if (!data) return null;

  const stepPx = data.effectiveGridStepM * vp.scale;
  const hovered = hoveredFeasibilityCell ?? null;
  const hoveredCenter = hovered ? worldToScreen(vp, hovered.x, hovered.y) : null;
  const nearest = data.nearestFeasible;
  const currentCenter = worldToScreen(vp, data.currentStatus.posX, data.currentStatus.posY);
  const nearestCenter = nearest ? worldToScreen(vp, nearest.posX, nearest.posY) : null;

  return (
    <g style={{ pointerEvents: 'none' }}>
      {cells}
      {hovered && hoveredCenter ? (
        <rect
          x={hoveredCenter.x - stepPx / 2}
          y={hoveredCenter.y - stepPx / 2}
          width={stepPx}
          height={stepPx}
          style={{
            fill: 'none',
            stroke: FEAS_STROKE[hovered.status] ?? 'var(--feas-bad-stroke)',
            strokeWidth: 2.2,
          }}
        />
      ) : null}
      {nearest && nearestCenter ? (
        <g>
          <line
            x1={currentCenter.x}
            y1={currentCenter.y}
            x2={nearestCenter.x}
            y2={nearestCenter.y}
            style={{
              stroke: 'var(--feas-snap-ring)',
              strokeWidth: 1.5,
              strokeDasharray: '6 4',
            }}
          />
          <circle
            cx={nearestCenter.x}
            cy={nearestCenter.y}
            r={Math.max(7, stepPx * 0.45)}
            style={{
              fill: 'none',
              stroke: 'var(--feas-snap-ring)',
              strokeWidth: 2,
              strokeDasharray: '5 3',
            }}
          />
        </g>
      ) : null}
    </g>
  );
}
