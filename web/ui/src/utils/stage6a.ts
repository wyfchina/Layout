/**
 * 阶段 6A-2 前端纯函数：真实搬运双口径核算（#47）参数校验与汇总、
 * 计划实际偏差诊断（#48 / #49）分类与可信度文案、Simio 双向桥（#50 / #51）
 * 校验状态与拥堵校准前后对比、动态仿真绩效格式化、业务视角脱敏。
 *
 * 严格零前端估算：装载率放大、空车回程距离与工时、需求台数跳变、偏差分类、
 * 可信度占比、拥堵校准预览与动态仿真绩效全部读后端返回值；
 * 本文件只做「参数校验 / 枚举中文映射 / 文案格式化 / 业务视角脱敏」。
 */

import type {
  ActualCompareDistance,
  ActualDeviationRow,
  ActualTrustRow,
  Layout2D,
  RealisticLogisticsDelta,
  RealisticLogisticsRequest,
  SimioCongestionBrief,
  SimioDynamicMetrics,
  SimioIssue,
} from '../api/types';
import {
  businessWarningText,
  edgeDisplayName,
  fmt,
  type Tone,
  type WarningTextContext,
} from './labels';

/* ===========================================================================
 * 一、真实搬运双口径核算（#47）：参数区间、预设、表单校验与请求装配
 * ========================================================================= */

/** 参数区间与缺省值：与 engine/solvers/realistic_logistics.py 的校验口径逐位一致 */
export const REALISTIC_LIMITS = {
  /** 装载率 η ∈ (0, 1] */
  loadFactor: { min: 0, max: 1, exclusiveMin: true, default: 0.75 },
  /** 空车回程比例 γ ∈ [0, 1] */
  emptyReturnRatio: { min: 0, max: 1, default: 0.5 },
  /** 空驶速度折算系数 ∈ [0.5, 2.0] */
  emptySpeedMultiplier: { min: 0.5, max: 2.0, default: 1.0 },
} as const;

/** 装载率快捷预设（业务视角只给中文口径，不露参数名） */
export const LOAD_FACTOR_PRESETS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 1.0, label: '100% 满载基准' },
  { value: 0.75, label: '75% 常规装载' },
];

/** 空车回程比例快捷预设 */
export const EMPTY_RETURN_PRESETS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 0, label: '0%' },
  { value: 0.5, label: '50%' },
  { value: 1, label: '100%' },
];

/** 「基于假设推演」徽标文案（后端 assumptions.note 的业务短版） */
export const HYPOTHETICAL_BADGE_TEXT = '基于假设推演';

export interface RealisticParams {
  loadFactor: number;
  ceilTrips: boolean;
  applyLoadFactorToFromTo: boolean;
  emptyReturnRatio: number;
  emptySpeedMultiplier: number;
  /** 分设备装载率覆写（设备 ID → 数值；仅提交已填写的条目） */
  loadFactorByEquipment: Record<string, number>;
  /** 分设备空车回程比例覆写（设备 ID → 数值；仅提交已填写的条目） */
  emptyReturnRatioByEquipment: Record<string, number>;
}

export function defaultRealisticParams(): RealisticParams {
  return {
    loadFactor: REALISTIC_LIMITS.loadFactor.default,
    ceilTrips: true,
    applyLoadFactorToFromTo: false,
    emptyReturnRatio: REALISTIC_LIMITS.emptyReturnRatio.default,
    emptySpeedMultiplier: REALISTIC_LIMITS.emptySpeedMultiplier.default,
    loadFactorByEquipment: {},
    emptyReturnRatioByEquipment: {},
  };
}

interface RatioBounds {
  min: number;
  max: number;
  exclusiveMin?: boolean;
}

function inBounds(value: number, bounds: RatioBounds): boolean {
  if (!Number.isFinite(value)) return false;
  const lowerOk = bounds.exclusiveMin ? value > bounds.min : value >= bounds.min;
  return lowerOk && value <= bounds.max;
}

function boundsText(bounds: RatioBounds): string {
  const lower = bounds.exclusiveMin ? `大于 ${bounds.min}` : `不小于 ${bounds.min}`;
  return `${lower} 且不超过 ${bounds.max}`;
}

/**
 * 分设备覆写表单解析：空串视为「不覆写」直接跳过；
 * 非数值或越界返回首个中文错误（业务视角只给设备中文名，不露内部编号）。
 */
