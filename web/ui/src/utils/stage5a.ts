/**
 * 阶段 5A-2 纯函数工具集：
 * 1) DXF 导出图种与 10 层标准图层的中文业务标签；
 * 2) 画布拖拽即时算账（两份后端权威回执之间的差值，零前端估距 / 估工时）；
 * 3) From-To 矩阵构建、双向往返识别与 Excel / WPS TSV 解析；
 * 4) #43 预检与落盘问题项的中文脱敏文案。
 *
 * 约定：全部为纯函数（零网络、零 DOM、零 #hex、零原生弹窗），便于 vitest 充分覆盖。
 * 业务视角只出中文名与中文原因，工程视角才附 LAYOUT-* / role-* / eqp-* 等原始标识。
 */

import type {
  DxfExportPreset,
  DxfExportUnit,
  EvaluationPayload,
  FlowEvaluation,
  FromToMatrixIssue,
  FromToMatrixSummary,
  FromToZeroPolicy,
  Layout2D,
  Placement,
} from '../api/types';
import { countReceiptViolations, fmt, hoursByTransportMode } from './labels';

// ---------------------------------------------------------------------------
// 一、DXF 导出图种与标准图层（业务中文标签）
// ---------------------------------------------------------------------------

export interface DxfPresetOption {
  key: DxfExportPreset;
  label: string;
  hint: string;
  /** 是否必须提供搬迁对比基准情景 */
  needsBaseline: boolean;
}

/** 3 种交付图种（与后端 PRESET_LAYERS 一一对应） */
export const DXF_EXPORT_PRESETS: DxfPresetOption[] = [
  {
    key: 'layout',
    label: '当前平面定位图',
    hint: '车间平面汇报、设计院底图接续与后续二次导入',
    needsBaseline: false,
  },
  {
    key: 'flow',
    label: '物流路径与强度分析图',
    hint: '物流评审与拥堵排查，含避障折线流线与流向箭头',
    needsBaseline: false,
  },
  {
    key: 'relocation',
    label: '设备搬迁对比图',
    hint: '改造实施与施工交底，叠加原位虚线轮廓与搬迁位移箭头',
    needsBaseline: true,
  },
];

export interface DxfLayerOption {
  /** 工程视角图层名（LAYOUT-*） */
  name: string;
  /** 业务视角中文层名 */
  label: string;
  /** 图层内容说明 */
  content: string;
}

/** 统一 10 层 CAD 标准图层（顺序与后端 STANDARD_LAYERS 一致） */
export const DXF_STANDARD_LAYERS: DxfLayerOption[] = [
  { name: 'LAYOUT-BUILDING', label: '厂房边界', content: '厂房真实多边形边界（兼容 L 型与切角）' },
  { name: 'LAYOUT-OBSTACLE', label: '墙体与障碍', content: '墙体、立柱、禁行区、安全护栏与洁净墙' },
  { name: 'LAYOUT-AISLE', label: '通道骨架', content: '通道中心线、单行箭头与净宽标注' },
  { name: 'LAYOUT-EQUIPMENT', label: '工位与设备轮廓', content: '工位旋转后实际外轮廓与进出料端口' },
  { name: 'LAYOUT-LABEL', label: '名称与尺寸注记', content: '工位中文名称、通道净宽说明与尺寸注记' },
  { name: 'LAYOUT-FLOW', label: '物流路径与强度', content: '实际避障路径、方向箭头与日强度标注' },
  { name: 'LAYOUT-VIOLATION', label: '违约与断路标记', content: '工位重叠框、净距不足连线与断路标记' },
  { name: 'LAYOUT-OLD', label: '搬迁前原位轮廓', content: '基线情景中已移动或旋转工位的原位虚线轮廓' },
  { name: 'LAYOUT-MOVE', label: '搬迁箭头与位移注记', content: '原位到新位的搬迁箭头与位移、转角注记' },
  { name: 'LAYOUT-TITLEBLOCK', label: '审计图签', content: '案例与情景名称、权威状态、治理门控与核心指标' },
];

/** 各图种默认图层（与后端 PRESET_LAYERS 保持一致） */
export const DXF_PRESET_LAYERS: Record<DxfExportPreset, string[]> = {
  layout: [
    'LAYOUT-BUILDING',
    'LAYOUT-OBSTACLE',
    'LAYOUT-AISLE',
    'LAYOUT-EQUIPMENT',
    'LAYOUT-LABEL',
    'LAYOUT-VIOLATION',
    'LAYOUT-TITLEBLOCK',
  ],
  flow: [
    'LAYOUT-BUILDING',
    'LAYOUT-OBSTACLE',
    'LAYOUT-AISLE',
    'LAYOUT-EQUIPMENT',
    'LAYOUT-LABEL',
    'LAYOUT-FLOW',
    'LAYOUT-VIOLATION',
    'LAYOUT-TITLEBLOCK',
  ],
  relocation: [
    'LAYOUT-BUILDING',
    'LAYOUT-OBSTACLE',
    'LAYOUT-AISLE',
    'LAYOUT-EQUIPMENT',
    'LAYOUT-LABEL',
    'LAYOUT-VIOLATION',
    'LAYOUT-OLD',
    'LAYOUT-MOVE',
    'LAYOUT-TITLEBLOCK',
  ],
};

