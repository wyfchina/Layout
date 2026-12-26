/**
 * 业务视角中文标签与画布语义令牌映射。
 * 色值一律引用 tokens.css 中的 CSS 变量，组件内不写死颜色。
 */

import type {
  CoverageReport,
  FlowEvaluation,
  ImportSummary,
  Layout2D,
} from '../api/types';

export interface SpaceStyle {
  label: string;
  fill: string;
  stroke: string;
  text: string;
}

export const SPACE_STYLE: Record<string, SpaceStyle> = {
  dock: {
    label: '收发月台',
    fill: 'var(--space-dock-fill)',
    stroke: 'var(--space-dock-stroke)',
    text: 'var(--space-dock-text)',
  },
  storage: {
    label: '货架存储',
    fill: 'var(--space-storage-fill)',
    stroke: 'var(--space-storage-stroke)',
    text: 'var(--space-storage-text)',
  },
  workstation: {
    label: '加工工位',
    fill: 'var(--space-machining-fill)',
    stroke: 'var(--space-machining-stroke)',
    text: 'var(--space-machining-text)',
  },
  machining: {
    label: '加工工位',
    fill: 'var(--space-machining-fill)',
    stroke: 'var(--space-machining-stroke)',
    text: 'var(--space-machining-text)',
  },
  process: {
    label: '加工工位',
    fill: 'var(--space-machining-fill)',
    stroke: 'var(--space-machining-stroke)',
    text: 'var(--space-machining-text)',
  },
  washing: {
    label: '清洗热处理',
    fill: 'var(--space-washing-fill)',
    stroke: 'var(--space-washing-stroke)',
    text: 'var(--space-washing-text)',
  },
  buffer: {
    label: '缓冲暂存',
    fill: 'var(--space-washing-fill)',
    stroke: 'var(--space-washing-stroke)',
    text: 'var(--space-washing-text)',
  },
  assembly: {
    label: '总装线边',
    fill: 'var(--space-assembly-fill)',
    stroke: 'var(--space-assembly-stroke)',
    text: 'var(--space-assembly-text)',
  },
  inspection: {
    label: '检验测试',
    fill: 'var(--space-inspection-fill)',
    stroke: 'var(--space-inspection-stroke)',
    text: 'var(--space-inspection-text)',
  },
  qa: {
    label: '检验测试',
    fill: 'var(--space-inspection-fill)',
    stroke: 'var(--space-inspection-stroke)',
    text: 'var(--space-inspection-text)',
  },
  utility: {
    label: '功能区域',
    fill: 'var(--space-default-fill)',
    stroke: 'var(--space-default-stroke)',
    text: 'var(--space-default-text)',
  },
  default: {
    label: '功能区域',
    fill: 'var(--space-default-fill)',
    stroke: 'var(--space-default-stroke)',
    text: 'var(--space-default-text)',
  },
};

/** 先看契约 spaceClass，再回退 capabilityTags（与视觉基准一致） */
export function roleSpaceStyle(
  role: { spaceClass?: string; capabilityTags?: string[] } | null | undefined,
): SpaceStyle {
  if (!role) return SPACE_STYLE.default;
  const spaceClass = (role.spaceClass ?? '').toLowerCase();
  if (SPACE_STYLE[spaceClass]) return SPACE_STYLE[spaceClass];
  const tags = (role.capabilityTags ?? []).join(' ');
  if (tags.includes('washing')) return SPACE_STYLE.washing;
  if (tags.includes('assembly')) return SPACE_STYLE.assembly;
  if (tags.includes('qa') || tags.includes('cmm')) return SPACE_STYLE.qa;
  if (tags.includes('cnc')) return SPACE_STYLE.machining;
  return SPACE_STYLE.default;
}

export const VIOLATION_LABEL: Record<string, string> = {
  STATION_OVERLAP: '工位轮廓重叠',
  OUT_OF_BOUNDS: '超出厂房边界',
  OBSTACLE_COLLISION: '与障碍物碰撞',
  MIN_DISTANCE_VIOLATION: '安全净距不足',
};

export const REASON_LABEL: Record<string, string> = {
  NO_AISLE_ACCESS: '缺少走廊接入',
  BLOCKED_BY_OBSTACLE: '接入段被障碍阻断',
  WIDTH_OR_HEIGHT_EXCEEDED: '走廊净宽或限高不足',
  ONE_WAY_DEADLOCK: '单行道死锁',
  MODE_FORBIDDEN: '走廊禁止该方式通行',
};

export const MODE_LABEL: Record<string, string> = {
  forklift: '叉车',
  manual_cart: '手推车',
  agv: 'AGV',
  pedestrian: '人行',
  // 阶段 4A-2：走廊通行方式多选补齐冻结 TransportMode 枚举的中文名，避免业务视角直出英文枚举
  pallet_jack: '手动液压车',
  conveyor: '输送线',
  crane: '行车',
  subjective: '主观关系',
};

export const CATEGORY_LABEL: Record<string, string> = {
  PR: '工艺路线',
  FT: '起止频次',
  SU: '主观关系',
};

export const FLOW_TYPE_LABEL: Record<string, string> = {
  process_routing: '工艺路线',
  from_to_trip: '起止频次',
  subjective_opinion: '主观关系',
};

export const SCENARIO_TYPE_LABEL: Record<string, string> = {
  baseline: '现状基线',
  candidate: '候选方案',
  fault_injection: '故障注入负例',
};

export const AUTHORITY_LABEL: Record<string, string> = {
  approved: '已批准',
  field_verified: '现场已核实',
  candidate_not_approved: '候选未批准',
};

