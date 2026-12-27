/**
 * 阶段 5B-2 前端纯函数：自动候选槽位（#44）参数校验与汇总、求解设置装配、
 * 可行域（#45）三态中文与悬停格匹配、预算档位解析、Pareto（#46）坐标映射与格式化、
 * 备选走廊表单校验与 #46 同步 422 报错映射。
 *
 * 严格零前端估算：槽位、可行域、Pareto 指标、走廊校验结论全部来自后端回执；
 * 本文件只做「参数校验 / 枚举中文映射 / 坐标换算 / 文案格式化」，
 * 绝不在前端复算搬运距离、几何可行性或任何业务指标。
 */

import type {
  Anchors,
  CandidateCorridorInput,
  CandidateCorridorNode,
  CandidateSlot,
  ContractIssue,
  ExcludedReasonKey,
  ExcludedReasons,
  FeasibilityCell,
  FeasibilityStatus,
  GenerateSlotsRequest,
  IdentityRef,
  Layout2D,
  ParetoMetric,
  SlotStrategy,
  SolverOptView,
} from '../api/types';
import { fmt, fmtSignedPct } from './labels';

/* ===========================================================================
 * 一、自动候选槽位（#44）
 * ========================================================================= */

export const SLOT_STRATEGY_OPTIONS: ReadonlyArray<{
  value: SlotStrategy;
  label: string;
  hint: string;
}> = [
  { value: 'keep_current', label: '保留当前位置', hint: '每个可移动工位的当前坐标各生成 1 个原位槽位' },
  { value: 'aisle_adjacent', label: '走廊沿线', hint: '沿既有通道两侧按步长采样' },
  { value: 'grid', label: '正交网格', hint: '在厂房范围内按步长铺满正交网格' },
];

export const ROTATION_OPTIONS: readonly number[] = [0, 90, 180, 270];

/** 参数区间与缺省值：与 web/api/schemas.py::GenerateSlotsRequest 逐位一致 */
export const AUTO_SLOT_LIMITS = {
  stepM: { min: 0.5, max: 5.0, default: 2.0 },
  aisleClearanceM: { min: 0, max: 3.0, default: 0.2 },
  minSlotSpacingM: { min: 0.5, max: 10.0, default: 1.5 },
  maxSlots: { min: 1, max: 60, default: 24 },
} as const;

export interface AutoSlotParams {
  strategies: SlotStrategy[];
  stepM: number;
  aisleClearanceM: number;
  minSlotSpacingM: number;
  maxSlots: number;
  allowedRotationsDeg: number[];
  requireAisleAccess: boolean;
}

export function defaultAutoSlotParams(): AutoSlotParams {
  return {
    strategies: ['keep_current', 'aisle_adjacent'],
    stepM: AUTO_SLOT_LIMITS.stepM.default,
    aisleClearanceM: AUTO_SLOT_LIMITS.aisleClearanceM.default,
    minSlotSpacingM: AUTO_SLOT_LIMITS.minSlotSpacingM.default,
    maxSlots: AUTO_SLOT_LIMITS.maxSlots.default,
    allowedRotationsDeg: [0, 90],
    requireAisleAccess: true,
  };
}

function inRange(value: number, min: number, max: number): boolean {
  return Number.isFinite(value) && value >= min && value <= max;
}

/** 参数校验：返回首个中文错误；全部合法返回 null */
export function validateAutoSlotParams(params: AutoSlotParams): string | null {
  if (params.strategies.length === 0) return '请至少勾选 1 种采样策略';
  if (params.strategies.some((item) => !SLOT_STRATEGY_OPTIONS.some((option) => option.value === item))) {
    return '采样策略包含不支持的选项';
  }
  if (!inRange(params.stepM, AUTO_SLOT_LIMITS.stepM.min, AUTO_SLOT_LIMITS.stepM.max)) {
    return `采样步长须在 ${AUTO_SLOT_LIMITS.stepM.min}–${AUTO_SLOT_LIMITS.stepM.max} m 之间`;
  }
  if (!inRange(params.aisleClearanceM, AUTO_SLOT_LIMITS.aisleClearanceM.min, AUTO_SLOT_LIMITS.aisleClearanceM.max)) {
    return `通道安全包络须在 ${AUTO_SLOT_LIMITS.aisleClearanceM.min}–${AUTO_SLOT_LIMITS.aisleClearanceM.max} m 之间`;
  }
  if (!inRange(params.minSlotSpacingM, AUTO_SLOT_LIMITS.minSlotSpacingM.min, AUTO_SLOT_LIMITS.minSlotSpacingM.max)) {
    return `槽位最小间距须在 ${AUTO_SLOT_LIMITS.minSlotSpacingM.min}–${AUTO_SLOT_LIMITS.minSlotSpacingM.max} m 之间`;
  }
  if (
    !Number.isInteger(params.maxSlots) ||
    !inRange(params.maxSlots, AUTO_SLOT_LIMITS.maxSlots.min, AUTO_SLOT_LIMITS.maxSlots.max)
  ) {
    return `槽位上限须为 ${AUTO_SLOT_LIMITS.maxSlots.min}–${AUTO_SLOT_LIMITS.maxSlots.max} 的整数`;
  }
  if (params.allowedRotationsDeg.length === 0) return '请至少选择 1 个允许旋转角';
  if (params.allowedRotationsDeg.some((deg) => !ROTATION_OPTIONS.includes(deg))) {
    return '允许旋转角只能取 0 / 90 / 180 / 270';
  }
  return null;
}