export function presetLabel(preset: DxfExportPreset): string {
  return DXF_EXPORT_PRESETS.find((item) => item.key === preset)?.label ?? '当前平面定位图';
}

export function presetNeedsBaseline(preset: DxfExportPreset): boolean {
  return DXF_EXPORT_PRESETS.find((item) => item.key === preset)?.needsBaseline ?? false;
}

export function exportUnitLabel(unit: DxfExportUnit): string {
  return unit === 'm' ? '米 (m)' : '毫米 (mm)';
}

export function layerLabel(name: string): string {
  return DXF_STANDARD_LAYERS.find((item) => item.name === name)?.label ?? name;
}

/** 业务视角只出中文层名；工程视角在中文层名后附 LAYOUT-* 原始图层名 */
export function layerDisplayText(name: string, engineering: boolean): string {
  const label = layerLabel(name);
  return engineering ? `${label}（${name}）` : label;
}

export function layerOptionsForPreset(preset: DxfExportPreset): DxfLayerOption[] {
  const allowed = new Set(DXF_PRESET_LAYERS[preset]);
  return DXF_STANDARD_LAYERS.filter((item) => allowed.has(item.name));
}

export function defaultLayerSelection(preset: DxfExportPreset): string[] {
  return [...DXF_PRESET_LAYERS[preset]];
}

// ---------------------------------------------------------------------------
// 二、画布拖拽即时算账（零前端估算：全部取两份后端权威回执的差值）
// ---------------------------------------------------------------------------

const MOVE_EPSILON_M = 0.005;
const ROTATION_EPSILON_DEG = 0.005;
const DISTANCE_EPSILON_M = 0.01;
const TOP_AFFECTED_FLOWS = 5;

export interface HoursByMode {
  forklift: number;
  manualCart: number;
  other: number;
  total: number;
}

export interface MovedRoleItem {
  roleId: string;
  roleName: string;
  distanceM: number;
  dxM: number;
  dyM: number;
  /** 中文位移描述，如「东移 6.0 m、北移 1.5 m」或「原地旋转」 */
  directionText: string;
  rotationFromDeg: number;
  rotationToDeg: number;
  rotationDeltaDeg: number;
  /** 中文旋转描述，如「旋转 90°（原 0°）」；未旋转时为 null */
  rotationText: string | null;
}

export interface AffectedFlowItem {
  flowId: string;
  displayName: string;
  fromRoleId: string;
  toRoleId: string;
  fromRoleName: string;
  toRoleName: string;
  intensity: number;
  currentReachable: boolean;
  refReachable: boolean;
  /** 断路时为 null（不参与距离差） */
  currentDistanceM: number | null;
  refDistanceM: number | null;
  deltaDistanceM: number | null;
  reachabilityChanged: boolean;
  /** 排序依据：|Δ距离 × 强度|；距离不可比时退化为强度 */
  score: number;
}

export interface ViolationCounts {
  hardGateViolations: number;
  warningViolations: number;
  unreachableFlows: number;
}

export interface DragEconomics {
  /** 是否具备可用的对照基准（当前与参考回执都在） */
  hasReference: boolean;
  hasChange: boolean;
  movedRoles: MovedRoleItem[];
  tvdCurrentM: number | null;
  tvdRefM: number | null;
  /** 当前 − 参考（负值 = 改善） */
  tvdDeltaM: number | null;
  tvdDeltaPct: number | null;
  hoursCurrent: HoursByMode;
  hoursRef: HoursByMode;
  hoursDelta: HoursByMode;
  annualOpexCurrent: number | null;
  annualOpexRef: number | null;
  /** 年节约 = 参考 − 当前（正值 = 成本下降）；口径不完整时强制为 null */
  annualOpexSaving: number | null;
  /** 年化成本变化率 =（当前 − 参考）/ 参考 × 100（正值 = 成本上升） */
  annualOpexDeltaPct: number | null;
  costIncomplete: boolean;
  costIncompleteReason: string | null;
  violationsCurrent: ViolationCounts;
  violationsRef: ViolationCounts;
  violationsDelta: ViolationCounts;
  affectedFlows: AffectedFlowItem[];
  affectedFlowTotal: number;
  capexEstimate: number | null;
  paybackYears: number | null;
  paybackNote: string;
}

export interface DragEconomicsOptions {
  /** 搬运设备清单（用于把工时按叉车 / 手推车分项归并） */
  equipments?: Array<{ id: string; transportMode: string }> | null;
  /** 工位中文名映射（缺省时从评估流线回填） */
  roleNames?: Record<string, string> | null;
}

function numOrNull(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return value;
}

function emptyHours(): HoursByMode {
  return { forklift: 0, manualCart: 0, other: 0, total: 0 };
}

function hoursOf(
  record: Record<string, number> | null | undefined,
  equipments: Array<{ id: string; transportMode: string }> | null | undefined,
): HoursByMode {
  const split = hoursByTransportMode(record, equipments);
  let total = 0;
  for (const value of Object.values(record ?? {})) {
    if (typeof value === 'number' && Number.isFinite(value)) total += value;
  }
  return { forklift: split.forklift, manualCart: split.manualCart, other: split.other, total };
}