export const TEMPORAL_LABEL: Record<string, string> = {
  historical_current_state: '历史现状',
  planned_future: '已计划未来',
  projected_suggestion: '推演建议',
};

export const OBSTACLE_TYPE_LABEL: Record<string, string> = {
  wall: '隔墙',
  column: '立柱',
  no_go_zone: '禁行区',
  safety_barrier: '安全护栏',
  cleanroom_wall: '洁净室隔墙',
};

export const NODE_TYPE_LABEL: Record<string, string> = {
  intersection: '交叉口',
  door: '门洞',
  dock_access: '月台接入点',
  elevator: '货梯',
  waypoint: '路径点',
};

export const SEVERITY_LABEL: Record<string, string> = {
  hard_gate: '硬约束阻断',
  warning: '预警提示',
};

export const PORT_TYPE_LABEL: Record<string, string> = {
  in: '进料口',
  out: '出料口',
  bidirectional: '双向口',
  maintenance: '维护口',
};

export const MATERIAL_CLASS_LABEL: Record<string, string> = {
  finished_good: '成品',
  semi_finished: '半成品',
  raw_material: '原材料',
  packaging: '包装物',
  consumable: '辅料',
  waste: '废料',
};

export const RULE_CATEGORY_LABEL: Record<string, string> = {
  contamination: '污染隔离',
  noise_heat_vibration: '噪声 / 热 / 振动',
  safety: '安全防护',
  fire: '消防',
  logistics: '物流动线',
};

export const DISTANCE_BASIS_LABEL: Record<string, string> = {
  edge_to_edge: '外轮廓边缘到边缘',
  center_to_center: '中心到中心',
  port_to_port: '端口到端口',
};

export const ASSUMPTION_LABEL: Record<string, string> = {
  conceptualRelocationCapex: '概念性搬迁与改造投资',
  conceptualPeakFactor: '概念性高峰尖峰系数',
};

export const SOLVER_METHOD_LABEL: Record<string, string> = {
  qap_cp_sat: '二次指派 + 约束规划（QAP / CP-SAT）',
  // 阶段 4B-2：补齐冻结枚举其余三值的中文名，避免业务视角直出英文枚举
  qap_mip: '精确整数规划（可给出最优性证明）',
  tabu_search: '禁忌搜索',
  simulated_annealing: '模拟退火',
};

export const CAPABILITY_LABEL: Record<string, string> = {
  receiving: '收货',
  'forklift-dock': '叉车月台',
  'pallet-storage': '托盘存储',
  'raw-material': '原材料',
  'cnc-milling': 'CNC 铣削加工',
  roughing: '粗加工',
  finishing: '精加工',
  washing: '清洗',
  'heat-treat': '热处理',
  'cmm-inspection': '三坐标检验',
  'clean-zone': '洁净区',
  'final-assembly': '总装',
  'line-side': '线边',
  shipping: '发货',
};

export const OBJECTIVE_WEIGHT_LABEL: Record<string, string> = {
  tvdActual: '实际搬运总距离',
  handlingHours: '搬运工时',
  crossings: '流线交叉次数',
  relocationPenalty: '搬迁惩罚',
};

/** 面积型违约（重叠 / 碰撞）用 m²，长度型违约（净距 / 越界）用 m */
export function violationUnit(violationType: string): string {
  return violationType === 'STATION_OVERLAP' || violationType === 'OBSTACLE_COLLISION' ? 'm²' : 'm';
}

export function portTypeLabel(portType: string | null | undefined): string {
  if (!portType) return '—';
  return PORT_TYPE_LABEL[portType] ?? portType;
}

export function materialClassLabel(materialClass: string | null | undefined): string {
  if (!materialClass) return '—';
  return MATERIAL_CLASS_LABEL[materialClass] ?? materialClass;
}

export function ruleCategoryLabel(ruleCategory: string | null | undefined): string {
  if (!ruleCategory) return '—';
  return RULE_CATEGORY_LABEL[ruleCategory] ?? ruleCategory;
}

export function distanceBasisLabel(distanceBasis: string | null | undefined): string {
  if (!distanceBasis) return '—';
  return DISTANCE_BASIS_LABEL[distanceBasis] ?? distanceBasis;
}

export function assumptionLabel(assumptionKey: string): string {
  return ASSUMPTION_LABEL[assumptionKey] ?? '未批准规划假设';
}

export function solverMethodLabel(solverMethod: string | null | undefined): string {
  if (!solverMethod) return '—';
  return SOLVER_METHOD_LABEL[solverMethod] ?? solverMethod;
}

export function objectiveWeightLabel(key: string): string {
  return OBJECTIVE_WEIGHT_LABEL[key] ?? key;
}

export function capabilityLabel(tag: string): string {
  return CAPABILITY_LABEL[tag] ?? tag;
}

export function severityLabel(severity: string | null | undefined): string {
  if (!severity) return '—';
  return SEVERITY_LABEL[severity] ?? severity;
}

/**
 * 把回执中「按设备」给出的搬运工时按搬运方式分组展示（纯展示归并，不做任何工时估算）：
 * 设备 id → 方式来自主锚点 handlingEquipmentProfiles.transportMode。
 */