/** 装配 #44 请求体：草稿态附带内存平面（零写盘），只读情景省略 */
export function buildGenerateSlotsRequest(
  params: AutoSlotParams,
  movableRoleIds: readonly string[],
  layout2dDraft?: Layout2D | null,
): GenerateSlotsRequest {
  const body: GenerateSlotsRequest = {
    movableRoleIds: [...movableRoleIds],
    strategies: [...params.strategies],
    stepM: params.stepM,
    aisleClearanceM: params.aisleClearanceM,
    minSlotSpacingM: params.minSlotSpacingM,
    maxSlots: params.maxSlots,
    allowedRotationsDeg: [...params.allowedRotationsDeg],
    requireAisleAccess: params.requireAisleAccess,
  };
  if (layout2dDraft) body.layout2dDraft = layout2dDraft;
  return body;
}

export const EXCLUDED_REASON_KEYS: readonly ExcludedReasonKey[] = [
  'outOfBounds',
  'obstacleCollision',
  'fixedStationOverlap',
  'aisleOverlap',
  'hardGateDistance',
  'noAisleAccess',
  'deduped',
];

/** 7 类排除原因中文映射（键与 engine/solvers/slot_generator.py::EXCLUDED_REASON_KEYS 一致） */
export const EXCLUDED_REASON_LABEL: Record<ExcludedReasonKey, string> = {
  outOfBounds: '超出厂房边界',
  obstacleCollision: '与墙体或障碍重叠',
  fixedStationOverlap: '与固定工位重叠',
  aisleOverlap: '占用通道安全包络',
  hardGateDistance: '违反硬约束净距',
  noAisleAccess: '端口无法接入走廊',
  deduped: '间距过近已去重',
};

export function excludedReasonLabel(key: string): string {
  return EXCLUDED_REASON_LABEL[key as ExcludedReasonKey] ?? '其他排除原因';
}

export interface ExcludedReasonRow {
  key: ExcludedReasonKey;
  label: string;
  count: number;
}

/** 固定 7 行（缺失键按 0），保证计数条顺序稳定、便于与设计文档逐条对照 */
export function excludedReasonRows(
  reasons: Partial<ExcludedReasons> | null | undefined,
): ExcludedReasonRow[] {
  return EXCLUDED_REASON_KEYS.map((key) => ({
    key,
    label: EXCLUDED_REASON_LABEL[key],
    count: Math.max(0, Math.trunc(Number(reasons?.[key] ?? 0) || 0)),
  }));
}

export function excludedReasonTotal(rows: readonly ExcludedReasonRow[]): number {
  return rows.reduce((sum, row) => sum + row.count, 0);
}

export interface SlotCountLike {
  keptSlotCount: number;
  originalSlotCount: number;
  autoSlotCount: number;
}

/** 纯中文槽位构成摘要：总槽位 = 原位 + 自动采样 */
export function slotCountText(counts: SlotCountLike): string {
  return `总槽位 ${counts.keptSlotCount} 个 = 原位 ${counts.originalSlotCount} 个 + 自动采样 ${counts.autoSlotCount} 个`;
}

/* ===========================================================================
 * 二、求解设置装配（把自动槽位写进 solver_opt 视图形状）
 * ========================================================================= */

/** 引擎 build_solver_opt 的缺省目标权重 */
export const DEFAULT_OBJECTIVE_WEIGHTS: Record<string, number> = {
  tvdActual: 1.0,
  handlingHours: 10.0,
  crossings: 2.0,
  relocationPenalty: 0.1,
};

export interface BuildSolverOptInput {
  candidateSlots: readonly CandidateSlot[];
  movableRoleIds: readonly string[];
  /** 主锚点（targetRef 的权威来源，与引擎 build_solver_opt 同源） */
  anchors?: Anchors | null;
  /** 当前内存平面（targetRef 次级来源） */
  layout?: Layout2D | null;
  /** 既有 solver_opt 视图（沿用 solverMethod / timeLimitSec / topN / 权重 / 搬迁惩罚） */
  template?: SolverOptView | null;
  allowedRotationsDeg?: readonly number[];
}

function resolveTargetRefs(input: BuildSolverOptInput): Map<string, IdentityRef> {
  const refs = new Map<string, IdentityRef>();
  for (const item of input.template?.movableRoles ?? []) {
    refs.set(item.targetRef.id, {
      kind: item.targetRef.kind,
      id: item.targetRef.id,
      revision: item.targetRef.revision,
    });
  }
  for (const placement of input.layout?.placements ?? []) {
    refs.set(placement.targetRef.id, { ...placement.targetRef });
  }
  for (const role of input.anchors?.manufacturingRoles ?? []) {
    if (role.kind && role.revision) {
      refs.set(role.id, { kind: role.kind, id: role.id, revision: role.revision });
    }
  }
  return refs;
}

/**
 * 无法解析主锚点引用的工位 id。
 * 调用方必须据此拒绝装配并给出中文提示——绝不伪造 kind / revision（否则后端契约校验会静默错配）。
 */