function diffHours(current: HoursByMode, ref: HoursByMode): HoursByMode {
  return {
    forklift: current.forklift - ref.forklift,
    manualCart: current.manualCart - ref.manualCart,
    other: current.other - ref.other,
    total: current.total - ref.total,
  };
}

/** 把角度差归一化到 (-180, 180] */
export function normalizeDeltaDeg(delta: number): number {
  if (!Number.isFinite(delta)) return 0;
  let value = ((delta % 360) + 360) % 360;
  if (value > 180) value -= 360;
  return value;
}

/** 位移方向中文描述（+X 向东、+Y 向北） */
export function directionText(dxM: number, dyM: number): string {
  const parts: string[] = [];
  if (Math.abs(dxM) >= MOVE_EPSILON_M) {
    parts.push(`${dxM > 0 ? '东移' : '西移'} ${fmt(Math.abs(dxM), 1)} m`);
  }
  if (Math.abs(dyM) >= MOVE_EPSILON_M) {
    parts.push(`${dyM > 0 ? '北移' : '南移'} ${fmt(Math.abs(dyM), 1)} m`);
  }
  return parts.join('、');
}

function buildRoleNameIndex(
  roleNames: Record<string, string> | null | undefined,
  evaluations: Array<EvaluationPayload | null | undefined>,
): Map<string, string> {
  const index = new Map<string, string>();
  for (const [id, name] of Object.entries(roleNames ?? {})) {
    if (id && name) index.set(id, name);
  }
  for (const evaluation of evaluations) {
    for (const flow of evaluation?.flows ?? []) {
      if (flow.fromRoleId && flow.fromRoleName && !index.has(flow.fromRoleId)) {
        index.set(flow.fromRoleId, flow.fromRoleName);
      }
      if (flow.toRoleId && flow.toRoleName && !index.has(flow.toRoleId)) {
        index.set(flow.toRoleId, flow.toRoleName);
      }
    }
  }
  return index;
}

function collectMovedRoles(
  currentLayout: Layout2D | null | undefined,
  refLayout: Layout2D | null | undefined,
  nameIndex: Map<string, string>,
): MovedRoleItem[] {
  const refByRole = new Map<string, Placement>();
  for (const placement of refLayout?.placements ?? []) {
    refByRole.set(placement.targetRef.id, placement);
  }
  const moved: MovedRoleItem[] = [];
  for (const current of currentLayout?.placements ?? []) {
    const roleId = current.targetRef.id;
    const ref = refByRole.get(roleId);
    if (!ref) continue;
    const dxM = current.posX - ref.posX;
    const dyM = current.posY - ref.posY;
    const distanceM = Math.hypot(dxM, dyM);
    const rotationDeltaDeg = normalizeDeltaDeg(current.rotationDeg - ref.rotationDeg);
    const movedByPosition = distanceM >= MOVE_EPSILON_M;
    const movedByRotation = Math.abs(rotationDeltaDeg) >= ROTATION_EPSILON_DEG;
    if (!movedByPosition && !movedByRotation) continue;
    moved.push({
      roleId,
      roleName: nameIndex.get(roleId) ?? roleId,
      distanceM,
      dxM,
      dyM,
      directionText: movedByPosition ? directionText(dxM, dyM) : '原地旋转',
      rotationFromDeg: ref.rotationDeg,
      rotationToDeg: current.rotationDeg,
      rotationDeltaDeg,
      rotationText: movedByRotation
        ? `旋转 ${fmt(current.rotationDeg, 0)}°（原 ${fmt(ref.rotationDeg, 0)}°）`
        : null,
    });
  }
  moved.sort((a, b) => b.distanceM - a.distanceM || a.roleId.localeCompare(b.roleId));
  return moved;
}

function collectAffectedFlows(
  currentEval: EvaluationPayload | null | undefined,
  refEval: EvaluationPayload | null | undefined,
): AffectedFlowItem[] {
  const refById = new Map<string, FlowEvaluation>();
  for (const flow of refEval?.flows ?? []) refById.set(flow.flowId, flow);
  const affected: AffectedFlowItem[] = [];
  for (const current of currentEval?.flows ?? []) {
    const ref = refById.get(current.flowId);
    if (!ref) continue;
    const currentReachable = current.reachable === true;
    const refReachable = ref.reachable === true;
    const reachabilityChanged = currentReachable !== refReachable;
    const currentDistanceM = currentReachable ? numOrNull(current.actualDistanceM) : null;
    const refDistanceM = refReachable ? numOrNull(ref.actualDistanceM) : null;
    const deltaDistanceM =
      currentDistanceM !== null && refDistanceM !== null ? currentDistanceM - refDistanceM : null;
    const changed =
      reachabilityChanged || (deltaDistanceM !== null && Math.abs(deltaDistanceM) > DISTANCE_EPSILON_M);
    if (!changed) continue;
    const intensity = numOrNull(current.intensity) ?? 0;
    affected.push({
      flowId: current.flowId,
      displayName: current.displayName,
      fromRoleId: current.fromRoleId,
      toRoleId: current.toRoleId,
      fromRoleName: current.fromRoleName,
      toRoleName: current.toRoleName,
      intensity,
      currentReachable,
      refReachable,
      currentDistanceM,
      refDistanceM,
      deltaDistanceM,
      reachabilityChanged,
      score: deltaDistanceM !== null ? Math.abs(deltaDistanceM) * intensity : intensity,
    });
  }
  affected.sort((a, b) => b.score - a.score || a.flowId.localeCompare(b.flowId));
  return affected;
}