export function hoursByTransportMode(
  handlingHoursByEquipment: Record<string, number> | null | undefined,
  equipments: Array<{ id: string; transportMode: string }> | null | undefined,
): { forklift: number; manualCart: number; other: number } {
  const modeById = new Map((equipments ?? []).map((item) => [item.id, item.transportMode]));
  const result = { forklift: 0, manualCart: 0, other: 0 };
  for (const [equipmentId, hours] of Object.entries(handlingHoursByEquipment ?? {})) {
    const mode = modeById.get(equipmentId);
    if (mode === 'forklift') result.forklift += hours;
    else if (mode === 'manual_cart') result.manualCart += hours;
    else result.other += hours;
  }
  return result;
}

export function violationLabel(violationType: string): string {
  return VIOLATION_LABEL[violationType] ?? '合规提示';
}

export function reasonLabel(reasonCode: string | null): string {
  if (!reasonCode) return '—';
  return REASON_LABEL[reasonCode] ?? '路径不可达';
}

export function modeLabel(mode: string | null): string {
  if (!mode) return '—';
  return MODE_LABEL[mode] ?? mode;
}

export function categoryLabel(category: string): string {
  return CATEGORY_LABEL[category] ?? category;
}

export function scenarioTypeLabel(scenarioType: string | null | undefined): string {
  if (!scenarioType) return '—';
  return SCENARIO_TYPE_LABEL[scenarioType] ?? scenarioType;
}

export function authorityLabel(authorityStatus: string | null | undefined): string {
  if (!authorityStatus) return '—';
  return AUTHORITY_LABEL[authorityStatus] ?? authorityStatus;
}

export function temporalLabel(temporalGroup: string | null | undefined): string {
  if (!temporalGroup) return '—';
  return TEMPORAL_LABEL[temporalGroup] ?? temporalGroup;
}

export function isSubjectiveFlow(flow: FlowEvaluation): boolean {
  return flow.flowType === 'subjective_opinion';
}

export function flowStrokeColor(flow: FlowEvaluation, isFocus: boolean): string {
  if (isFocus) return 'var(--flow-active)';
  if (isSubjectiveFlow(flow)) return 'var(--flow-subjective)';
  return flow.transportMode === 'forklift' ? 'var(--flow-forklift)' : 'var(--flow-cart)';
}

/**
 * 流线箭头标记；`idPrefix` 供同页第二套画布（只读联动预览）使用，避免 SVG defs id 冲突。
 */
export function flowMarkerId(flow: FlowEvaluation, isFocus: boolean, idPrefix = ''): string {
  if (isFocus) return `url(#${idPrefix}arrowActive)`;
  if (isSubjectiveFlow(flow)) return `url(#${idPrefix}arrowSubj)`;
  return flow.transportMode === 'forklift'
    ? `url(#${idPrefix}arrowForklift)`
    : `url(#${idPrefix}arrowCart)`;
}

/** 通道段净宽快捷切换档位（画布右键菜单与属性栏共用） */
export const QUICK_EDGE_WIDTHS = [1.8, 3.0, 3.5];

/**
 * 候选槽位业务视角中文序号标签（阶段 4A-2 收口）：
 * 默认业务视角只显示「候选槽位 N」，不裸露 slot-* 内部编号；工程视角另行显示原始 slotId。
 */
export function slotBusinessLabel(index: number): string {
  return `候选槽位 ${index + 1}`;
}

export interface BusinessTextContext {
  layout?: Layout2D | null;
  flows?: Array<{ flowId: string; displayName: string }> | null;
}

/** 纯 ASCII 标识（内部编号 / 英文枚举）一律不得作为业务名称 */
const ASCII_TOKEN_RE = /^[A-Za-z0-9][A-Za-z0-9_./-]*$/;

/** 只接受中文业务名；纯 ASCII 标识视为缺失，避免内部编号进入业务正文 */
function businessLabelText(value: string | null | undefined): string {
  const text = (value ?? '').trim();
  if (!text || ASCII_TOKEN_RE.test(text)) return '';
  return text;
}

/**
 * 通道段 → 业务可读走廊名（绝不暴露 `e-*` 内部编号）：
 * 1) 优先边 label；
 * 2) 否则用两端节点中文 label 组合；
 * 3) 再否则用通道列表稳定序号「通道段 #N」（1 起始，与后端
 *    `engine/ai_governance/diagnosis.py::_edge_name` 口径逐位一致）；
 * 4) 全部缺失时回退「未命名走廊」。
 */
export function edgeDisplayName(layout: Layout2D | null | undefined, edgeId: string): string {
  const edges = layout?.aisleGraph.edges ?? [];
  const index = edges.findIndex((edge) => edge.edgeId === edgeId);
  const edge = index >= 0 ? edges[index] : undefined;
  const label = businessLabelText(edge?.label);
  if (label) return label;
  const nodesById = new Map((layout?.aisleGraph.nodes ?? []).map((node) => [node.nodeId, node]));
  const start = businessLabelText(edge ? nodesById.get(edge.fromNodeId)?.label : undefined);
  const end = businessLabelText(edge ? nodesById.get(edge.toNodeId)?.label : undefined);
  if (start && end) return `${start}—${end} 走廊段`;
  if (start || end) return `${start || end} 侧走廊段`;
  if (index >= 0) return `通道段 #${index + 1}`;
  return '未命名走廊';
}

/** 引擎文案里残留的英文枚举：先去括号整串，再兜底替换单词 */
const ENUM_TEXT_REPLACEMENTS: Array<[string, string]> = [
  ['（UNREACHABLE）', ''],
  ['UNREACHABLE', '路径不可达'],
];

/**
 * 搬运方式英文枚举 → 中文（业务视角 0 泄漏；工程视角不经过本函数）。
 * 口径与后端 `engine/ai_governance/diagnosis.py::MODE_LABELS` 逐位一致。
 */