export function missingTargetRefIds(input: BuildSolverOptInput): string[] {
  const refs = resolveTargetRefs(input);
  return input.movableRoleIds.filter((id) => !refs.has(id));
}

/**
 * 装配标准 views/solver_opt 形状（零 Schema 变更）。
 * - targetRef 一律取自主锚点，relocationPenalty 沿用模板（缺省 0）；
 * - 槽位按后端生成器原样透传，缺省字段补空数组：引擎对 allowedCapabilities 按 falsy 处理，
 *   「省略该键」与「空数组」语义等价（不限制能力），且满足前端类型与 Schema。
 */
export function buildSolverOptWithSlots(input: BuildSolverOptInput): SolverOptView {
  const template = input.template ?? null;
  const refs = resolveTargetRefs(input);
  const penalties = new Map(
    (template?.movableRoles ?? []).map((item) => [item.targetRef.id, item.relocationPenalty]),
  );
  const movableRoles = input.movableRoleIds
    .filter((id) => refs.has(id))
    .map((id) => ({
      targetRef: refs.get(id) as IdentityRef,
      relocationPenalty: penalties.get(id) ?? 0,
    }));
  return {
    viewDomain: 'solver_opt',
    schemaVersion: template?.schemaVersion || '0.1.0',
    solverMethod: template?.solverMethod || 'qap_cp_sat',
    timeLimitSec: template?.timeLimitSec || 30,
    topN: template?.topN || 3,
    movableRoles,
    candidateSlots: input.candidateSlots.map((slot) => ({
      slotId: slot.slotId,
      x: slot.x,
      y: slot.y,
      maxWidthM: slot.maxWidthM,
      maxLengthM: slot.maxLengthM,
      allowedCapabilities: slot.allowedCapabilities ? [...slot.allowedCapabilities] : [],
    })),
    allowedRotationsDeg: [
      ...(input.allowedRotationsDeg ?? template?.allowedRotationsDeg ?? [0, 90]),
    ],
    objectiveWeights: { ...(template?.objectiveWeights ?? DEFAULT_OBJECTIVE_WEIGHTS) },
  };
}

/* ===========================================================================
 * 三、可行域（#45）
 * ========================================================================= */

export const FEASIBILITY_STATUS_LABEL: Record<FeasibilityStatus, string> = {
  feasible: '可放置',
  warning: '可放置（有预警）',
  infeasible: '不可放置',
};

export const FEASIBILITY_STATUS_TONE: Record<FeasibilityStatus, 'ok' | 'warn' | 'bad'> = {
  feasible: 'ok',
  warning: 'warn',
  infeasible: 'bad',
};

/** 工程码中文映射（仅工程视角展示 reasonCodes 时使用） */
export const FEASIBILITY_CODE_LABEL: Record<string, string> = {
  OUT_OF_BOUNDS: '超出厂房边界',
  OBSTACLE_OVERLAP: '与墙体或障碍重叠',
  STATION_OVERLAP: '与工位重叠',
  AISLE_OVERLAP: '占用通道安全包络',
  HARD_GATE_DISTANCE: '违反硬约束净距',
  WARNING_DISTANCE: '低于建议净距',
  NO_AISLE_ACCESS: '端口无法接入走廊',
};

export function feasibilityStatusLabel(status: FeasibilityStatus | string): string {
  return FEASIBILITY_STATUS_LABEL[status as FeasibilityStatus] ?? '状态未知';
}

export function feasibilityCodeLabel(code: string): string {
  return FEASIBILITY_CODE_LABEL[code] ?? '未知原因';
}

/** 中文原因串拼接（后端已给纯中文；空数组返回空串） */
export function feasibilityReasonText(reasons: readonly string[] | null | undefined): string {
  return (reasons ?? []).filter((item) => Boolean(item && item.trim())).join('；');
}

/** 悬停浮条文案：如「不可放置：与精密三坐标检验区净距 2.10 m，小于硬约束要求 4.00 m」 */
export function feasibilityTipText(cell: Pick<FeasibilityCell, 'status' | 'reasons'>): string {
  const label = feasibilityStatusLabel(cell.status);
  const reason = feasibilityReasonText(cell.reasons);
  return reason ? `${label}：${reason}` : label;
}

export interface FeasibilityCountsLike {
  feasible: number;
  warning: number;
  infeasible: number;
  total?: number;
}

export function feasibilityCountText(counts: FeasibilityCountsLike): string {
  return `可放置 ${counts.feasible} 格 · 有预警 ${counts.warning} 格 · 不可放置 ${counts.infeasible} 格`;
}

/** 步长下拉候选（m）：与 #45 gridStepM 区间 [0.5, 2.0] 一致 */
export const FEASIBILITY_GRID_STEPS: readonly number[] = [0.5, 1.0, 1.5, 2.0];

/**
 * 悬停格匹配：取距光标最近的栅格中心，命中阈值为 effectiveGridStepM * 0.6（含边界）。
 * 距离并列时取栅格数组中先出现者；纯几何比较，不做任何可行性推断。
 */
export function matchHoveredCell(
  cells: readonly FeasibilityCell[] | null | undefined,
  cursor: { x: number; y: number } | null | undefined,
  effectiveGridStepM: number,
): FeasibilityCell | null {
  if (!cells || cells.length === 0 || !cursor) return null;
  const threshold = effectiveGridStepM * 0.6;
  if (!Number.isFinite(threshold) || threshold <= 0) return null;
  let best: FeasibilityCell | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const cell of cells) {
    const distance = Math.hypot(cell.x - cursor.x, cell.y - cursor.y);
    if (distance > threshold) continue;
    if (distance < bestDistance) {
      best = cell;
      bestDistance = distance;
    }
  }
  return best;
}