function diffViolations(current: ViolationCounts, ref: ViolationCounts): ViolationCounts {
  return {
    hardGateViolations: current.hardGateViolations - ref.hardGateViolations,
    warningViolations: current.warningViolations - ref.warningViolations,
    unreachableFlows: current.unreachableFlows - ref.unreachableFlows,
  };
}

/**
 * 画布拖拽即时算账：当前（预览）回执 vs 参考（上次保存 / 现状基线）回执。
 * - 全部指标只做两份后端权威回执之间的差值，不做任何前端估距或估工时；
 * - 任一方存在断路流线时，年化成本差与静态回收期强制为 null（口径不完整）；
 * - 静态回收期仅在「口径完整 + 年节约 > 0 + 估算投资 > 0」时给出，并固定标注「试算参考」。
 */
export function computeDragEconomics(
  currentEval: EvaluationPayload | null | undefined,
  refEval: EvaluationPayload | null | undefined,
  currentLayout: Layout2D | null | undefined,
  refLayout: Layout2D | null | undefined,
  capexEstimate?: number | null,
  options?: DragEconomicsOptions,
): DragEconomics {
  const equipments = options?.equipments ?? null;
  const nameIndex = buildRoleNameIndex(options?.roleNames, [currentEval, refEval]);
  const currentMetrics = currentEval?.receipt?.metrics;
  const refMetrics = refEval?.receipt?.metrics;

  const tvdCurrentM = numOrNull(currentMetrics?.tvdActualPr);
  const tvdRefM = numOrNull(refMetrics?.tvdActualPr);
  const tvdDeltaM = tvdCurrentM !== null && tvdRefM !== null ? tvdCurrentM - tvdRefM : null;
  const tvdDeltaPct =
    tvdDeltaM !== null && tvdRefM !== null && tvdRefM !== 0 ? (tvdDeltaM / tvdRefM) * 100 : null;

  const hoursCurrent = hoursOf(currentMetrics?.handlingHoursByEquipment, equipments);
  const hoursRef = refMetrics ? hoursOf(refMetrics.handlingHoursByEquipment, equipments) : emptyHours();
  const hoursDelta = diffHours(hoursCurrent, hoursRef);

  const violationsCurrent = countReceiptViolations(currentEval?.receipt);
  const violationsRef = countReceiptViolations(refEval?.receipt);
  const violationsDelta = diffViolations(violationsCurrent, violationsRef);

  const annualOpexCurrent = numOrNull(currentMetrics?.annualOpex);
  const annualOpexRef = numOrNull(refMetrics?.annualOpex);
  const costIncomplete = violationsCurrent.unreachableFlows > 0 || violationsRef.unreachableFlows > 0;
  const costIncompleteReason = costIncomplete
    ? '存在断路流线，成本口径不完整，无法给出年化成本差与回收期'
    : null;
  const annualOpexSaving =
    costIncomplete || annualOpexCurrent === null || annualOpexRef === null
      ? null
      : annualOpexRef - annualOpexCurrent;
  const annualOpexDeltaPct =
    annualOpexSaving !== null && annualOpexRef !== null && annualOpexRef !== 0
      ? ((annualOpexCurrent as number) - annualOpexRef) / annualOpexRef * 100
      : null;

  const capex = numOrNull(capexEstimate);
  let paybackYears: number | null = null;
  let paybackNote = '试算参考：估算投资 ÷ 年化节约';
  if (costIncomplete) {
    paybackNote = '存在断路流线，成本口径不完整，无法试算回收期';
  } else if (annualOpexSaving === null) {
    paybackNote = '缺少年化成本回执，无法试算回收期';
  } else if (annualOpexSaving <= 0) {
    paybackNote = '年化成本未下降，无需试算回收期';
  } else if (capex === null || capex <= 0) {
    paybackNote = '请输入估算搬迁投资后试算回收期';
  } else {
    paybackYears = capex / annualOpexSaving;
  }

  const movedRoles = collectMovedRoles(currentLayout, refLayout, nameIndex);
  const allAffected = collectAffectedFlows(currentEval, refEval);
  const hasReference = Boolean(currentEval && refEval);
  const hasChange =
    movedRoles.length > 0 ||
    allAffected.length > 0 ||
    (tvdDeltaM !== null && Math.abs(tvdDeltaM) > DISTANCE_EPSILON_M) ||
    hoursDelta.total !== 0 ||
    violationsDelta.hardGateViolations !== 0 ||
    violationsDelta.warningViolations !== 0 ||
    violationsDelta.unreachableFlows !== 0;

  return {
    hasReference,
    hasChange,
    movedRoles,
    tvdCurrentM,
    tvdRefM,
    tvdDeltaM,
    tvdDeltaPct,
    hoursCurrent,
    hoursRef,
    hoursDelta,
    annualOpexCurrent,
    annualOpexRef,
    annualOpexSaving,
    annualOpexDeltaPct,
    costIncomplete,
    costIncompleteReason,
    violationsCurrent,
    violationsRef,
    violationsDelta,
    affectedFlows: allAffected.slice(0, TOP_AFFECTED_FLOWS),
    affectedFlowTotal: allAffected.length,
    capexEstimate: capex,
    paybackYears,
    paybackNote,
  };
}

