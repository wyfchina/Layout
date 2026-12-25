/**
 * 业务视角中文标签与画布语义令牌映射。
 * 色值一律引用 tokens.css 中的 CSS 变量，组件内不写死颜色。
 */

import type { FlowEvaluation, Layout2D } from '../api/types';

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

export function flowMarkerId(flow: FlowEvaluation, isFocus: boolean): string {
  if (isFocus) return 'url(#arrowActive)';
  if (isSubjectiveFlow(flow)) return 'url(#arrowSubj)';
  return flow.transportMode === 'forklift' ? 'url(#arrowForklift)' : 'url(#arrowCart)';
}

/** 通道段净宽快捷切换档位（画布右键菜单与属性栏共用） */
export const QUICK_EDGE_WIDTHS = [1.8, 3.0, 3.5];

export interface BusinessTextContext {
  layout?: Layout2D | null;
  flows?: Array<{ flowId: string; displayName: string }> | null;
}

/** 引擎文案里残留的英文枚举：先去括号整串，再兜底替换单词 */
const ENUM_TEXT_REPLACEMENTS: Array<[string, string]> = [
  ['（UNREACHABLE）', ''],
  ['UNREACHABLE', '路径不可达'],
];

/**
 * 业务视角文案去内部编号与英文枚举（工程视角折叠区仍保留原文）：
 * - 通道节点编号 → 节点中文标签（同时登记「标签 编号」长键，避免出现重复名称）；
 * - 流线编号（含引擎提示里的 `pr-02a` 简写形式）→ 流线中文名称；
 * - `（UNREACHABLE）` 等英文枚举 → 中文或直接去掉。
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
  return out;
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