/** 吸附成功 Toast 文案：已吸附至最近可行位（移动 X m）[，已旋转至 Y°] */
export function snapToastText(nearest: {
  distanceM: number;
  rotated: boolean;
  rotationDeg: number;
}): string {
  const base = `已吸附至最近可行位（移动 ${fmt(nearest.distanceM, 2)} m）`;
  return nearest.rotated ? `${base}，已旋转至 ${nearest.rotationDeg}°` : base;
}

/* ===========================================================================
 * 四、可选数值与预算档位（#18 / #46）
 * ========================================================================= */

export interface OptionalNumberResult {
  /** null = 留空（不传该字段） */
  value: number | null;
  error: string | null;
}

/** 可选金额（元）：留空 → null；须为 ≥ 0 的有限数值 */
export function parseOptionalAmount(
  text: string | null | undefined,
  label: string,
): OptionalNumberResult {
  const raw = (text ?? '').trim();
  if (!raw) return { value: null, error: null };
  const value = Number(raw);
  if (!Number.isFinite(value)) return { value: null, error: `${label}须为数值` };
  if (value < 0) return { value: null, error: `${label}不能为负数` };
  return { value, error: null };
}

/** 可选数量：留空 → null；须为 ≥ 0 的整数 */
export function parseOptionalCount(
  text: string | null | undefined,
  label: string,
): OptionalNumberResult {
  const raw = (text ?? '').trim();
  if (!raw) return { value: null, error: null };
  const value = Number(raw);
  if (!Number.isFinite(value)) return { value: null, error: `${label}须为数值` };
  if (!Number.isInteger(value)) return { value: null, error: `${label}须为整数` };
  if (value < 0) return { value: null, error: `${label}不能为负数` };
  return { value, error: null };
}

export const MAX_BUDGET_LEVELS = 8;

export interface BudgetLevelsResult {
  /** null = 留空（后端按 maxInvestment 自动 5 档 0%–100%） */
  values: number[] | null;
  error: string | null;
}

/**
 * 预算档位解析：空串 → 自动 5 档；支持中英文逗号 / 分号 / 空白分隔；
 * 每档须为 ≥ 0 的有限数值，原始档数最多 8（去重与升序由后端口径处理，前端不静默改写）。
 */
export function parseBudgetLevels(text: string | null | undefined): BudgetLevelsResult {
  const raw = (text ?? '').trim();
  if (!raw) return { values: null, error: null };
  const tokens = raw.split(/[,，;；\s]+/).filter((item) => item.length > 0);
  if (tokens.length === 0) return { values: null, error: null };
  if (tokens.length > MAX_BUDGET_LEVELS) {
    return { values: null, error: `预算档位最多 ${MAX_BUDGET_LEVELS} 档` };
  }
  const values: number[] = [];
  for (const token of tokens) {
    const value = Number(token);
    if (!Number.isFinite(value)) return { values: null, error: `「${token}」不是有效金额` };
    if (value < 0) return { values: null, error: '预算档位不能为负数' };
    values.push(value);
  }
  return { values, error: null };
}

/* ===========================================================================
 * 五、Pareto 坐标映射与格式化（#46 / #19）
 * ========================================================================= */

export const PARETO_METRIC_OPTIONS: ReadonlyArray<{
  value: ParetoMetric;
  label: string;
  axisLabel: string;
}> = [
  { value: 'tvdActualPr', label: '主力工艺实际总距', axisLabel: '主力工艺实际总距（m/日，越低越好）' },
  { value: 'objectiveScore', label: '综合加权目标', axisLabel: '综合加权目标（越低越好）' },
];

export function paretoMetricLabel(metric: ParetoMetric | string | null | undefined): string {
  return PARETO_METRIC_OPTIONS.find((item) => item.value === metric)?.label ?? '优化指标';
}

export function paretoAxisLabel(metric: ParetoMetric | string | null | undefined): string {
  return PARETO_METRIC_OPTIONS.find((item) => item.value === metric)?.axisLabel ?? '优化指标';
}

/** 前沿点结构（与 OptimizationCandidate 的 5B 可选字段结构兼容） */
export interface ParetoPointLike {
  rank?: number;
  frontierRank?: number | null;
  roleLabel?: string | null;
  roleLabelSecondary?: string | null;
  budgetLevel?: number;
  relocationInvestment?: number;
  corridorInvestment?: number;
  totalInvestment?: number;
  metricName?: string;
  metricValue?: number;
  relocatedRoleIds?: string[];
  openedCorridors?: Array<{ corridorId: string; label: string; constructionCost: number }>;
  annualOpexSaving?: number | null;
  paybackYears?: number | null;
  investmentIsUnapproved?: boolean;
  metrics?: { tvdActualPr?: number } | null;
  deltaVsBaseline?: { tvdActualPrPct?: number | null } | null;
}

export interface ParetoScale {
  xMin: number;
  xMax: number;
  yMin: number;
  yMax: number;
}