export function parseRatioOverrides(
  draft: Record<string, string> | null | undefined,
  label: string,
  bounds: RatioBounds,
  equipmentNameById?: Record<string, string> | null,
): { values: Record<string, number>; error: string | null } {
  const values: Record<string, number> = {};
  for (const [equipmentId, raw] of Object.entries(draft ?? {})) {
    const text = (raw ?? '').trim();
    if (!text) continue;
    const name = equipmentNameById?.[equipmentId] || '某设备';
    const parsed = Number(text);
    if (!Number.isFinite(parsed)) {
      return { values: {}, error: `设备「${name}」的${label}不是数字` };
    }
    if (!inBounds(parsed, bounds)) {
      return { values: {}, error: `设备「${name}」的${label}须${boundsText(bounds)}` };
    }
    values[equipmentId] = parsed;
  }
  return { values, error: null };
}

/** 参数校验：返回首个中文错误；全部合法返回 null */
export function validateRealisticParams(
  params: RealisticParams,
  equipmentNameById?: Record<string, string> | null,
): string | null {
  if (!inBounds(params.loadFactor, REALISTIC_LIMITS.loadFactor)) {
    return `装载率须${boundsText(REALISTIC_LIMITS.loadFactor)}（100% 为满载基准）`;
  }
  if (!inBounds(params.emptyReturnRatio, REALISTIC_LIMITS.emptyReturnRatio)) {
    return `空车回程比例须${boundsText(REALISTIC_LIMITS.emptyReturnRatio)}`;
  }
  if (!inBounds(params.emptySpeedMultiplier, REALISTIC_LIMITS.emptySpeedMultiplier)) {
    return `空驶速度倍率须${boundsText(REALISTIC_LIMITS.emptySpeedMultiplier)}`;
  }
  for (const [equipmentId, value] of Object.entries(params.loadFactorByEquipment)) {
    const name = equipmentNameById?.[equipmentId] || '某设备';
    if (!inBounds(value, REALISTIC_LIMITS.loadFactor)) {
      return `设备「${name}」的装载率须${boundsText(REALISTIC_LIMITS.loadFactor)}`;
    }
  }
  for (const [equipmentId, value] of Object.entries(params.emptyReturnRatioByEquipment)) {
    const name = equipmentNameById?.[equipmentId] || '某设备';
    if (!inBounds(value, REALISTIC_LIMITS.emptyReturnRatio)) {
      return `设备「${name}」的空车回程比例须${boundsText(REALISTIC_LIMITS.emptyReturnRatio)}`;
    }
  }
  return null;
}

/** 装配 #47 请求体：分设备覆写为空时不下发字段（后端 extra="forbid"，未知字段会 422） */
export function buildRealisticRequest(params: RealisticParams): RealisticLogisticsRequest {
  const body: RealisticLogisticsRequest = {
    loadFactor: params.loadFactor,
    ceilTrips: params.ceilTrips,
    applyLoadFactorToFromTo: params.applyLoadFactorToFromTo,
    emptyReturnRatio: params.emptyReturnRatio,
    emptySpeedMultiplier: params.emptySpeedMultiplier,
  };
  if (Object.keys(params.loadFactorByEquipment).length > 0) {
    body.loadFactorByEquipment = { ...params.loadFactorByEquipment };
  }
  if (Object.keys(params.emptyReturnRatioByEquipment).length > 0) {
    body.emptyReturnRatioByEquipment = { ...params.emptyReturnRatioByEquipment };
  }
  return body;
}

/* ------------------------------ 双口径汇总文案 ------------------------------ */

/** 成本不可比文案（存在不可达路线时 annualOpexDelta 为 null） */
export const OPEX_NOT_COMPARABLE_TEXT = '不构成完整成本对比（存在不可达路线）';

/** 成本是否可比：不可比时返回中文提示，可比时返回 null */
export function opexComparableText(
  delta: Pick<RealisticLogisticsDelta, 'opexComparable'> | null | undefined,
): string | null {
  if (!delta || delta.opexComparable) return null;
  return OPEX_NOT_COMPARABLE_TEXT;
}

/** 年化成本增量文案：不可比时只给提示，不给数字 */
export function annualOpexDeltaText(
  delta: Pick<RealisticLogisticsDelta, 'opexComparable' | 'annualOpexDelta'> | null | undefined,
): string {
  if (!delta || !delta.opexComparable || delta.annualOpexDelta === null) {
    return OPEX_NOT_COMPARABLE_TEXT;
  }
  const sign = delta.annualOpexDelta > 0 ? '+' : '';
  return `${sign}${fmt(delta.annualOpexDelta, 0)} 元/年`;
}