// ---------------------------------------------------------------------------
// 三、From-To 矩阵构建与双向往返识别
// ---------------------------------------------------------------------------

/** 三态查看模式：全部搬运（只读汇总）/ 仅起止频次（可编辑）/ 仅工艺路线（只读） */
export type MatrixMode = 'all' | 'ft' | 'pr';

export interface MatrixRoleRef {
  roleId: string;
  roleName: string;
  roleCode: string | null;
}

export interface MatrixFtRecord {
  flowId: string;
  equipmentId: string | null;
  equipmentName: string | null;
  /** 主锚点中的每期趟次（缺失时回退为评估强度） */
  tripCountPerPeriod: number;
  intensity: number;
}

export interface MatrixCell {
  fromRoleId: string;
  toRoleId: string;
  fromRoleName: string;
  toRoleName: string;
  isDiagonal: boolean;
  /** 全部搬运合计（工艺路线 + 起止频次） */
  totalIntensity: number;
  prIntensity: number;
  ftIntensity: number;
  prCount: number;
  ftCount: number;
  /** 当前模式下的展示值 */
  value: number;
  flowIds: string[];
  ftRecords: MatrixFtRecord[];
  /** 同一工位对存在多条起止频次记录（后端会阻断歧义覆盖） */
  ftAmbiguous: boolean;
  isBidirectional: boolean;
  /** 0 = 空；1..4 = 相对强度分档（色值一律走 tokens.css 的 --matrix-heat-*） */
  heatLevel: 0 | 1 | 2 | 3 | 4;
  /** 仅「仅起止频次」模式且非对角线时可编辑 */
  editable: boolean;
}

export interface BidirectionalPair {
  aRoleId: string;
  bRoleId: string;
  aRoleName: string;
  bRoleName: string;
  forward: number;
  backward: number;
  total: number;
}

export interface FromToMatrix {
  mode: MatrixMode;
  roles: MatrixRoleRef[];
  rows: MatrixCell[][];
  maxValue: number;
  bidirectionalPairs: BidirectionalPair[];
  hasFt: boolean;
  hasPr: boolean;
  ftCellCount: number;
  prCellCount: number;
}

export interface BuildFromToMatrixInput {
  flows: FlowEvaluation[] | null | undefined;
  roles: Array<{ roleId: string; roleName: string; roleCode?: string | null }> | null | undefined;
  mode: MatrixMode;
  /** 主锚点流线规格（用于回填可编辑趟次与搬运设备） */
  specs?:
    | Array<{
        id: string;
        tripCountPerPeriod?: number;
        equipmentProfileRef?: { id?: string } | null;
      }>
    | null;
}

/** 相对强度分档：0 空 / 1 ≤25% / 2 ≤50% / 3 ≤75% / 4 >75% */
export function heatLevelFor(value: number, max: number): 0 | 1 | 2 | 3 | 4 {
  if (!(value > 0) || !(max > 0)) return 0;
  const ratio = value / max;
  if (ratio <= 0.25) return 1;
  if (ratio <= 0.5) return 2;
  if (ratio <= 0.75) return 3;
  return 4;
}

export function matrixModeLabel(mode: MatrixMode): string {
  if (mode === 'ft') return '仅起止频次';
  if (mode === 'pr') return '仅工艺路线';
  return '全部搬运';
}

export function matrixModeHint(mode: MatrixMode): string {
  if (mode === 'ft') return '可编辑：仅增改起止频次记录，工艺路线保持不变';
  if (mode === 'pr') return '只读：仅展示工艺路线推算流量';
  return '只读汇总：工艺路线与起止频次合计';
}