function finiteValues(values: ReadonlyArray<number | null | undefined>): number[] {
  return values.filter((item): item is number => typeof item === 'number' && Number.isFinite(item));
}

/** 坐标轴范围：空集回退 0–1；单点或全等值时两侧各扩 1，避免除零 */
export function buildParetoScale(points: readonly ParetoPointLike[]): ParetoScale {
  const xs = finiteValues(points.map((point) => point.totalInvestment ?? null));
  const ys = finiteValues(points.map((point) => point.metricValue ?? null));
  const span = (values: number[], fallback: number): { min: number; max: number } => {
    if (values.length === 0) return { min: 0, max: fallback };
    const min = Math.min(...values);
    const max = Math.max(...values);
    if (max - min < 1e-9) return { min: min - 1, max: max + 1 };
    return { min, max };
  };
  const x = span(xs, 1);
  const y = span(ys, 1);
  return { xMin: x.min, xMax: x.max, yMin: y.min, yMax: y.max };
}

export function paretoX(scale: ParetoScale, value: number, width: number, pad = 0): number {
  const range = scale.xMax - scale.xMin;
  const ratio = range > 0 ? (value - scale.xMin) / range : 0.5;
  return pad + ratio * (width - 2 * pad);
}

export function paretoY(scale: ParetoScale, value: number, height: number, pad = 0): number {
  const range = scale.yMax - scale.yMin;
  const ratio = range > 0 ? (value - scale.yMin) / range : 0.5;
  return height - pad - ratio * (height - 2 * pad);
}

export interface ParetoScreenPoint {
  point: ParetoPointLike;
  sx: number;
  sy: number;
}

/** 前沿点 → SVG 屏幕坐标（按总投入升序；投入相同按指标升序），供折线 / 阶梯与圆点共用 */
export function paretoScreenPoints(
  points: readonly ParetoPointLike[],
  scale: ParetoScale,
  width: number,
  height: number,
  pad = 0,
): ParetoScreenPoint[] {
  return [...points]
    .filter((point) => typeof point.totalInvestment === 'number' && typeof point.metricValue === 'number')
    .sort((a, b) => {
      const xDiff = (a.totalInvestment ?? 0) - (b.totalInvestment ?? 0);
      if (Math.abs(xDiff) > 1e-9) return xDiff;
      return (a.metricValue ?? 0) - (b.metricValue ?? 0);
    })
    .map((point) => ({
      point,
      sx: paretoX(scale, point.totalInvestment as number, width, pad),
      sy: paretoY(scale, point.metricValue as number, height, pad),
    }));
}

export function paretoLinePath(screen: readonly ParetoScreenPoint[]): string {
  return screen
    .map((item, index) => `${index === 0 ? 'M' : 'L'}${item.sx.toFixed(2)},${item.sy.toFixed(2)}`)
    .join(' ');
}

/** 阶梯线（先水平后垂直），与「预算档位离散」语义一致 */
export function paretoStepPath(screen: readonly ParetoScreenPoint[]): string {
  if (screen.length === 0) return '';
  const parts: string[] = [`M${screen[0].sx.toFixed(2)},${screen[0].sy.toFixed(2)}`];
  for (let index = 1; index < screen.length; index += 1) {
    const previous = screen[index - 1];
    const current = screen[index];
    parts.push(`L${current.sx.toFixed(2)},${previous.sy.toFixed(2)}`);
    parts.push(`L${current.sx.toFixed(2)},${current.sy.toFixed(2)}`);
  }
  return parts.join(' ');
}

/** 坐标轴刻度（等分，含两端） */
export function axisTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min || count < 1) return [min];
  const step = (max - min) / count;
  return Array.from({ length: count + 1 }, (_, index) => min + step * index);
}