const MODE_BUSINESS_LABEL: Record<string, string> = {
  forklift: '叉车',
  manual_cart: '手推车',
  pallet_jack: '手动液压车',
  agv: 'AGV',
  conveyor: '输送线',
  crane: '行车',
  pedestrian: '人员步行',
};

/**
 * 只替换独立枚举词：前后不得紧邻标识符字符（含 `-` / `_`），
 * 避免把 `eqp-forklift-09` 这类内部编号误改写成 `eqp-叉车-09`。
 */
const MODE_TOKEN_RE =
  /(^|[^A-Za-z0-9_-])(forklift|manual_cart|pallet_jack|agv|conveyor|crane|pedestrian)(?![A-Za-z0-9_-])/g;

/**
 * 业务视角文案去内部编号与英文枚举（工程视角折叠区仍保留原文）：
 * - 通道节点编号 → 节点中文标签（同时登记「标签 编号」长键，避免出现重复名称）；
 * - 通道边编号 → 中文走廊名（`edgeDisplayName`，旧历史审查记录同样兜底）；
 * - 流线编号（含引擎提示里的 `pr-02a` 简写形式）→ 流线中文名称；
 * - `（UNREACHABLE）` 等英文枚举与搬运方式英文枚举 → 中文。
 * 长键优先替换，避免短编号截断误替换；未登记的编号保持原样，绝不静默丢弃。
 */
export function businessText(text: string | null | undefined, ctx: BusinessTextContext): string {
  if (!text) return text ?? '';
  const replacements: Array<[string, string]> = [];
  for (const node of ctx.layout?.aisleGraph.nodes ?? []) {
    const label = (node.label ?? '').trim();
    if (!label) continue;
    replacements.push([`${label} ${node.nodeId}`, `“${label}”`]);
    replacements.push([node.nodeId, `“${label}”`]);
  }
  if (ctx.layout) {
    for (const edge of ctx.layout.aisleGraph.edges) {
      replacements.push([edge.edgeId, `“${edgeDisplayName(ctx.layout, edge.edgeId)}”`]);
    }
  }
  for (const flow of ctx.flows ?? []) {
    const name = (flow.displayName ?? '').trim();
    if (!name) continue;
    replacements.push([flow.flowId, `“${name}”`]);
    const shortId = flow.flowId.replace(/^flow-/, '');
    if (shortId !== flow.flowId) replacements.push([shortId, `“${name}”`]);
  }
  let out = text;
  for (const [raw, label] of replacements.sort((a, b) => b[0].length - a[0].length)) {
    if (raw && out.includes(raw)) out = out.split(raw).join(label);
  }
  for (const [raw, label] of ENUM_TEXT_REPLACEMENTS) {
    if (out.includes(raw)) out = out.split(raw).join(label);
  }
  out = out.replace(
    MODE_TOKEN_RE,
    (_match, prefix: string, token: string) => `${prefix}${MODE_BUSINESS_LABEL[token]}`,
  );
  return out;
}

/** 回执违约计数（主画布 KPI 与 DXF 预检摘要共用，保证三值逐位一致） */
export interface ReceiptViolationCounts {
  hardGateViolations: number;
  warningViolations: number;
  unreachableFlows: number;
}

export function countReceiptViolations(
  receipt:
    | {
        violations?: Array<{ severity: string }> | null;
        unreachableFlows?: Array<unknown> | null;
      }
    | null
    | undefined,
): ReceiptViolationCounts {
  const violations = receipt?.violations ?? [];
  const hard = violations.filter((item) => item.severity === 'hard_gate').length;
  return {
    hardGateViolations: hard,
    warningViolations: violations.length - hard,
    unreachableFlows: (receipt?.unreachableFlows ?? []).length,
  };
}