export function buildFromToMatrix(input: BuildFromToMatrixInput): FromToMatrix {
  const mode = input.mode;
  const specById = new Map((input.specs ?? []).map((spec) => [spec.id, spec]));

  const roles: MatrixRoleRef[] = [];
  const seen = new Set<string>();
  for (const role of input.roles ?? []) {
    if (!role.roleId || seen.has(role.roleId)) continue;
    seen.add(role.roleId);
    roles.push({
      roleId: role.roleId,
      roleName: role.roleName || role.roleId,
      roleCode: role.roleCode ?? null,
    });
  }
  for (const flow of input.flows ?? []) {
    const endpoints: Array<[string, string]> = [
      [flow.fromRoleId, flow.fromRoleName],
      [flow.toRoleId, flow.toRoleName],
    ];
    for (const [id, name] of endpoints) {
      if (!id || seen.has(id)) continue;
      seen.add(id);
      roles.push({ roleId: id, roleName: name || id, roleCode: null });
    }
  }

  const indexById = new Map(roles.map((role, i) => [role.roleId, i]));
  interface Acc {
    pr: number;
    ft: number;
    prCount: number;
    ftCount: number;
    flowIds: string[];
    ftRecords: MatrixFtRecord[];
  }
  const acc: Acc[][] = roles.map(() =>
    roles.map(() => ({ pr: 0, ft: 0, prCount: 0, ftCount: 0, flowIds: [], ftRecords: [] })),
  );

  for (const flow of input.flows ?? []) {
    const i = indexById.get(flow.fromRoleId);
    const j = indexById.get(flow.toRoleId);
    if (i === undefined || j === undefined || i === j) continue;
    const cell = acc[i][j];
    const intensity = numOrNull(flow.intensity) ?? 0;
    cell.flowIds.push(flow.flowId);
    if (flow.flowType === 'from_to_trip') {
      const spec = specById.get(flow.flowId);
      cell.ft += intensity;
      cell.ftCount += 1;
      cell.ftRecords.push({
        flowId: flow.flowId,
        equipmentId: flow.equipmentId ?? spec?.equipmentProfileRef?.id ?? null,
        equipmentName: flow.equipmentName ?? null,
        tripCountPerPeriod: numOrNull(spec?.tripCountPerPeriod) ?? intensity,
        intensity,
      });
    } else if (flow.flowType === 'process_routing') {
      cell.pr += intensity;
      cell.prCount += 1;
    }
  }

  const valueOf = (cell: Acc): number =>
    mode === 'ft' ? cell.ft : mode === 'pr' ? cell.pr : cell.pr + cell.ft;

  let maxValue = 0;
  for (let i = 0; i < roles.length; i += 1) {
    for (let j = 0; j < roles.length; j += 1) {
      if (i === j) continue;
      maxValue = Math.max(maxValue, valueOf(acc[i][j]));
    }
  }

  const rows: MatrixCell[][] = roles.map((from, i) =>
    roles.map((to, j) => {
      const cell = acc[i][j];
      const isDiagonal = i === j;
      const value = isDiagonal ? 0 : valueOf(cell);
      return {
        fromRoleId: from.roleId,
        toRoleId: to.roleId,
        fromRoleName: from.roleName,
        toRoleName: to.roleName,
        isDiagonal,
        totalIntensity: cell.pr + cell.ft,
        prIntensity: cell.pr,
        ftIntensity: cell.ft,
        prCount: cell.prCount,
        ftCount: cell.ftCount,
        value,
        flowIds: cell.flowIds,
        ftRecords: cell.ftRecords,
        ftAmbiguous: cell.ftRecords.length > 1,
        isBidirectional: false,
        heatLevel: heatLevelFor(value, maxValue),
        editable: mode === 'ft' && !isDiagonal,
      };
    }),
  );

  const bidirectionalPairs: BidirectionalPair[] = [];
  for (let i = 0; i < roles.length; i += 1) {
    for (let j = i + 1; j < roles.length; j += 1) {
      const forward = rows[i][j].value;
      const backward = rows[j][i].value;
      if (forward > 0 && backward > 0) {
        rows[i][j].isBidirectional = true;
        rows[j][i].isBidirectional = true;
        bidirectionalPairs.push({
          aRoleId: roles[i].roleId,
          bRoleId: roles[j].roleId,
          aRoleName: roles[i].roleName,
          bRoleName: roles[j].roleName,
          forward,
          backward,
          total: forward + backward,
        });
      }
    }
  }
  bidirectionalPairs.sort((a, b) => b.total - a.total);

  let ftCellCount = 0;
  let prCellCount = 0;
  for (const row of rows) {
    for (const cell of row) {
      if (cell.ftCount > 0) ftCellCount += 1;
      if (cell.prCount > 0) prCellCount += 1;
    }
  }

  return {
    mode,
    roles,
    rows,
    maxValue,
    bidirectionalPairs,
    hasFt: ftCellCount > 0,
    hasPr: prCellCount > 0,
    ftCellCount,
    prCellCount,
  };
}

export function matrixCellAt(
  matrix: FromToMatrix | null | undefined,
  fromRoleId: string,
  toRoleId: string,
): MatrixCell | null {
  if (!matrix) return null;
  const i = matrix.roles.findIndex((role) => role.roleId === fromRoleId);
  const j = matrix.roles.findIndex((role) => role.roleId === toRoleId);
  if (i < 0 || j < 0) return null;
  return matrix.rows[i]?.[j] ?? null;
}

// ---------------------------------------------------------------------------
// 四、Excel / WPS 带表头 TSV 矩阵解析（零写盘预检前的纯前端解析）
// ---------------------------------------------------------------------------

export interface FromToTsvRole {
  roleId: string;
  displayName: string;
  roleCode?: string | null;
}

export interface FromToTsvCell {
  fromRoleId: string;
  toRoleId: string;
  tripCountPerPeriod: number;
}

export interface FromToTsvError {
  /** 1 起始行号（含表头行） */
  row: number;
  /** 1 起始列号；0 表示整行问题 */
  column: number;
  message: string;
}