/** 需求台数跳变文案（> 0 需高亮） */
export function fleetDeltaText(delta: number | null | undefined): string {
  if (delta === null || delta === undefined || Number.isNaN(delta)) return '—';
  if (delta === 0) return '±0 台';
  return `${delta > 0 ? '+' : ''}${fmt(delta, 0)} 台`;
}

/** 需求台数跳变语义色调：增加为预警、减少为正向、持平为中性 */
export function fleetDeltaTone(delta: number | null | undefined): Tone {
  if (delta === null || delta === undefined || Number.isNaN(delta) || delta === 0) return 'muted';
  return delta > 0 ? 'warn' : 'ok';
}

/** 装载率 / 空车回程比例 → 百分比文案 */
export function ratioText(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value * 100, digits)}%`;
}

/** 距离文案 */
export function distanceText(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, digits)} m`;
}

/** 工时文案 */
export function hoursText(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, digits)} 小时`;
}

/** 车次文案 */
export function tripsText(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, digits)} 车次`;
}

/** 年化成本文案 */
export function opexText(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, 0)} 元/年`;
}

/* ===========================================================================
 * 二、计划实际偏差诊断（#48 / #49）：文件校验、阈值、偏差分类与可信度
 * ========================================================================= */

/** 实际搬运台账上传限制：与 engine/parsers/actual_logistics.py 逐位一致 */
export const ACTUAL_FILE_LIMITS = {
  maxBytes: 5 * 1024 * 1024,
  extensions: ['.xlsx', '.csv', '.json'],
} as const;

/** 偏差阈值允许区间（百分比）：与 DEVIATION_THRESHOLD_RANGE 逐位一致 */
export const DEVIATION_THRESHOLD_LIMITS = { min: 1, max: 200, default: 25 } as const;

/** 表单文件最小结构（浏览器 File 与单测桩对象通用） */
export interface FileLike {
  name: string;
  size: number;
}

function extensionOf(filename: string): string {
  const index = filename.lastIndexOf('.');
  return index >= 0 ? filename.slice(index).toLowerCase() : '';
}

/** 实际搬运台账文件校验：返回首个中文错误，合法返回 null */
export function validateActualFile(file: FileLike | null | undefined): string | null {
  if (!file) return '请先选择实际搬运台账文件';
  const ext = extensionOf(file.name);
  if (!(ACTUAL_FILE_LIMITS.extensions as readonly string[]).includes(ext)) {
    return `仅支持 ${ACTUAL_FILE_LIMITS.extensions.join(' / ')} 格式的台账文件`;
  }
  if (file.size > ACTUAL_FILE_LIMITS.maxBytes) {
    return '台账文件超过 5 MB 上限，请精简后重试';
  }
  return null;
}

/** Simio 回传文件校验：仅接受 .json，且不超过 5 MB */
export function validateSimioFile(file: FileLike | null | undefined): string | null {
  if (!file) return '请先选择 Simio 回传结果文件';
  if (extensionOf(file.name) !== '.json') {
    return 'Simio 回传结果必须是 .json 数据包';
  }
  if (file.size > ACTUAL_FILE_LIMITS.maxBytes) {
    return '回传文件超过 5 MB 上限，请精简后重试';
  }
  return null;
}

/** 偏差阈值输入解析：空串回退缺省值；越界 / 非数字返回中文错误 */
export function parseDeviationThreshold(text: string | null | undefined): {
  value: number | null;
  error: string | null;
} {
  const raw = (text ?? '').trim();
  if (!raw) return { value: DEVIATION_THRESHOLD_LIMITS.default, error: null };
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return { value: null, error: '偏差阈值必须是数字' };
  if (parsed < DEVIATION_THRESHOLD_LIMITS.min || parsed > DEVIATION_THRESHOLD_LIMITS.max) {
    return {
      value: null,
      error: `偏差阈值须在 ${DEVIATION_THRESHOLD_LIMITS.min}%–${DEVIATION_THRESHOLD_LIMITS.max}% 之间`,
    };
  }
  return { value: parsed, error: null };
}

/** 偏差分类工程码 → 中文标签（与 DEVIATION_LABELS 逐位一致） */
export const DEVIATION_CATEGORY_LABEL: Record<string, string> = {
  UNPLANNED_ROUTE: '计划外路线',
  SURGE_OVER_PLAN: '超计划搬运',
  UNDER_PLAN: '低于计划',
  MATCHED: '基本一致',
};

/** 疑似返工 / 逆流标签（计划外路线且反向存在计划车次） */
export const REWORK_LABEL = '疑似返工/逆流';

/** 偏差分类中文标签：疑似返工优先；未登记分类一律给中文兜底，业务视角不露英文枚举 */
export function deviationCategoryLabel(
  row: Pick<ActualDeviationRow, 'category' | 'categoryLabel' | 'isSuspectedRework'>,
): string {
  if (row.isSuspectedRework) return REWORK_LABEL;
  return DEVIATION_CATEGORY_LABEL[row.category] || row.categoryLabel || '未登记分类';
}

/** 偏差分类语义色调：计划外路线 / 疑似返工为阻断级，超计划与低于计划为预警，一致为正向 */
export function deviationTone(
  row: Pick<ActualDeviationRow, 'category' | 'isSuspectedRework'>,
): Tone {
  if (row.isSuspectedRework) return 'bad';
  switch (row.category) {
    case 'UNPLANNED_ROUTE':
      return 'bad';
    case 'SURGE_OVER_PLAN':
    case 'UNDER_PLAN':
      return 'warn';
    case 'MATCHED':
      return 'ok';
    default:
      return 'muted';
  }
}

/** 偏差表筛选口径 */
export type DeviationFilter = 'all' | 'abnormal' | 'rework';

/** 偏差筛选：仅看异常 = 非「基本一致」；疑似返工 = isSuspectedRework */
export function filterDeviations(
  rows: readonly ActualDeviationRow[] | null | undefined,
  filter: DeviationFilter,
): ActualDeviationRow[] {
  const all = rows ?? [];
  if (filter === 'abnormal') return all.filter((row) => row.category !== 'MATCHED');
  if (filter === 'rework') return all.filter((row) => row.isSuspectedRework);
  return [...all];
}

/** 数据来源可信度 5 级（由高到低），与 SOURCE_LEVELS 逐位一致 */
export const TRUST_LEVEL_ORDER: readonly string[] = [
  'wms_task',
  'rtls_track',
  'mes_completion',
  'field_survey',
  'manual_estimate',
];

export const TRUST_LEVEL_LABEL: Record<string, string> = {
  wms_task: '实际业务记录',
  rtls_track: '实际观测',
  mes_completion: '生产推算',
  field_survey: '现场调查',
  manual_estimate: '待确认估算',
};

/** 可信度中文标签：优先用后端 label，未登记级别给中文兜底 */
export function trustLevelLabel(row: Pick<ActualTrustRow, 'level' | 'label'>): string {
  return TRUST_LEVEL_LABEL[row.level] || row.label || '未登记来源';
}

/** 可信度语义色调：实际记录 / 观测为正向，推算 / 调查为预警，待确认估算为风险 */
export function trustTone(level: string | null | undefined): Tone {
  switch (level) {
    case 'wms_task':
    case 'rtls_track':
      return 'ok';
    case 'mes_completion':
    case 'field_survey':
      return 'warn';
    case 'manual_estimate':
      return 'bad';
    default:
      return 'muted';
  }
}

/** 可信度占比文案 */
export function trustShareText(row: Pick<ActualTrustRow, 'tripSharePct'>): string {
  return pctText(row.tripSharePct, 1);
}

/** 可信度车次文案 */
export function trustTripsText(row: Pick<ActualTrustRow, 'tripTotal'>): string {
  return tripsText(row.tripTotal, 1);
}

/* ===========================================================================
 * 二之二、距离双口径（阶段 5A–6A 审计 P1-01）
 * ========================================================================= */

/** 部分抽样台账徽标文案 */
export const PARTIAL_SAMPLE_BADGE_TEXT = '部分抽样台账';

/** 全计划口径摘要卡标题 */
export const FULL_PLAN_DISTANCE_LABEL = '全计划 / 实际总搬运距离';

/** 同范围口径摘要卡标题 */
export const COVERED_DISTANCE_LABEL = '已覆盖路线同范围对比';

/** 距离双口径视图：全计划口径与已覆盖同范围口径并排呈现所需字段 */
export interface DistanceDualView {
  /** 全计划客观总距（m） */
  fullPlannedM: number;
  /** 实际总距（m） */
  actualM: number;
  /** 全量距离偏差（%） */
  fullDeltaPct: number;
  /** 已覆盖同范围计划总距（m）；后端未提供时为 null */
  coveredPlannedM: number | null;
  /** 同范围距离偏差（%）；后端未提供时为 null */
  coveredDeltaPct: number | null;
  /** 计划路线覆盖率（%）；后端未提供时为 null */
  routeCoveragePct: number | null;
  /** 计划车次覆盖率（%）；后端未提供时为 null */
  tripsCoveragePct: number | null;
  /** 是否部分抽样（覆盖率 < 100%） */
  isPartialSample: boolean;
}

function finiteOrNull(value: number | null | undefined): number | null {
  if (value === null || value === undefined || Number.isNaN(value)) return null;
  return value;
}

/**
 * 距离双口径视图：兼容键缺失时回退到新字段，新字段缺失时回退到兼容键，
 * 绝不把抽样计划距离当作全厂总计划距离展示。
 */
export function distanceDualView(
  distance: Partial<ActualCompareDistance> | null | undefined,
): DistanceDualView | null {
  if (!distance) return null;
  const fullPlannedM =
    finiteOrNull(distance.fullPlannedTotalDistanceM) ?? finiteOrNull(distance.plannedTotalDistanceM);
  const actualM = finiteOrNull(distance.actualTotalDistanceM);
  if (fullPlannedM === null || actualM === null) return null;
  const fullDeltaPct =
    finiteOrNull(distance.fullDistanceDeltaPct) ?? finiteOrNull(distance.distanceDeltaPct) ?? 0;
  return {
    fullPlannedM,
    actualM,
    fullDeltaPct,
    coveredPlannedM: finiteOrNull(distance.coveredPlannedTotalDistanceM),
    coveredDeltaPct: finiteOrNull(distance.coveredDistanceDeltaPct),
    routeCoveragePct: finiteOrNull(distance.plannedRouteCoveragePct),
    tripsCoveragePct: finiteOrNull(distance.plannedTripsCoveragePct),
    isPartialSample: distance.isPartialSample === true,
  };
}

/** 全计划口径文案：「全计划 X m vs 实际 Y m」 */
export function fullPlanDistanceText(view: DistanceDualView): string {
  return `全计划 ${fmt(view.fullPlannedM, 1)} m vs 实际 ${fmt(view.actualM, 1)} m`;
}

/**
 * 同范围口径文案：「已覆盖路线同范围对比（计划 X m vs 实际 Y m，覆盖率 Z%）」；
 * 同范围数据缺失或非部分抽样时返回 null（不渲染该卡片）。
 */
export function coveredCompareText(view: DistanceDualView): string | null {
  if (!view.isPartialSample) return null;
  if (view.coveredPlannedM === null || view.routeCoveragePct === null) return null;
  return `${COVERED_DISTANCE_LABEL}（计划 ${fmt(view.coveredPlannedM, 1)} m vs 实际 ${fmt(
    view.actualM,
    1,
  )} m，覆盖率 ${fmt(view.routeCoveragePct, 2)}%）`;
}

/* ===========================================================================
 * 三、Simio 双向桥（#50 / #51）：校验状态、拥堵校准对比、动态绩效与写回门禁
 * ========================================================================= */

/** 仿真绩效状态文案：布局已变更需重跑 / 与当前布局一致 */
export const SIMIO_STALE_TEXT = '基于旧版布局（待重跑仿真）';
export const SIMIO_FRESH_TEXT = '与当前布局一致';

export function simioStatusText(isStale: boolean): string {
  return isStale ? SIMIO_STALE_TEXT : SIMIO_FRESH_TEXT;
}

/** 校准状态徽标色调：一致为绿色（ok），待重跑为黄色（warn） */
export function simioStatusTone(isStale: boolean): Tone {
  return isStale ? 'warn' : 'ok';
}

/** 只读基准禁止写回提示（与「一键克隆」按钮配套） */
export const READONLY_COMMIT_HINT = '只读基准禁止写入仿真校准，请先克隆为草稿';

/** 写回门禁：仅校验通过且当前情景可写草稿时可确认写回 */
export function canCommitSimio(options: {
  valid: boolean;
  isReadOnly: boolean;
  busy?: boolean;
}): boolean {
  if (options.busy) return false;
  return options.valid && !options.isReadOnly;
}

/** 校验状态文案 */
export function simioValidationState(
  valid: boolean,
  issueCount: number,
): { tone: Tone; title: string; detail: string } {
  if (valid) {
    return {
      tone: 'ok',
      title: '校验通过',
      detail: '回传内容符合当前情景的通道与设备口径，可写回草稿。',
    };
  }
  return {
    tone: 'bad',
    title: `校验未通过（${issueCount} 项）`,
    detail: '已阻断写回；请按问题清单修正后重新回传，当前情景与仿真台账均未改动。',
  };
}

/** 校验问题码 → 中文问题类型（业务视角不露英文码） */
export const SIMIO_ISSUE_LABEL: Record<string, string> = {
  DES_SIM_MISSING: '缺少仿真参数',
  SCHEMA_VALIDATION: '结构校验未通过',
  EDGE_NOT_FOUND: '通道段未登记',
  EQUIPMENT_NOT_FOUND: '搬运设备未登记',
  DYNAMIC_METRIC_INVALID: '动态指标不合法',
};

export function simioIssueLabel(code: string | null | undefined): string {
  if (!code) return '校验问题';
  return SIMIO_ISSUE_LABEL[code] ?? '校验问题';
}

/** 工程视角问题原文：`code · path · message` */
export function simioIssueTechText(issue: SimioIssue): string {
  return `${issue.code} · ${issue.path} · ${issue.message}`;
}

/** 拥堵校准来源文案：未批准假设 / 已由仿真校准 */
export function calibrationSourceText(brief: SimioCongestionBrief | null | undefined): string {
  if (!brief) return '—';
  if (!brief.hasDesSim) return '基于未批准假设';
  return brief.isUnapprovedAssumption ? '基于未批准假设' : '已由仿真校准';
}

/* ---------------- 拥堵页仿真校准徽标（阶段 5A–6A 审计 P1-02） ---------------- */

/** 绿色徽标：仅当 hasDesSim && !isUnapprovedAssumption && !simioStale 时出现 */
export const CONGESTION_CALIBRATED_TEXT = '已由仿真参数校准';
/** 黄色徽标：仿真参数绑定指纹与当前布局不符（与对比页 #10 完全同源） */
export const CONGESTION_STALE_TEXT = '仿真参数基于旧版布局（待重跑仿真）';
/** 无仿真参数或仍为未批准假设 */
export const CONGESTION_UNAPPROVED_TEXT = '基于未批准假设';
/** 过期提示条文案 */
export const CONGESTION_STALE_HINT =
  '当前拥堵参数来自旧版布局的仿真结果；布局已变更，请重新回传仿真数据包后再使用本页结论。';

export interface CongestionSimioBadge {
  tone: Tone;
  text: string;
  /** 过期时附提示条文案；否则为 null */
  hint: string | null;
}

/**
 * 拥堵页顶部徽标：与对比页 #10 的 isStale 完全同源。
 * 仿真参数基于旧版布局时一律黄色「待重跑」，绝不洗白为「已校准」。
 */
export function congestionSimioBadge(payload: {
  hasDesSim: boolean;
  isUnapprovedAssumption: boolean;
  simioStale?: boolean | null;
  simioCalibrationStatus?: string | null;
}): CongestionSimioBadge {
  const stale = payload.simioStale === true || payload.simioCalibrationStatus === 'stale';
  if (stale) {
    return { tone: 'warn', text: CONGESTION_STALE_TEXT, hint: CONGESTION_STALE_HINT };
  }
  if (!payload.hasDesSim || payload.isUnapprovedAssumption) {
    return { tone: 'warn', text: CONGESTION_UNAPPROVED_TEXT, hint: null };
  }
  return { tone: 'ok', text: CONGESTION_CALIBRATED_TEXT, hint: null };
}

export interface CongestionCompareRow {
  key: string;
  label: string;
  before: string;
  after: string;
}

function rhoText(brief: SimioCongestionBrief | null | undefined): string {
  if (!brief) return '—';
  return pctText(brief.maxRhoPeak * 100, 1);
}

function countText(brief: SimioCongestionBrief | null | undefined, key: 'redCount' | 'amberCount' | 'greenCount'): string {
  if (!brief) return '—';
  return `${fmt(brief[key], 0)} 段`;
}

/** 拥堵校准前后对比行（最大高峰饱和度 / 红黄绿通道数 / 校准来源） */
export function congestionCompareRows(
  before: SimioCongestionBrief | null | undefined,
  after: SimioCongestionBrief | null | undefined,
): CongestionCompareRow[] {
  return [
    {
      key: 'source',
      label: '参数口径',
      before: calibrationSourceText(before),
      after: calibrationSourceText(after),
    },
    { key: 'rho', label: '最大高峰饱和度', before: rhoText(before), after: rhoText(after) },
    { key: 'red', label: '瓶颈通道段', before: countText(before, 'redCount'), after: countText(after, 'redCount') },
    { key: 'amber', label: '逼近上限通道段', before: countText(before, 'amberCount'), after: countText(after, 'amberCount') },
    { key: 'green', label: '余量充足通道段', before: countText(before, 'greenCount'), after: countText(after, 'greenCount') },
  ];
}

/** 百分比文案（缺失值显示破折号） */
export function pctText(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, digits)}%`;
}