export function investmentText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${fmt(value, 0)} 元`;
}

/** 静态回收期业务上下文：总投入与年化节约，用于区分 paybackYears 为 null 的真实业务原因 */
export interface PaybackContext {
  totalInvestment?: number | null;
  annualOpexSaving?: number | null;
}

/**
 * 静态回收期（统一业务口径，前沿对比表与卡片共用）：
 * - 有效正数 → 保留两位小数 `X.XX 年`；
 * - `paybackYears` 为 null / 非有限 / 非正时，按业务真实原因区分三态：
 *   1. 总投入 ≤ 0 → 「无需回本（零投入）」；
 *   2. 年节约为 null / undefined / 非有限 → 「不适用（成本口径不完整）」；
 *   3. 年节约 ≤ 0 → 「不回本（无正向节约）」；
 * - 兜底（投入 > 0 且节约 > 0 但回收期缺失或非正）→「—（不构成回本结论）」，绝不显示 0 或 ∞。
 */
export function paybackText(
  years: number | null | undefined,
  context?: PaybackContext,
): string {
  if (typeof years === 'number' && Number.isFinite(years) && years > 0) {
    return `${fmt(years, 2)} 年`;
  }
  const investment = context?.totalInvestment;
  const saving = context?.annualOpexSaving;
  if (typeof investment === 'number' && Number.isFinite(investment) && investment <= 0) {
    return '无需回本（零投入）';
  }
  if (saving === null || saving === undefined || !Number.isFinite(saving)) {
    return '不适用（成本口径不完整）';
  }
  if (saving <= 0) {
    return '不回本（无正向节约）';
  }
  return '—（不构成回本结论）';
}

/** 投入口径徽标：未批准估算必须显式标注 */
export function investmentBadgeText(isUnapproved: boolean | null | undefined): string {
  return isUnapproved ? '基于未批准估算' : '';
}

export function opexSavingText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '不适用 / 成本口径不完整';
  }
  return `${fmt(value, 0)} 元/年`;
}

export function metricValueText(
  metric: ParetoMetric | string | null | undefined,
  value: number | null | undefined,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return metric === 'objectiveScore' ? fmt(value, 2) : `${fmt(value, 1)} m/日`;
}

export function paretoRoleText(
  point: Pick<ParetoPointLike, 'roleLabel' | 'roleLabelSecondary'>,
): string {
  const primary = (point.roleLabel ?? '').trim() || '候选方案';
  const secondary = (point.roleLabelSecondary ?? '').trim();
  return secondary ? `${primary}（${secondary}）` : primary;
}

/** 排名：优先前沿排名，回退候选序号 */
export function paretoRankText(point: Pick<ParetoPointLike, 'frontierRank' | 'rank'>): string {
  if (typeof point.frontierRank === 'number' && Number.isFinite(point.frontierRank)) {
    return String(point.frontierRank);
  }
  if (typeof point.rank === 'number' && Number.isFinite(point.rank)) return String(point.rank);
  return '—';
}

export function roleDisplayName(anchors: Anchors | null | undefined, roleId: string): string {
  const role = anchors?.manufacturingRoles.find((item) => item.id === roleId);
  const name = (role?.displayName ?? '').trim();
  return name || '未命名工位';
}

/** 移动工位中文名列表（业务视角不直出 role-* 内部编号） */
export function relocatedRoleNames(
  point: Pick<ParetoPointLike, 'relocatedRoleIds'>,
  anchors: Anchors | null | undefined,
): string[] {
  return (point.relocatedRoleIds ?? []).map((id) => roleDisplayName(anchors, id));
}

export function openedCorridorNames(
  point: Pick<ParetoPointLike, 'openedCorridors'>,
): string[] {
  return (point.openedCorridors ?? []).map(
    (corridor) => (corridor.label ?? '').trim() || '未命名走廊',
  );
}

export function namesText(names: readonly string[], emptyText: string): string {
  return names.length > 0 ? names.join('、') : emptyText;
}

/** 预算滑块上限：前沿最大总投入（空集回退 1，避免滑块退化） */
export function budgetSliderMax(points: readonly ParetoPointLike[]): number {
  const values = finiteValues(points.map((point) => point.totalInvestment ?? null));
  if (values.length === 0) return 1;
  const max = Math.max(...values);
  return max > 0 ? max : 1;
}

/**
 * 当前预算内可承受的最佳前沿点：totalInvestment ≤ budget 且指标最小；
 * 指标并列时取投入更小者；无满足点返回 null（纯筛选，不做任何估算）。
 */
export function bestPointWithinBudget(
  points: readonly ParetoPointLike[],
  budget: number,
): ParetoPointLike | null {
  if (!Number.isFinite(budget)) return null;
  let best: ParetoPointLike | null = null;
  for (const point of points) {
    const investment = point.totalInvestment;
    const metric = point.metricValue;
    if (typeof investment !== 'number' || typeof metric !== 'number') continue;
    if (investment > budget + 1e-9) continue;
    if (!best) {
      best = point;
      continue;
    }
    const bestMetric = best.metricValue as number;
    const bestInvestment = best.totalInvestment as number;
    if (metric < bestMetric - 1e-9) {
      best = point;
    } else if (Math.abs(metric - bestMetric) <= 1e-9 && investment < bestInvestment) {
      best = point;
    }
  }
  return best;
}

/** 预算滑块摘要：投入 / 指标 / 较现状比例（后端 deltaVsBaseline）/ 开启走廊 */
export function budgetSummaryText(
  point: ParetoPointLike | null,
  metric: ParetoMetric | string | null | undefined,
): string {
  if (!point) return '当前预算内没有可承受的前沿方案';
  const parts = [
    `投入 ${investmentText(point.totalInvestment ?? null)}`,
    `${paretoMetricLabel(metric)} ${metricValueText(metric, point.metricValue ?? null)}`,
  ];
  const pct = point.deltaVsBaseline?.tvdActualPrPct ?? null;
  if (metric !== 'objectiveScore' && pct !== null && Number.isFinite(pct)) {
    parts.push(`较现状 ${fmtSignedPct(pct, 2)}`);
  }
  parts.push(`开启走廊：${namesText(openedCorridorNames(point), '未开启备选走廊')}`);
  return parts.join(' · ');
}

/* ===========================================================================
 * 六、备选走廊表单与 #46 同步 422 报错映射
 * ========================================================================= */

export const MAX_CANDIDATE_CORRIDORS = 5;

/** 通行方式中文标签（取值与后端 TRANSPORT_MODES 冻结枚举一致） */
export const TRANSPORT_MODE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'manual_cart', label: '手推车' },
  { value: 'pallet_jack', label: '手动液压车' },
  { value: 'forklift', label: '叉车' },
  { value: 'agv', label: 'AGV' },
  { value: 'conveyor', label: '输送线' },
  { value: 'crane', label: '行车' },
  { value: 'pedestrian', label: '人行' },
];

export function transportModeLabel(mode: string): string {
  return TRANSPORT_MODE_OPTIONS.find((item) => item.value === mode)?.label ?? '未知方式';
}

export type CorridorEndpointMode = 'node' | 'point';

export interface CorridorDraft {
  /** 内部标识（自动生成 corr-draft-NN，业务视角不直出） */
  corridorId: string;
  label: string;
  fromMode: CorridorEndpointMode;
  fromNodeId: string;
  fromX: string;
  fromY: string;
  fromLabel: string;
  toMode: CorridorEndpointMode;
  toNodeId: string;
  toX: string;
  toY: string;
  toLabel: string;
  widthM: string;
  heightLimitM: string;
  oneWay: boolean;
  allowedModes: string[];
  constructionCost: string;
}

export const CORRIDOR_ID_PREFIX = 'corr-draft-';

/** 自动生成走廊标识：corr-draft-01、corr-draft-02 …（业务视角不直出） */
export function nextCorridorId(existing: readonly string[]): string {
  let max = 0;
  for (const id of existing) {
    if (!id.startsWith(CORRIDOR_ID_PREFIX)) continue;
    const suffix = Number.parseInt(id.slice(CORRIDOR_ID_PREFIX.length), 10);
    if (Number.isFinite(suffix) && suffix > max) max = suffix;
  }
  return `${CORRIDOR_ID_PREFIX}${String(max + 1).padStart(2, '0')}`;
}

/** 新建走廊草稿缺省：3.0 m 宽 → 与画布 modesForWidth(≥2.5) 口径一致的四种通行方式 */
export function emptyCorridorDraft(existing: readonly string[]): CorridorDraft {
  return {
    corridorId: nextCorridorId(existing),
    label: '',
    fromMode: 'node',
    fromNodeId: '',
    fromX: '',
    fromY: '',
    fromLabel: '',
    toMode: 'node',
    toNodeId: '',
    toX: '',
    toY: '',
    toLabel: '',
    widthM: '3.0',
    heightLimitM: '',
    oneWay: false,
    allowedModes: ['forklift', 'agv', 'manual_cart', 'pedestrian'],
    constructionCost: '0',
  };
}

export function canAddCorridor(count: number): boolean {
  return count < MAX_CANDIDATE_CORRIDORS;
}

/** 纯 ASCII 标识（内部编号 / 英文枚举）不得作为业务名称——口径同 utils/labels.ts */
const ASCII_TOKEN_RE = /^[A-Za-z0-9][A-Za-z0-9_./-]*$/;

export interface CorridorNodeOption {
  nodeId: string;
  label: string;
}

/** 既有通道节点下拉项：优先中文 label，纯 ASCII 编号回退为「通道节点 N」 */
export function corridorNodeOptions(layout: Layout2D | null | undefined): CorridorNodeOption[] {
  return (layout?.aisleGraph.nodes ?? []).map((node, index) => {
    const raw = (node.label ?? '').trim();
    const label = raw && !ASCII_TOKEN_RE.test(raw) ? raw : `通道节点 ${index + 1}`;
    return { nodeId: node.nodeId, label };
  });
}

export interface CorridorDraftIssue {
  /** 字段键：label / from / to / widthM / heightLimitM / allowedModes / constructionCost */
  field: string;
  message: string;
}

function endpointIssues(
  mode: CorridorEndpointMode,
  nodeId: string,
  xText: string,
  yText: string,
  field: string,
  sideLabel: string,
): CorridorDraftIssue[] {
  if (mode === 'node') {
    return nodeId ? [] : [{ field, message: `请选择${sideLabel}的既有通道节点` }];
  }
  const x = Number(xText);
  const y = Number(yText);
  if (!xText.trim() || !yText.trim() || !Number.isFinite(x) || !Number.isFinite(y)) {
    return [{ field, message: `请填写${sideLabel}的 X / Y 坐标` }];
  }
  return [];
}

/** 表单前置校验（纯字段合法性；几何与契约校验一律交给 #46 后端同步 422） */
export function validateCorridorDraft(draft: CorridorDraft): CorridorDraftIssue[] {
  const issues: CorridorDraftIssue[] = [];
  const label = draft.label.trim();
  if (!label) issues.push({ field: 'label', message: '请填写走廊中文名称' });
  if (label.length > 120) issues.push({ field: 'label', message: '走廊名称不超过 120 字' });
  issues.push(
    ...endpointIssues(draft.fromMode, draft.fromNodeId, draft.fromX, draft.fromY, 'from', '起点'),
  );
  issues.push(...endpointIssues(draft.toMode, draft.toNodeId, draft.toX, draft.toY, 'to', '终点'));
  const width = Number(draft.widthM);
  if (!Number.isFinite(width) || width <= 0) {
    issues.push({ field: 'widthM', message: '走廊宽度须为大于 0 的数值' });
  }
  if (draft.heightLimitM.trim()) {
    const height = Number(draft.heightLimitM);
    if (!Number.isFinite(height) || height <= 0) {
      issues.push({ field: 'heightLimitM', message: '限高须为大于 0 的数值（留空表示不限高）' });
    }
  }
  if (draft.allowedModes.length === 0) {
    issues.push({ field: 'allowedModes', message: '请至少选择 1 种通行方式' });
  }
  if (draft.allowedModes.some((mode) => !TRANSPORT_MODE_OPTIONS.some((item) => item.value === mode))) {
    issues.push({ field: 'allowedModes', message: '通行方式包含不支持的选项' });
  }
  const cost = Number(draft.constructionCost);
  if (!Number.isFinite(cost) || cost < 0) {
    issues.push({ field: 'constructionCost', message: '建设费用须为不小于 0 的数值' });
  }
  return issues;
}

function endpointToInput(
  mode: CorridorEndpointMode,
  nodeId: string,
  xText: string,
  yText: string,
  labelText: string,
): CandidateCorridorNode {
  if (mode === 'node') return { nodeId };
  const node: CandidateCorridorNode = { x: Number(xText), y: Number(yText) };
  const label = labelText.trim();
  if (label) node.label = label;
  return node;
}

/** 草稿 → #46 candidateCorridors 元素（限高留空则不传该键） */
export function corridorDraftToInput(draft: CorridorDraft): CandidateCorridorInput {
  const input: CandidateCorridorInput = {
    corridorId: draft.corridorId,
    label: draft.label.trim(),
    fromNode: endpointToInput(
      draft.fromMode,
      draft.fromNodeId,
      draft.fromX,
      draft.fromY,
      draft.fromLabel,
    ),
    toNode: endpointToInput(draft.toMode, draft.toNodeId, draft.toX, draft.toY, draft.toLabel),
    widthM: Number(draft.widthM),
    allowedModes: [...draft.allowedModes],
    constructionCost: Number(draft.constructionCost),
    oneWay: draft.oneWay,
  };
  if (draft.heightLimitM.trim()) input.heightLimitM = Number(draft.heightLimitM);
  return input;
}

/** #46 走廊校验细分码 → 纯中文分类说明 */
export const CORRIDOR_ISSUE_CODE_LABEL: Record<string, string> = {
  TOO_MANY_CANDIDATE_CORRIDORS: '备选走廊超过 5 条上限',
  DUPLICATE_CORRIDOR_ID: '走廊标识与既有通道或其他备选走廊重名',
  DANGLING_NODE_REF: '端点引用了不存在的通道节点',
  CORRIDOR_OUT_OF_BOUNDS: '走廊未完全位于厂房边界内',
  CORRIDOR_BLOCKED_BY_OBSTACLE: '走廊穿越了阻断通行的墙体或障碍',
  CORRIDOR_ATTRIBUTE_INVALID: '走廊属性不合法',
};

export function corridorIssueCodeLabel(code: string): string {
  return CORRIDOR_ISSUE_CODE_LABEL[code] ?? '备选走廊校验未通过';
}

/** 从 issues[].path（candidateCorridors[corr-draft-01]）解析走廊标识，用于精确绑定回走廊行 */
export function corridorIdFromPath(path: string | null | undefined): string | null {
  const match = /candidateCorridors\[([^\]]+)\]/.exec(path ?? '');
  return match ? match[1] : null;
}

/**
 * 后端原文若含内部编号或英文枚举（≥3 个连续 ASCII 字母/下划线，如 obs-*、corr-draft-01、
 * nodeId、['manual_cart', ...]），业务视角只展示中文分类说明，不拼接原文。
 */
const INTERNAL_TEXT_RE = /[A-Za-z_]{3,}/;

export interface CorridorIssueView {
  corridorId: string | null;
  code: string;
  path: string;
  /** 业务视角：纯中文（分类说明 + 通过安全检查的后端中文细节） */
  businessText: string;
  /** 工程视角：原始 code / path / message */
  engineeringText: string;
}

export function mapCorridorIssues(
  issues: readonly ContractIssue[] | null | undefined,
): CorridorIssueView[] {
  return (issues ?? []).map((issue) => {
    const code = issue.code ?? '';
    const path = issue.path ?? '';
    const message = (issue.message ?? '').trim();
    const base = corridorIssueCodeLabel(code);
    const safeDetail = message && !INTERNAL_TEXT_RE.test(message) ? message : '';
    // 后端中文原文若已包含分类说明（如穿墙、越界），直接采用，避免「说明：说明：细节」重复
    const businessText = !safeDetail
      ? base
      : safeDetail.startsWith(base)
        ? safeDetail
        : `${base}：${safeDetail}`;
    return {
      corridorId: corridorIdFromPath(path),
      code,
      path,
      businessText,
      engineeringText: message ? `${code} · ${path} · ${message}` : `${code} · ${path}`,
    };
  });
}

/** 按走廊标识分组（corridorId 为 null 的全局问题单独成组） */
export function corridorIssuesById(
  views: readonly CorridorIssueView[],
): Map<string, CorridorIssueView[]> {
  const grouped = new Map<string, CorridorIssueView[]>();
  for (const view of views) {
    const key = view.corridorId ?? '';
    const bucket = grouped.get(key);
    if (bucket) bucket.push(view);
    else grouped.set(key, [view]);
  }
  return grouped;
}

/** 最多同时开启走廊数下拉（0 = 不开启备选走廊） */
export const MAX_OPEN_CORRIDORS_OPTIONS: readonly number[] = [0, 1, 2, 3, 4, 5];

export function maxOpenCorridorsText(count: number): string {
  return count === 0 ? '0 条（不开启备选走廊）' : `${count} 条`;
}