/** 数字格式化：统一千分位与小数位，缺失值显示破折号 */
export function fmt(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function fmtSignedPct(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${fmt(value, digits)}%`;
}

// ---------------------------------------------------------------------------
// 阶段 3B：寻优任务 / 敏感性压测 / 高峰拥堵 / 治理签认 的中文标签与格式化。
// 全部为纯函数（便于 vitest 直接覆盖），组件内不写死颜色，进度条与徽标只用语义类名。
// ---------------------------------------------------------------------------

export const JOB_STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '求解中',
  completed: '已完成',
  failed: '未找到可行解',
  cancelled: '已取消',
};

export function jobStatusLabel(status: string | null | undefined): string {
  if (!status) return '—';
  return JOB_STATUS_LABEL[status] ?? status;
}

export const GATE_STATUS_LABEL: Record<string, string> = {
  pending: '待逐条回应必答项',
  cleared: '已签认放行',
  stale: '布局已变更，旧签认已过期',
};

export function gateStatusLabel(gateStatus: string | null | undefined): string {
  if (!gateStatus) return '未审查';
  return GATE_STATUS_LABEL[gateStatus] ?? gateStatus;
}

export const ACK_ACTION_LABEL: Record<string, string> = {
  plan_fix: '计划整改',
  waive_with_evidence: '凭依据豁免',
  accepted_risk: '知悉并接受风险',
};

export function ackActionLabel(action: string | null | undefined): string {
  if (!action) return '—';
  return ACK_ACTION_LABEL[action] ?? action;
}

export const CONFLICT_TYPE_LABEL: Record<string, string> = {
  mixed_traffic: '人车混行',
  counter_flow: '双向对冲',
};

export function conflictTypeLabel(conflictType: string | null | undefined): string {
  if (!conflictType) return '—';
  return CONFLICT_TYPE_LABEL[conflictType] ?? conflictType;
}

export const CAPACITY_SOURCE_LABEL: Record<string, string> = {
  des_sim: '仿真视图给定',
  default_reference: '按净宽默认参考',
};

export function capacitySourceLabel(source: string | null | undefined): string {
  if (!source) return '—';
  return CAPACITY_SOURCE_LABEL[source] ?? source;
}

export const PEAK_FACTOR_SOURCE_LABEL: Record<string, string> = {
  'views/des_sim.json': '高峰仿真视图给定',
  'assumptions.json:conceptualPeakFactor': '概念性高峰尖峰系数（未批准假设）',
  request_override: '本次请求显式覆盖',
  default: '引擎默认系数',
};

export function peakFactorSourceLabel(source: string | null | undefined): string {
  if (!source) return '—';
  return PEAK_FACTOR_SOURCE_LABEL[source] ?? source;
}

export const GOVERNANCE_MODULE_LABEL: Record<string, string> = {
  compliance: '规则合规',
  adversarial: '对抗式前提证伪',
  diagnosis: '异常诊断',
  knowledge: '知识拓展',
};

export function governanceModuleLabel(module: string | null | undefined): string {
  if (!module) return '—';
  return GOVERNANCE_MODULE_LABEL[module] ?? module;
}

const UNIT_LABEL: Record<string, string> = {
  '%': '%',
  CNY: '元',
  count: '个',
  enum: '',
  h: '小时',
  m: 'm',
  ratio: '',
  'trips/period': '车次/周期',
  year: '年',
};

export type Tone = 'ok' | 'warn' | 'bad' | 'muted';

/** 引擎分级 → 语义色调：拥堵 green/amber/red、负荷 normal/approaching/over */
export function gradeTone(grade: string | null | undefined): Tone {
  switch (grade) {
    case 'green':
    case 'normal':
      return 'ok';
    case 'amber':
    case 'approaching':
      return 'warn';
    case 'red':
    case 'over':
      return 'bad';
    default:
      return 'muted';
  }
}

/** 进度条宽度百分比（0–100，裁剪越界值，缺失值按 0 处理） */
export function barPercent(value: number | null | undefined, max = 1): number {
  if (value === null || value === undefined || Number.isNaN(value) || max <= 0) return 0;
  return Math.max(0, Math.min(100, (value / max) * 100));
}

/** 解析产量倍率输入（逗号 / 空格 / 中文逗号分隔），去重并升序，最多 8 档 */
export function parseMultipliers(text: string): { values: number[]; error: string | null } {
  const parts = text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (parts.length === 0) return { values: [], error: '请至少填写一个产量倍率' };
  const values: number[] = [];
  for (const part of parts) {
    const num = Number(part);
    if (!Number.isFinite(num) || num <= 0) {
      return { values: [], error: `倍率「${part}」不是大于 0 的数字` };
    }
    values.push(num);
  }
  const unique = Array.from(new Set(values)).sort((a, b) => a - b);
  if (unique.length > 8) return { values: [], error: '倍率最多 8 档' };
  return { values: unique, error: null };
}

/** 证据项中的内部键名 / 枚举原始值（业务视角需翻译或隐藏，工程视角原样保留） */
const TECH_EVIDENCE_VALUE = /^[A-Za-z][A-Za-z0-9_./-]*$/;

/** 证据项标签本身属于纯工程口径（业务视角隐藏该行，工程视角保留） */
const TECH_EVIDENCE_LABELS = new Set(['假设键名']);

/** 治理证据内部键名 → 中文业务表述（无现成口径的补充项） */
const EVIDENCE_ENUM_LABEL: Record<string, string> = {
  'anchors.materialFlowSpecs': '主锚点物料流线清单',
  'views/des_sim.json': '离散事件仿真视图',
};

/**
 * 治理证据项 → 中文一行文本（单位按中文口径展示）。
 * - `business: true`（业务视角）：内部键名 / 枚举译为中文业务表述；未登记的内部标识与纯工程口径行隐藏（返回 `null`）。
 * - `business: false`（工程视角，默认）：原样输出，保留英文键名与枚举供实施与审计核对。
 */
export function evidenceText(
  item: { label: string; value: number | string; unit: string },
  options: { business: boolean } = { business: false },
): string | null {
  if (options.business) {
    if (TECH_EVIDENCE_LABELS.has(item.label)) return null;
    if (typeof item.value === 'string') {
      const raw = item.value.trim();
      if (TECH_EVIDENCE_VALUE.test(raw)) {
        const translated = AUTHORITY_LABEL[raw] ?? ASSUMPTION_LABEL[raw] ?? EVIDENCE_ENUM_LABEL[raw];
        return translated ? `${item.label}：${translated}` : null;
      }
    }
  }
  const raw = typeof item.value === 'number' ? item.value : Number(item.value);
  const value =
    typeof item.value === 'number' || Number.isFinite(raw)
      ? fmt(raw, Number.isInteger(raw) ? 0 : 2)
      : String(item.value);
  const unit = UNIT_LABEL[item.unit] ?? item.unit;
  return `${item.label}：${value}${unit ? ` ${unit}` : ''}`;
}

/** 门控横幅文案：未审查 / 待逐条回应必答项（X/Y）/ 已签认放行 / 布局已变更需复审 */
export function gateBannerText(input: {
  hasReview: boolean;
  gateStatus: string | null | undefined;
  isStale: boolean;
  mandatoryCount: number;
  acknowledgedCount: number;
}): { tone: Tone; title: string; detail: string } {
  if (!input.hasReview) {
    return {
      tone: 'muted',
      title: '未审查',
      detail: '当前情景尚未发起治理审查；发起后需逐条回应必答质询方可放行。',
    };
  }
  if (input.isStale || input.gateStatus === 'stale') {
    return {
      tone: 'bad',
      title: '布局已变更，旧签认已过期需复审',
      detail: '绑定摘要与当前情景不一致；请重新发起治理审查后再逐条签认。',
    };
  }
  if (input.gateStatus === 'cleared') {
    return {
      tone: 'ok',
      title: '已签认放行',
      detail: `必答质询 ${input.mandatoryCount} 条已全部逐条回应并签认；导出的评审报告将附签认附录。`,
    };
  }
  return {
    tone: 'warn',
    title: `待逐条回应必答项（${input.acknowledgedCount}/${input.mandatoryCount}）`,
    detail: '每条必答质询须填写处置动作、理由与签认人；未清零前导出的报告仅给出未签认提示。',
  };
}

// ---------------------------------------------------------------------------
// 第三方审计闭环（P1-01 / P1-02）：KPI 基线副文案判定 + 业务视角提示脱敏。
// 全部为纯函数，便于 vitest 直接覆盖；工程视角一律保留原文供实施与审计核对。
// ---------------------------------------------------------------------------

export interface KpiDistanceSubInput {
  /** 草稿预览提示（优先展示） */
  previewNote: string | null;
  /** 对比结果的基线情景 id（可能尚未加载） */
  baselineScenarioId: string | null | undefined;
  /** 当前情景 id */
  scenarioId: string | null | undefined;
  /** 对比行中的距离变化百分比；`null` 表示对比表尚未包含该情景 */
  deltaTvdActualPrPct: number | null | undefined;
}

/**
 * 画布「实际搬运总距离」卡片副文案：
 * 1) 有预览提示 → 预览提示；
 * 2) 当前情景确为对比基线（`baselineScenarioId === scenarioId`）→ 「当前情景为对比基线」；
 * 3) 对比表已给出距离变化 → 「较基线 ±X%」；
 * 4) 其余（对比表尚未包含该行）→ 「对比结果更新中」，**绝不**回退为「当前情景为对比基线」。
 */
export function kpiDistanceSub(input: KpiDistanceSubInput): string {
  if (input.previewNote) return input.previewNote;
  if (
    input.baselineScenarioId &&
    input.scenarioId &&
    input.baselineScenarioId === input.scenarioId
  ) {
    return '当前情景为对比基线';
  }
  const pct = input.deltaTvdActualPrPct;
  if (typeof pct === 'number' && Number.isFinite(pct)) {
    return `较基线 ${fmtSignedPct(pct)}`;
  }
  return '对比结果更新中';
}

export interface WarningTextContext {
  /** 工位 id → 中文名 */
  roleNameById?: Record<string, string> | null;
  /** 候选槽位 id → 中文标签（如「候选位置 3」） */
  slotLabelById?: Record<string, string> | null;
  /** 设备 id → 中文名 */
  equipmentNameById?: Record<string, string> | null;
  /** 流线清单（复用 businessText 做流线编号 → 中文名） */
  flows?: Array<{ flowId: string; displayName: string }> | null;
}

/** 业务视角必须清零的内部技术标识（第三方审计口径，命中数须为 0） */
export const TECH_WARNING_TOKENS: readonly string[] = [
  'role-',
  'slot-',
  'rule-',
  'allowedCapabilities',
  'hard_gate',
  'maxWidthM',
  'maxLengthM',
  'assumptions.json',
  'conceptualPeakFactor',
  'authorityStatus',
  'views/des_sim.json',
  'des_sim.json',
  'case.yaml',
  'periodWorkHours',
  'shiftCalendar',
];

/** 整句替换：先把含技术标识的引擎提示改写为纯中文业务表述 */
const WARNING_PHRASE_REPLACEMENTS: Array<[RegExp, string]> = [
  [/旋转后外包框宽度超出槽位\s*maxWidthM/g, '旋转后占地宽度超出该位置允许的宽度'],
  [/旋转后外包框长度超出槽位\s*maxLengthM/g, '旋转后占地长度超出该位置允许的长度'],
  [/工位能力标签与槽位\s*allowedCapabilities\s*无交集/g, '工位能力与该位置允许的能力不匹配'],
  [
    /违反\s*hard_gate\s*净距规则\s*\S+?\s*（对固定工位\s*(\S+?)\s*）/g,
    '违反安全净距硬性规则（对固定工位 $1）',
  ],
  [/规则\s*\S+?\s*的目标槽位未在平面图中放置/g, '某条净距规则的目标槽位未在平面图中放置'],
  [
    /des_sim\.json\s*的\s*shiftCalendar\s*无有效班次工时，已回退到\s*case\.yaml\s*的\s*periodWorkHours。/g,
    '高峰仿真视图未给出有效班次工时，已回退到案例包的周期工时设置。',
  ],
  [
    /情景缺少\s*views\/des_sim\.json：已回退到\s*case\.yaml\s*的\s*periodWorkHours、assumptions\.json\s*的\s*conceptualPeakFactor\s*与按净宽给出的默认参考通行能力。/g,
    '当前情景没有高峰仿真视图：已回退到案例包的周期工时、概念性高峰尖峰系数与按净宽给出的默认参考通行能力。',
  ],
  [
    /取自\s*assumptions\.json\s*的\s*conceptualPeakFactor/g,
    '取自概念性高峰尖峰系数',
  ],
  [/设备\s*\S+?\s*未在主锚点中登记，已忽略。/g, '所选设备未在案例主数据中登记，已忽略。'],
];

/** 兜底替换：任何残留的内部技术标识一律改写为中文口径，保证业务视角 0 泄漏 */
const TECH_TOKEN_REPLACEMENTS: Array<[RegExp, string]> = [
  [/views\/des_sim\.json/g, '高峰仿真视图'],
  [/des_sim\.json/g, '高峰仿真视图'],
  [/assumptions\.json/g, '案例假设清单'],
  [/case\.yaml/g, '案例包配置'],
  [/conceptualPeakFactor/g, '概念性高峰尖峰系数'],
  [/periodWorkHours/g, '周期工时'],
  [/shiftCalendar/g, '班次日历'],
  [/authorityStatus/g, '审批状态'],
  [/allowedCapabilities/g, '允许的能力'],
  [/hard_gate/g, '硬约束'],
  [/maxWidthM/g, '允许宽度'],
  [/maxLengthM/g, '允许长度'],
  [/rule-[A-Za-z0-9_-]+/g, '净距规则'],
  [/role-[A-Za-z0-9_-]+/g, '某工位'],
  [/slot-[A-Za-z0-9_-]+/g, '某候选位置'],
  [/eqp-[A-Za-z0-9_-]+/g, '某设备'],
];

function replaceAllText(text: string, raw: string, label: string): string {
  if (!raw || !text.includes(raw)) return text;
  return text.split(raw).join(label);
}

/**
 * 寻优 / 敏感性 / 高峰拥堵提示与未批准假设说明 → 业务视角中文表述。
 * 依次执行：整句改写 → 内部 id 映射（工位 / 槽位 / 设备中文名）→ 流线编号中文名 → 技术标识兜底清零。
 * 工程视角不调用本函数，直接展示引擎原文。
 */
export function businessWarningText(
  text: string | null | undefined,
  ctx: WarningTextContext = {},
): string {
  if (!text) return text ?? '';
  let out = text;
  for (const [pattern, replacement] of WARNING_PHRASE_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  out = out.replace(/authorityStatus=([A-Za-z_]+)/g, (_match, status: string) => {
    return `审批状态：${AUTHORITY_LABEL[status] ?? '未登记'}`;
  });
  const idMaps: Array<[Record<string, string> | null | undefined, (name: string) => string]> = [
    [ctx.roleNameById, (name) => `「${name}」`],
    [ctx.slotLabelById, (label) => label],
    [ctx.equipmentNameById, (name) => `「${name}」`],
  ];
  for (const [map, wrap] of idMaps) {
    const entries = Object.entries(map ?? {}).sort((a, b) => b[0].length - a[0].length);
    for (const [id, name] of entries) {
      out = replaceAllText(out, id, wrap(name));
    }
  }
  if (ctx.flows && ctx.flows.length > 0) {
    out = businessText(out, { flows: ctx.flows });
  }
  for (const [pattern, replacement] of TECH_TOKEN_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

/** 提示列表折叠摘要：区分「静态排除的槽位组合」与「其他提示」 */
export function warningsSummaryText(warnings: readonly string[]): string {
  const total = warnings.length;
  const excluded = warnings.filter((item) => item.startsWith('静态排除：')).length;
  if (total === 0) return '无提示';
  if (excluded === 0) return `本次推演共 ${total} 条提示（查看明细）`;
  if (excluded === total) {
    return `已自动排除 ${excluded} 项不满足尺寸、能力或安全净距要求的槽位组合（查看明细）`;
  }
  return `已自动排除 ${excluded} 项不满足尺寸、能力或安全净距要求的槽位组合，另有 ${total - excluded} 条其他提示（查看明细）`;
}

// ---------------------------------------------------------------------------
// 阶段 4A-2 收尾：CDM_UNS 预检汇总计数回退 + 映射覆盖率集合名中文化。
// 全部为纯函数，便于 vitest 直接覆盖；未登记的集合名保持原样，绝不静默丢弃。
// ---------------------------------------------------------------------------

/** CDM_UNS 覆盖率集合名（= anchors 集合键）→ 中文业务名 */
export const COVERAGE_COLLECTION_LABEL: Record<string, string> = {
  manufacturingRoles: '工位与区域',
  physicalAssets: '物理资产',
  bopRoutes: '工艺路线',
  operationDefinitions: '工序定义',
  materialDefinitions: '物料定义',
  handlingEquipmentProfiles: '搬运设备',
  materialFlowSpecs: '物料流线',
  spatialConstraintRules: '空间约束规则',
  zoneObservations: '区域观测记录',
  evaluatorProfiles: '评估人员/岗位画像',
  canonicalRelations: '标准关系',
};

/**
 * 映射覆盖率集合名 → 展示文案。
 * 业务视角只给中文业务名；工程视角附英文原名，便于与上游快照逐项核对。
 * 未登记的集合名（如上游未识别集合）保持原样，绝不静默丢弃。
 */
export function coverageCollectionText(key: string, engineering = false): string {
  const label = COVERAGE_COLLECTION_LABEL[key];
  if (!label) return key;
  return engineering ? `${label}（${key}）` : label;
}

export interface ImportPreviewCounts {
  roleCount: number;
  materialCount: number;
  equipmentCount: number;
  flowCount: number;
  ruleCount: number;
}

/**
 * 预检汇总 5 项计数：
 * - Excel 台账导入由 `summary` 给出（`roleCount` 等）；
 * - CDM_UNS 快照的 `summary` 不含这 5 项计数（后端只给 `coverageReport`），回退读
 *   `coverage.mappedCounts` 对应集合；两者皆缺时兜底 0。
 */
export function importPreviewCounts(
  summary: ImportSummary | null | undefined,
  coverage: CoverageReport | null | undefined,
): ImportPreviewCounts {
  const mapped = coverage?.mappedCounts ?? {};
  return {
    roleCount: summary?.roleCount ?? mapped.manufacturingRoles ?? 0,
    materialCount: summary?.materialCount ?? mapped.materialDefinitions ?? 0,
    equipmentCount: summary?.equipmentCount ?? mapped.handlingEquipmentProfiles ?? 0,
    flowCount: summary?.flowCount ?? mapped.materialFlowSpecs ?? 0,
    ruleCount: summary?.ruleCount ?? mapped.spatialConstraintRules ?? 0,
  };
}

// ---------------------------------------------------------------------------
// 第三方审计 P2-03：CDM_UNS 预检字段中文化（业务视角不直出英文点分代码键）。
// 工程视角附原始字段路径，便于与上游快照逐项核对。
// ---------------------------------------------------------------------------

/** CDM_UNS 上游集合名 → 中文业务名（未识别集合回退中文统称，不直出英文键） */
export const CDM_COLLECTION_LABEL: Record<string, string> = {
  equipment: '设备',
  workUnits: '工作单元',
  workCenters: '工作中心',
  locations: '位置',
  materials: '物料',
  products: '产品',
  materialHandlingEquipment: '搬运设备',
  transporters: '运输工具',
  bopRoutes: '工艺路线',
  routings: '工艺路线',
  operations: '工序',
  materialFlows: '物料流线',
  fromToTrips: '起止频次流线',
  constraints: '约束规则',
  safetyRules: '安全规则',
  materialFlowSpecs: '物料流线',
  snapshot: '快照元数据',
};

/** CDM_UNS 字段路径片段 → 中文业务名 */
const CDM_FIELD_SEGMENT_LABEL: Record<string, string> = {
  ...CDM_COLLECTION_LABEL,
  spaceClass: '区域类别',
  hierarchyScope: '层级',
  enterprise: '企业',
  site: '厂区',
  area: '区域',
  workCenter: '工作中心',
  workUnit: '工作单元',
  footprint: '占地',
  widthM: '宽度',
  lengthM: '长度',
  heightM: '高度',
  assetSerialNumber: '资产序列号',
  assetClass: '资产类别',
  calibrationStatus: '校准状态',
  materialClass: '物料类别',
  plannedVolumePerPeriod: '周期计划产量',
  periodUnit: '周期单位',
  transportMode: '搬运方式',
  effectivenessFactor: '效率系数',
  costModel: '成本模型',
  requiredRoleCapabilities: '所需工位能力',
  productCode: '产品编码',
  flowFactor: '流量系数',
  equipmentProfileRef: '搬运设备引用',
  evaluatorRef: '评估者引用',
  ruleCategory: '规则类别',
  severity: '严重度',
  distanceBasis: '距离口径',
  minDistanceM: '最小净距',
  businessExplanation: '业务说明',
  trigger: '触发原因',
  systemAction: '系统处置',
  shopfloorHandling: '车间处理',
  floorWidthM: '厂房宽度',
  floorLengthM: '厂房长度',
};

/** 完整路径覆盖（需要合并表述的口径） */
const CDM_FIELD_PATH_LABEL: Record<string, string> = {
  'equipment.heightM': '设备高度',
  'materialFlowSpecs.flowFactor': '流线流量系数',
  'materialFlows.flowFactor': '流线流量系数',
  'fromToTrips.flowFactor': '起止频次流量系数',
};

function cdmFieldFallback(path: string): string {
  const segments = path.split('.').filter(Boolean);
  if (segments.length === 0) return '未登记字段';
  const parts: string[] = [];
  for (let index = 0; index < segments.length; index += 1) {
    const segment = segments[index];
    if (segment === 'hierarchyScope' && index + 1 < segments.length) {
      const scope = CDM_FIELD_SEGMENT_LABEL[segments[index + 1]];
      if (!scope) return '未登记字段';
      const prefix = parts.join('');
      parts.length = 0;
      parts.push(`${prefix}层级（${scope}）`);
      index += 1;
      continue;
    }
    const label = CDM_FIELD_SEGMENT_LABEL[segment];
    if (!label) return '未登记字段';
    parts.push(label);
  }
  return segments.length === 2 ? parts.join('') : parts.join(' · ');
}

/**
 * CDM_UNS 字段路径 → 展示文案。
 * 业务视角给中文业务表述（含未知路径的中文回退，绝不直出英文点分代码键）；
 * 工程视角附原始路径，便于与上游快照逐项核对。
 */
export function cdmFieldText(path: string, engineering = false): string {
  const label = CDM_FIELD_PATH_LABEL[path] ?? cdmFieldFallback(path);
  return engineering ? `${label}（${path}）` : label;
}

/** CDM_UNS 集合名 → 展示文案（未识别集合回退中文统称） */
export function cdmCollectionText(name: string, engineering = false): string {
  const label = CDM_COLLECTION_LABEL[name] ?? '未识别集合';
  return engineering ? `${label}（${name}）` : label;
}