export interface FromToTsvResult {
  cells: FromToTsvCell[];
  errors: FromToTsvError[];
  /** 忽略的对角线单元格数 */
  ignoredDiagonal: number;
  /** 忽略的空行数 */
  ignoredEmptyRows: number;
  /** 忽略的空白单元格数（emptyPolicy='skip' 时） */
  ignoredEmptyCells: number;
  headerRoleIds: string[];
  rowRoleIds: string[];
  parsedRows: number;
}

function buildRoleMatcher(roles: FromToTsvRole[]): (token: string) => FromToTsvRole | null {
  const byName = new Map<string, FromToTsvRole>();
  const byCode = new Map<string, FromToTsvRole>();
  for (const role of roles) {
    const name = (role.displayName ?? '').trim();
    if (name) byName.set(name, role);
    const code = (role.roleCode ?? '').trim();
    if (code) byCode.set(code.toLowerCase(), role);
  }
  return (token: string) => {
    const trimmed = token.trim();
    if (!trimmed) return null;
    return byName.get(trimmed) ?? byCode.get(trimmed.toLowerCase()) ?? null;
  };
}

/**
 * 解析从 Excel / WPS 复制的带表头 TSV 矩阵：
 * - 首行第 1 列为角标（忽略），其余列为终点工位名（中文名或工位编码）；
 * - 每行第 1 列为起点工位名，其余为非负数值；
 * - 对角线与空行忽略并计数；未知工位名、非数字或负数逐行给出中文错误。
 */
export function parseFromToTsv(
  rawText: string,
  roles: FromToTsvRole[],
  options?: { emptyPolicy?: 'skip' | 'zero' },
): FromToTsvResult {
  const emptyPolicy = options?.emptyPolicy ?? 'skip';
  const matchRole = buildRoleMatcher(roles ?? []);
  const result: FromToTsvResult = {
    cells: [],
    errors: [],
    ignoredDiagonal: 0,
    ignoredEmptyRows: 0,
    ignoredEmptyCells: 0,
    headerRoleIds: [],
    rowRoleIds: [],
    parsedRows: 0,
  };

  const lines = (rawText ?? '').replace(/\uFEFF/g, '').split(/\r\n|\r|\n/);
  const rows = lines.map((line, i) => ({
    rowNo: i + 1,
    cells: line.split('\t').map((item) => item.trim()),
  }));

  const isEmptyRow = (cells: string[]) => cells.every((item) => item === '');
  let headerIndex = -1;
  for (let i = 0; i < rows.length; i += 1) {
    if (isEmptyRow(rows[i].cells)) {
      result.ignoredEmptyRows += 1;
      continue;
    }
    headerIndex = i;
    break;
  }
  if (headerIndex < 0) {
    result.errors.push({
      row: 1,
      column: 0,
      message: '未找到表头行，请复制包含首行终点工位名的矩形区域。',
    });
    return result;
  }

  const header = rows[headerIndex];
  const headerRoles: Array<FromToTsvRole | null> = [null];
  const headerSeen = new Set<string>();
  for (let col = 1; col < header.cells.length; col += 1) {
    const token = header.cells[col];
    if (token === '') {
      headerRoles.push(null);
      continue;
    }
    const role = matchRole(token);
    if (!role) {
      result.errors.push({
        row: header.rowNo,
        column: col + 1,
        message: `未识别的终点工位名「${token}」，请使用工位中文名或工位编码。`,
      });
      headerRoles.push(null);
      continue;
    }
    if (headerSeen.has(role.roleId)) {
      result.errors.push({
        row: header.rowNo,
        column: col + 1,
        message: `终点工位「${token}」在表头重复出现，请删除重复列。`,
      });
      headerRoles.push(null);
      continue;
    }
    headerSeen.add(role.roleId);
    headerRoles.push(role);
  }
  result.headerRoleIds = headerRoles.filter((role): role is FromToTsvRole => role !== null).map((r) => r.roleId);

  const cellSeen = new Set<string>();
  for (let r = headerIndex + 1; r < rows.length; r += 1) {
    const row = rows[r];
    if (isEmptyRow(row.cells)) {
      result.ignoredEmptyRows += 1;
      continue;
    }
    result.parsedRows += 1;
    const fromToken = row.cells[0] ?? '';
    if (fromToken === '') {
      result.errors.push({
        row: row.rowNo,
        column: 1,
        message: '缺少起点工位名，请补全首列。',
      });
      continue;
    }
    const fromRole = matchRole(fromToken);
    if (!fromRole) {
      result.errors.push({
        row: row.rowNo,
        column: 1,
        message: `未识别的起点工位名「${fromToken}」，请使用工位中文名或工位编码。`,
      });
      continue;
    }
    result.rowRoleIds.push(fromRole.roleId);

    const maxCol = Math.max(row.cells.length, headerRoles.length);
    for (let col = 1; col < maxCol; col += 1) {
      const raw = row.cells[col] ?? '';
      const toRole = headerRoles[col] ?? null;
      if (raw === '' && toRole === null) continue;
      if (toRole === null) {
        if (raw !== '') {
          result.errors.push({
            row: row.rowNo,
            column: col + 1,
            message: `第 ${col + 1} 列没有可匹配的终点工位表头，已忽略该值「${raw}」。`,
          });
        }
        continue;
      }
      if (raw === '') {
        if (emptyPolicy === 'skip') {
          result.ignoredEmptyCells += 1;
          continue;
        }
      }
      if (fromRole.roleId === toRole.roleId) {
        result.ignoredDiagonal += 1;
        continue;
      }
      const normalized = raw.replace(/[\s,，]/g, '');
      const value = normalized === '' ? (emptyPolicy === 'zero' ? 0 : null) : Number(normalized);
      if (value === null || !Number.isFinite(value)) {
        result.errors.push({
          row: row.rowNo,
          column: col + 1,
          message: `不是有效数字「${raw}」，请填写非负数值。`,
        });
        continue;
      }
      if (value < 0) {
        result.errors.push({
          row: row.rowNo,
          column: col + 1,
          message: `不允许负数（${raw}），请填写非负数值。`,
        });
        continue;
      }
      const key = `${fromRole.roleId}→${toRole.roleId}`;
      if (cellSeen.has(key)) {
        result.errors.push({
          row: row.rowNo,
          column: col + 1,
          message: `工位对「${fromRole.displayName} → ${toRole.displayName}」重复出现，请核对重复的行或列。`,
        });
        continue;
      }
      cellSeen.add(key);
      result.cells.push({
        fromRoleId: fromRole.roleId,
        toRoleId: toRole.roleId,
        tripCountPerPeriod: value,
      });
    }
  }

  return result;
}