/** 吞吐量文案（日吞吐量；单位由列头给出，不在前端臆造量纲） */
export function throughputText(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return fmt(value, 1);
}

/** 平均在制品文案 */
export function wipText(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return fmt(value, 1);
}

/** 平均交付周期文案 */
export function leadTimeText(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${fmt(value, 2)} 小时`;
}

function maxOfMap(map: Record<string, number> | null | undefined): number | null {
  const values = Object.values(map ?? {}).filter((item) => Number.isFinite(item));
  if (values.length === 0) return null;
  return Math.max(...values);
}

/** 车辆最高等待占比（跨设备取最大值；无数据返回 null） */
export function maxVehicleWaitPct(metrics: SimioDynamicMetrics | null | undefined): number | null {
  return maxOfMap(metrics?.vehicleWaitPctByEquipment);
}

/** 通道最大平均排队长度（跨通道段取最大值；无数据返回 null） */
export function maxQueueLength(metrics: SimioDynamicMetrics | null | undefined): number | null {
  return maxOfMap(metrics?.avgQueueLengthByEdge);
}

/* ===========================================================================
 * 四、业务视角脱敏（默认视角零内部编号 / 英文枚举泄漏）
 * ========================================================================= */

/** 阶段 6A-2 业务视角必须清零的技术标识（验收扫描口径） */
export const STAGE6A_TECH_TOKENS: readonly string[] = [
  'role-',
  'edge-',
  'e-',
  'eqp-',
  'flow-',
  'UNPLANNED_ROUTE',
  'SURGE_OVER_PLAN',
  'UNDER_PLAN',
  'MATCHED',
  'SOURCE_HASH_MISMATCH',
  'EDGE_NOT_FOUND',
  'EQUIPMENT_NOT_FOUND',
  'views/des_sim.json',
  'isStale',
  'simio-',
];

export interface Stage6aMaskContext extends WarningTextContext {
  /** 当前情景平面：通道段编号 → 中文走廊名 */
  layout?: Layout2D | null;
}

/** 英文枚举 / 错误码 → 中文（先于编号映射执行，避免与内部编号交叉） */
const STAGE6A_ENUM_REPLACEMENTS: ReadonlyArray<[RegExp, string]> = [
  [/UNPLANNED_ROUTE/g, '计划外路线'],
  [/SURGE_OVER_PLAN/g, '超计划搬运'],
  [/UNDER_PLAN/g, '低于计划'],
  [/MATCHED/g, '基本一致'],
  [/SOURCE_HASH_MISMATCH/g, '来源指纹不一致'],
  [/EDGE_NOT_FOUND/g, '通道段未登记'],
  [/EQUIPMENT_NOT_FOUND/g, '搬运设备未登记'],
  [/DES_SIM_MISSING/g, '缺少仿真参数'],
  [/SCHEMA_VALIDATION/g, '结构校验未通过'],
  [/DYNAMIC_METRIC_INVALID/g, '动态指标不合法'],
  [/SIMIO_VALIDATION_FAILED/g, '仿真回传校验未通过'],
  [/INVALID_SIMIO_PAYLOAD/g, '回传文件格式不合法'],
  [/FORBIDDEN_READONLY_BENCHMARK/g, '只读基准禁止写入'],
  [/FILE_TOO_LARGE/g, '文件超过大小上限'],
  [/UNSUPPORTED_EXTENSION/g, '文件格式不支持'],
  [/INVALID_ACTUAL_FILE/g, '台账文件不合法'],
  [/INVALID_PARAMETER/g, '参数不合法'],
  [/CONTRACT_VIOLATION/g, '契约校验未通过'],
  [/NO_AISLE_ACCESS/g, '缺少走廊接入'],
  [/BLOCKED_BY_OBSTACLE/g, '接入段被障碍阻断'],
  [/WIDTH_OR_HEIGHT_EXCEEDED/g, '走廊净宽或限高不足'],
  [/ONE_WAY_DEADLOCK/g, '单行道死锁'],
  [/MODE_FORBIDDEN/g, '走廊禁止该方式通行'],
  [/UNREACHABLE/g, '路径不可达'],
  [/isStale/g, '布局是否已变更'],
];

/** Simio 回传字段名 → 中文（业务视角不露英文字段名） */
const STAGE6A_FIELD_REPLACEMENTS: ReadonlyArray<[RegExp, string]> = [
  [/views\/des_sim\.json/g, '高峰仿真视图'],
  [/des_sim\.json/g, '高峰仿真视图'],
  [/dynamicMetrics/g, '动态仿真绩效'],
  [/avgQueueLengthByEdge/g, '通道排队长度'],
  [/vehicleWaitPctByEquipment/g, '设备等待占比'],
  [/dailyThroughput/g, '日吞吐量'],
  [/avgLeadTimeHr/g, '平均交付周期'],
  [/avgWip/g, '平均在制品'],
  [/aisleCapacities/g, '通道通行能力'],
  [/equipmentReliability/g, '设备可靠性'],
  [/replicationCount/g, '重复次数'],
  [/schemaVersion/g, '结构版本'],
  [/viewDomain/g, '视图范围'],
  [/capacityTripsPerHr/g, '每小时通行能力'],
  [/equipmentId/g, '搬运设备编号'],
  [/edgeId/g, '通道段编号'],
  [/peakFactor/g, '尖峰系数'],
  [/shiftCalendar/g, '班次日历'],
  [/desSim/g, '仿真参数'],
  [/sourceRunId/g, '来源运行编号'],
  [/modelVersion/g, '模型版本'],
  [/sourceTimestamp/g, '来源时间戳'],
  [/boundHashes/g, '绑定指纹'],
  [/inputHashes/g, '输入指纹'],
  [/anchorSha256/g, '主锚点指纹'],
  [/layout2dViewSha256/g, '平面布局指纹'],
  [/runId/g, '运行编号'],
  [/dryRun/g, '预检模式'],
  [/targetRef/g, '目标引用'],
  [/mtbfSec/g, '平均无故障时间'],
  [/mttrSec/g, '平均修复时间'],
];

/** 仿真运行编号（simio-YYYYMMDD-<digest>） */
const SIMIO_RUN_ID_RE = /simio-[A-Za-z0-9_-]+/g;
/** 通道段编号（e-*），前一个字符不得是标识符字符，避免误伤其他标识 */
const EDGE_ID_RE = /(?<![A-Za-z0-9_-])e-[A-Za-z0-9_-]+/g;
/** 残余内部标识兜底（上下文未登记中文名时一律改写为中文泛称） */
const STAGE6A_RESIDUAL_REPLACEMENTS: ReadonlyArray<[RegExp, string]> = [
  [/flow-[A-Za-z0-9_-]+/g, '某流线'],
  [/role-[A-Za-z0-9_-]+/g, '某工位'],
  [/eqp-[A-Za-z0-9_-]+/g, '某设备'],
  [/slot-[A-Za-z0-9_-]+/g, '某候选位置'],
  [EDGE_ID_RE, '某通道段'],
  [SIMIO_RUN_ID_RE, '某次仿真'],
];

/**
 * 阶段 6A-2 业务视角脱敏：英文枚举 / 字段名 → 中文，通道段编号 → 中文走廊名，
 * 再复用既有脱敏（工位 / 设备 / 槽位 / 流线编号 → 中文名 + 技术标识兜底），
 * 最后清零残余内部标识。工程视角不调用本函数，直接展示原文。
 */
export function stage6aBusinessText(
  text: string | null | undefined,
  ctx: Stage6aMaskContext = {},
): string {
  if (!text) return text ?? '';
  let out = text;
  for (const [pattern, replacement] of STAGE6A_ENUM_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  for (const [pattern, replacement] of STAGE6A_FIELD_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  out = out.replace(SIMIO_RUN_ID_RE, '某次仿真');
  out = out.replace(EDGE_ID_RE, (edgeId) => {
    const edges = ctx.layout?.aisleGraph.edges ?? [];
    // 未在当前平面登记的通道段只给中文泛称，避免把「未命名走廊」误当成真实名称
    if (!edges.some((edge) => edge.edgeId === edgeId)) return '某通道段';
    return edgeDisplayName(ctx.layout, edgeId) || '某通道段';
  });
  out = businessWarningText(out, ctx);
  for (const [pattern, replacement] of STAGE6A_RESIDUAL_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

/** Simio 校验问题业务视角文案（只给中文问题类型 + 脱敏描述，不露 code / path） */
export function simioIssueBusinessText(
  issue: SimioIssue,
  ctx: Stage6aMaskContext = {},
): string {
  return `${simioIssueLabel(issue.code)}：${stage6aBusinessText(issue.message, ctx)}`;
}

/** Simio 告警业务视角文案 */
export function simioWarningBusinessText(
  warning: string | null | undefined,
  ctx: Stage6aMaskContext = {},
): string {
  return stage6aBusinessText(warning, ctx);
}