// ---------------------------------------------------------------------------
// 五、#43 预检 / 落盘文案（业务视角脱敏）
// ---------------------------------------------------------------------------

const INTERNAL_ID_PATTERN = /\b(role|eqp|flow)-[A-Za-z0-9_-]+/g;

export interface InternalIdContext {
  roleNames?: Record<string, string> | null;
  equipmentNames?: Record<string, string> | null;
  flowNames?: Record<string, string> | null;
}

const UNKNOWN_LABEL: Record<string, string> = {
  role: '未登记工位',
  eqp: '未登记设备',
  flow: '未登记流线',
};

/** 把后端报文里的 role-* / eqp-* / flow-* 原始编号替换为中文名（业务视角零内部编号泄漏） */
export function sanitizeInternalIds(text: string, ctx?: InternalIdContext): string {
  if (!text) return '';
  return text.replace(INTERNAL_ID_PATTERN, (token, prefix: string) => {
    const table =
      prefix === 'role' ? ctx?.roleNames : prefix === 'eqp' ? ctx?.equipmentNames : ctx?.flowNames;
    return table?.[token] ?? UNKNOWN_LABEL[prefix] ?? '未登记对象';
  });
}

const ISSUE_TITLE: Record<string, string> = {
  DANGLING_ROLE_REF: '工位不存在',
  DANGLING_EQUIPMENT_REF: '搬运设备不存在',
  SELF_LOOP_NOT_ALLOWED: '不允许自环',
  NEGATIVE_TRIP_COUNT: '趟次必须为非负数',
  DUPLICATE_MATRIX_CELL: '单元格重复',
  AMBIGUOUS_EXISTING_FLOW: '存在多条匹配记录',
  DELETE_DOWNGRADED_TO_ZERO: '已安全降级为置零',
  CONTRACT_VIOLATION: '契约校验未通过',
  IMPORT_VALIDATION_FAILED: '矩阵校验未通过',
};

export function matrixIssueTitle(issue: Pick<FromToMatrixIssue, 'code'>): string {
  return ISSUE_TITLE[issue.code] ?? '需要人工核对';
}

export function matrixIssueSeverityLabel(severity: string): string {
  return severity === 'error' ? '阻断' : severity === 'warning' ? '告警' : '提示';
}

export function matrixIssueBusinessText(
  issue: Pick<FromToMatrixIssue, 'message'>,
  ctx?: InternalIdContext,
): string {
  return sanitizeInternalIds(issue.message ?? '', ctx);
}

export function matrixIssueEngineeringText(
  issue: Pick<FromToMatrixIssue, 'code' | 'path' | 'message'>,
): string {
  return `${issue.code ?? 'UNKNOWN'} · ${issue.path || '—'} · ${issue.message ?? ''}`;
}

export function matrixSummaryText(summary: FromToMatrixSummary | null | undefined): string {
  const created = summary?.created ?? 0;
  const updated = summary?.updated ?? 0;
  const zeroed = summary?.zeroed ?? 0;
  const deleted = summary?.deleted ?? 0;
  const unchanged = summary?.unchanged ?? 0;
  return `新增 ${created} 条 · 更新 ${updated} 条 · 清零 ${zeroed} 条 · 删除 ${deleted} 条 · 未变 ${unchanged} 条`;
}

export function zeroPolicyLabel(policy: FromToZeroPolicy): string {
  return policy === 'delete_draft' ? '删除草稿记录（已批准或仍被引用时自动降级为置零）' : '置为 0（保留记录）';
}
