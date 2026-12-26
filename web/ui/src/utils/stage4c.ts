/**
 * 阶段 4C-2 前端纯函数：DXF 文件前置校验、图层角色规则建议、中文标签映射、
 * 业务视角脱敏、映射表表单校验与 FormData 组装。
 *
 * 全部为纯函数（便于 vitest 直接覆盖）；业务视角一律隐藏实体 handle、英文错误码枚举与
 * 自动生成的技术标识（obstacleId / nodeId / edgeId），工程视角保留原文供实施与审计核对。
 * CAD 图层名、块名、坐标与米制统计在业务视角直出。
 */

import type {
  DxfArcPolicy,
  DxfIssue,
  DxfLayerMappingEntry,
  DxfLayerRole,
  DxfLayerStat,
  DxfMapping,
  DxfNodeType,
  DxfObstacleType,
  DxfSavedMapping,
  DxfTransportMode,
  DxfUnit,
} from '../api/types';

/* ------------------------------- 文件门禁 ------------------------------- */

/** 上传大小上限（与后端 MAX_DXF_BYTES = 20 MB 一致） */
export const DXF_MAX_BYTES = 20 * 1024 * 1024;

/** .dwg 另存为指引（与后端 DWG_GUIDANCE 口径一致） */
export const DWG_GUIDANCE =
  '请先在 AutoCAD / 浩辰 / 中望中把图纸另存为 DXF 2010 或 DXF 2018（ASCII 文本格式）后再上传。';

/** 文件前置校验：仅 .dxf 且 ≤ 20 MB；返回中文错误或 null */
export function validateDxfFile(file: { name: string; size: number } | null): string | null {
  if (!file) return '请先选择要导入的 .dxf 图纸。';
  const name = file.name ?? '';
  if (/\.dwg$/i.test(name)) return `收到 .dwg 文件（${name}）。${DWG_GUIDANCE}`;
  if (!/\.dxf$/i.test(name)) return `仅支持上传 .dxf 文件，收到：${name || '（无文件名）'}。${DWG_GUIDANCE}`;
  if (file.size > DXF_MAX_BYTES) {
    return `文件 ${(file.size / 1024 / 1024).toFixed(1)} MB 超过 20 MB 上限，请精简图纸后重试。`;
  }
  return null;
}

/* ------------------------------- 中文标签 ------------------------------- */

export const UNIT_LABEL: Record<DxfUnit, string> = {
  mm: '毫米（mm）',
  cm: '厘米（cm）',
  m: '米（m）',
  inch: '英寸（inch）',
};

export function unitLabel(unit: DxfUnit | '' | null | undefined): string {
  if (!unit) return '未选择';
  return UNIT_LABEL[unit] ?? unit;
}

/**
 * 业务视角单位换算文案：`1 个图纸单位 = X 米（单位）`；
 * 比例系数缺失时回退为纯单位说明（工程视角仍可看 summary.unitScaleText 原文）。
 */
export function unitScaleBusinessText(
  scaleFactor: number | null | undefined,
  unit: DxfUnit | '' | null | undefined,
): string {
  if (typeof scaleFactor !== 'number' || !Number.isFinite(scaleFactor)) return unitLabel(unit);
  return `1 个图纸单位 = ${scaleFactor} 米（${unitLabel(unit)}）`;
}

function formatLocalTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('zh-CN', { hour12: false });
}

/**
 * 已保存映射下拉文案（第三方审计 P2-01）：
 * 业务视角只给「已保存映射 #N（图层数 · 本地化时间）」，不直出 dxf_mapping_*.json 文件名；
 * 工程视角附原始文件名与 sha256 短指纹，便于与磁盘文件核对。
 */
export function savedMappingLabel(item: DxfSavedMapping, index: number, engineering = false): string {
  const layers = item.layerCount ?? '—';
  const business = `已保存映射 #${index + 1}（${layers} 图层 · ${formatLocalTime(item.createdAt)}）`;
  if (!engineering) return business;
  const fingerprint = (item.sha256 ?? '').slice(0, 8) || '—';
  return `${business}｜${item.filename} · ${fingerprint}`;
}

export const LAYER_ROLE_LABEL: Record<DxfLayerRole, string> = {
  floor_boundary: '厂房边界',
  obstacle: '建筑障碍',
  aisle: '走廊通道',
  station_hint: '工位候选提示',
  label_hint: '名称标注提示',
  ignore: '忽略',
};

export const LAYER_ROLE_OPTIONS: DxfLayerRole[] = [
  'floor_boundary',
  'obstacle',
  'aisle',
  'station_hint',
  'label_hint',
  'ignore',
];

export function layerRoleLabel(role: DxfLayerRole | '' | null | undefined): string {
  if (!role) return '—';
  return LAYER_ROLE_LABEL[role] ?? role;
}

export const OBSTACLE_TYPE_LABEL: Record<DxfObstacleType, string> = {
  wall: '墙体',
  column: '立柱',
  no_go_zone: '禁行区',
  safety_barrier: '安全护栏',
  cleanroom_wall: '洁净室隔墙',
};

export const OBSTACLE_TYPE_OPTIONS: DxfObstacleType[] = [
  'wall',
  'column',
  'no_go_zone',
  'safety_barrier',
  'cleanroom_wall',
];

export function obstacleTypeLabel(type: DxfObstacleType | '' | null | undefined): string {
  if (!type) return '—';
  return OBSTACLE_TYPE_LABEL[type] ?? type;
}

export const TRANSPORT_MODE_LABEL: Record<DxfTransportMode, string> = {
  manual_cart: '人工推车',
  pallet_jack: '手动液压车',
  forklift: '叉车',
  agv: 'AGV',
  conveyor: '输送线',
  crane: '行车 / 起重',
  pedestrian: '人员步行',
};

export const TRANSPORT_MODE_OPTIONS: DxfTransportMode[] = [
  'manual_cart',
  'pallet_jack',
  'forklift',
  'agv',
  'conveyor',
  'crane',
  'pedestrian',
];

export function transportModeLabel(mode: DxfTransportMode): string {
  return TRANSPORT_MODE_LABEL[mode] ?? mode;
}

export const NODE_TYPE_LABEL: Record<DxfNodeType, string> = {
  intersection: '路口',
  door: '门洞',
  dock_access: '月台口',
  elevator: '货梯口',
  waypoint: '途经点',
};

export const NODE_TYPE_OPTIONS: DxfNodeType[] = [
  'intersection',
  'door',
  'dock_access',
  'elevator',
  'waypoint',
];

export function nodeTypeLabel(type: DxfNodeType | '' | null | undefined): string {
  if (!type) return '—';
  return NODE_TYPE_LABEL[type] ?? type;
}

export const ARC_POLICY_LABEL: Record<DxfArcPolicy, string> = {
  approximate: '折线近似（1 cm 弦高容差）并提示',
  reject: '严格拒绝（含圆弧即报错）',
};

/** #38 / #40 问题码 → 业务视角中文标题（工程视角保留原始 code） */
export const ISSUE_CODE_LABEL: Record<string, string> = {
  UNIT_REQUIRED: '未选择图纸单位',
  UNIT_INVALID: '图纸单位不合法',
  ORIGIN_REQUIRED: '缺少刚体对齐基准点',
  ORIGIN_LABEL_REQUIRED: '缺少原点说明',
  ORIGIN_COORDINATE_INVALID: '基准点坐标不是数字',
  ROTATION_INVALID: '旋转角超出 [-360, 360]',
  SCALE_CHECK_INVALID: '比例尺核验点填写不完整',
  SCALE_CHECK_MISMATCH: '比例尺核验偏差超过 1%',
  ARC_POLICY_INVALID: '圆弧策略不合法',
  MERGE_POLICY_INVALID: '合并策略不合法',
  RENDER_FLAG_INVALID: '底图渲染开关不合法',
  LAYERS_REQUIRED: '映射表没有任何图层',
  LAYER_ENTRY_INVALID: '图层映射条目格式错误',
  LAYER_NAME_REQUIRED: '图层缺少名称',
  ROLE_INVALID: '图层角色不合法',
  LAYER_DUPLICATED: '图层在映射表中重复',
  OBSTACLE_TYPE_REQUIRED: '障碍图层未选择障碍类型',
  BLOCKS_ROUTING_REQUIRED: '障碍图层未指定是否阻断寻路',
  WALL_THICKNESS_INVALID: '单线墙厚必须大于 0',
  AISLE_WIDTH_REQUIRED: '通道图层未填写净宽',
  AISLE_MODES_REQUIRED: '通道图层未选择通行方式',
  AISLE_MODE_INVALID: '通道通行方式不合法',
  AISLE_ONEWAY_REQUIRED: '通道图层未指定是否单向',
  AISLE_COST_REQUIRED: '通道成本系数必须大于 0',
  NODE_TYPE_INVALID: '通道节点类型不合法',
  HEIGHT_LIMIT_INVALID: '通道限高必须大于 0',
  NO_GEOMETRY_PRODUCED: '本次映射不会产生任何几何',
  MAPPING_INVALID: '映射表不是 JSON 对象',
  INSUNITS_UNSPECIFIED: '图纸未指定单位（$INSUNITS）',
  NONZERO_Z_IGNORED: '图纸含非零高程，已忽略',
  SOURCE_HASH_MISMATCH: '复用的映射配置与当前图纸指纹不一致',
  ARC_APPROXIMATED: '圆弧已按折线近似',
  ARC_NOT_SUPPORTED: '圆弧不被支持（严格拒绝策略）',
  CIRCLE_APPROXIMATED: '圆已按多边形近似',
  WALL_OFFSET_APPLIED: '单线墙已按墙厚外扩为面',
  SELF_INTERSECTING_POLYGON: '多边形自相交',
  DEGENERATE_POLYGON: '多边形退化（面积过小）',
  UNCLOSED_OBSTACLE: '障碍轮廓未闭合',
  UNCLOSED_FLOOR_BOUNDARY: '厂房边界未闭合',
  MULTIPLE_FLOOR_BOUNDARY: '存在多个厂房边界',
  BLOCK_NESTING_TOO_DEEP: '块嵌套层数超限',
  MISSING_XREF: '存在缺失的外部参照',
  ID_COLLISION: '自动生成标识与既有标识冲突',
  ID_INVALID: '自动生成标识不合法',
  CONTRACT_VIOLATION: '契约门禁未通过',
  STATION_OUTSIDE_NEW_FLOOR: '既有工位越出新厂房边界',
  STATION_OVERLAPS_NEW_OBSTACLE: '既有工位与新障碍重叠',
  RENDER_EMPTY: '底图渲染结果为空',
  RENDER_ENGINE_UNAVAILABLE: '底图渲染引擎不可用',
  INVALID_FILE: '文件无法解析',
  INVALID_PATH_PARAM: '参数不合法',
  FILE_TOO_LARGE: '文件超过 20 MB 上限',
  ENTITY_LIMIT_EXCEEDED: '模型空间实体数超过 50,000',
  IMPORT_VALIDATION_FAILED: '预检未通过，未执行任何写入',
  SCENARIO_ALREADY_EXISTS: '工作区已存在同名情景',
  DXF_ENGINE_UNAVAILABLE: '本机未安装 DXF 解析依赖',
  EZDXF_NOT_INSTALLED: '本机未安装 DXF 解析依赖',
  WORKSPACE_REQUIRED: '落盘模式缺少工作区目录',
};

export function issueTitle(issue: { code: string }): string {
  return ISSUE_CODE_LABEL[issue.code] ?? '导入提示';
}

export function severityLabel(severity: string): string {
  if (severity === 'error') return '阻断落盘';
  if (severity === 'warning') return '提示（可继续）';
  return '提示';
}

/* ------------------------------- 业务视角脱敏 ------------------------------- */

/** 会在 message 中直出自动生成技术标识（obstacleId / nodeId / edgeId）的问题码 */
const ID_REVEALING_CODES = new Set(['ID_COLLISION', 'ID_INVALID']);

/** 英文错误码枚举（形如 SCALE_CHECK_MISMATCH） */
const CODE_ENUM_RE = /\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/g;
/** 实体 handle（形如 handle=2F3 / 实体 handle 2F3） */
const HANDLE_RE = /（\s*(?:实体\s*)?handle[^）]*）/gi;
const HANDLE_BARE_RE = /\b(?:实体\s*)?handle\s*[=:：]?\s*[0-9A-Fa-f]{1,16}\b/gi;

/** 内部技术标识（既有工位 role-*、候选槽位 slot-*、自动生成 obstacleId / nodeId / edgeId 等） */
const INTERNAL_ID_RE =
  /\b(?:role|slot|node|edge|obstacle|station|flow|rule|anchor|asset|dxf)-[A-Za-z0-9][A-Za-z0-9_-]*\b/g;
/** 自动生成技术 slug（形如 `<图层 slug>-<序号>`），要求至少含一个字母以免误伤纯数字日期 */
const AUTO_SLUG_RE = /\b(?=[a-z0-9_]*[a-z])[a-z0-9]+(?:_[a-z0-9]+)*-\d+\b/g;
/** 图层名安全化后的哈希 slug（形如 l-1a2b3c） */
const HASH_SLUG_RE = /\bl-[0-9a-f]{6}\b/g;

/** 映射表技术字段名 → 业务中文（业务视角问题文案不得直出英文字段名） */
const TECH_FIELD_LABEL: Record<string, string> = {
  wallThicknessM: '墙厚',
  widthM: '净宽',
  heightLimitM: '限高',
  costMultiplier: '成本系数',
  allowedModes: '通行方式',
  blocksRouting: '阻断寻路',
  oneWay: '单向通行',
  nodeType: '节点类型',
  obstacleType: '障碍类型',
  arcPolicy: '圆弧策略',
  mergePolicy: '合并策略',
  renderFloorplanPng: '底图渲染',
  unitScale: '单位换算',
  rotationDeg: '旋转角',
  expectedDistanceM: '期望距离',
  dxfX: '基准点图纸 X',
  dxfY: '基准点图纸 Y',
  dxfX2: '核验点图纸 X',
  dxfY2: '核验点图纸 Y',
  worldX: '基准点世界 X',
  worldY: '基准点世界 Y',
  sourceDxfSha256: '源图纸指纹',
  layout2dViewSha256: '排布视图指纹',
};
const TECH_FIELD_NAMES = Object.keys(TECH_FIELD_LABEL);
const TECH_FIELD_RE = new RegExp(`\\s*\\b(${TECH_FIELD_NAMES.join('|')})\\b(\\s*=\\s*)?`, 'g');
const TECH_FIELD_DETECT_RE = new RegExp(`\\b(${TECH_FIELD_NAMES.join('|')})\\b`, 'g');

/** 去掉英文错误码枚举、实体 handle、内部技术标识与英文字段名（业务视角） */
export function stripTechTokens(text: string): string {
  return text
    .replace(HANDLE_RE, '')
    .replace(HANDLE_BARE_RE, '')
    .replace(CODE_ENUM_RE, '')
    .replace(INTERNAL_ID_RE, '（内部标识已隐藏）')
    .replace(HASH_SLUG_RE, '（内部标识已隐藏）')
    .replace(AUTO_SLUG_RE, '（内部标识已隐藏）')
    .replace(TECH_FIELD_RE, (_match, name: string, eq?: string) =>
      eq ? `${TECH_FIELD_LABEL[name] ?? name} ` : (TECH_FIELD_LABEL[name] ?? name),
    )
    .replace(/「\s*」/g, '「（未标注图层）」')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

/**
 * 业务视角问题文案：中文标题 + 脱敏说明。
 * - 隐藏实体 handle、英文错误码枚举；
 * - 对 ID_COLLISION / ID_INVALID 额外隐藏「自动生成的技术标识」（形如 `<图层 slug>-<序号>`）；
 * - CAD 图层名、块名、坐标与米制统计一律直出。
 */
export function businessIssueText(issue: DxfIssue): string {
  if (ID_REVEALING_CODES.has(issue.code)) {
    return stripTechTokens(issue.message).replace(/「[^」]*」/g, '「（自动生成标识已隐藏）」');
  }
  return stripTechTokens(issue.message);
}

/** 工程视角原文（实施与审计核对用） */
export function engineeringIssueText(issue: DxfIssue): string {
  const parts = [issue.code];
  if (issue.layer) parts.push(`layer=${issue.layer}`);
  if (issue.handle) parts.push(`handle=${issue.handle}`);
  if (issue.column) parts.push(`column=${issue.column}`);
  return `${parts.join(' · ')}｜${issue.message}`;
}

/**
 * 技术痕迹探测（单测与 1440×900 实测共用）：
 * 返回命中的英文错误码枚举 / handle / 自动生成标识片段，供「业务视角 0 技术码泄漏」断言。
 */
export function findTechLeaks(text: string): string[] {
  const leaks: string[] = [];
  leaks.push(...(text.match(CODE_ENUM_RE) ?? []));
  if (/\bhandle\b/i.test(text)) leaks.push('handle');
  leaks.push(...(text.match(INTERNAL_ID_RE) ?? []));
  leaks.push(...(text.match(HASH_SLUG_RE) ?? []));
  leaks.push(...(text.match(AUTO_SLUG_RE) ?? []));
  leaks.push(...(text.match(TECH_FIELD_DETECT_RE) ?? []));
  leaks.push(...(text.match(/「[^」]*-\d+[^」]*」/g) ?? []));
  if (/「\s*」/.test(text)) leaks.push('「」');
  return leaks;
}

/* ------------------------------- 规则建议 ------------------------------- */

export interface LayerSuggestion {
  role: DxfLayerRole;
  obstacleType?: DxfObstacleType;
  blocksRouting?: boolean;
  widthM?: number;
  reason: string;
}

const ROLE_KEYWORDS: Array<{
  role: DxfLayerRole;
  patterns: RegExp[];
  obstacleType?: DxfObstacleType;
  widthM?: number;
  reason: string;
}> = [
  {
    role: 'floor_boundary',
    patterns: [/bound/i, /边界/, /outline/i, /floor/i, /厂房/, /外框/],
    reason: '图层名含边界关键字',
  },
  {
    role: 'obstacle',
    obstacleType: 'wall',
    patterns: [/wall/i, /墙/],
    reason: '图层名含墙体关键字',
  },
  {
    role: 'obstacle',
    obstacleType: 'column',
    patterns: [/\bcol(?:umn)?\b/i, /柱/],
    reason: '图层名含立柱关键字',
  },
  {
    role: 'aisle',
    patterns: [/aisle/i, /通道/, /走道/, /road/i, /path/i],
    widthM: 2.0,
    reason: '图层名含通道关键字',
  },
  {
    role: 'station_hint',
    patterns: [/station/i, /工位/, /设备/, /\bst\b/i],
    reason: '图层名含工位关键字',
  },
  {
    role: 'label_hint',
    patterns: [/label/i, /text/i, /标注/, /名称/],
    reason: '图层名含标注关键字',
  },
];

/**
 * 图层角色规则建议（**仅建议，必须人工确认**）：
 * 按图层名关键字预填角色与属性；未命中任何关键字一律建议「忽略」，绝不猜测几何语义。
 */
export function suggestLayerRole(layerName: string): LayerSuggestion {
  const name = String(layerName ?? '');
  for (const rule of ROLE_KEYWORDS) {
    if (rule.patterns.some((pattern) => pattern.test(name))) {
      const suggestion: LayerSuggestion = { role: rule.role, reason: rule.reason };
      if (rule.obstacleType) {
        suggestion.obstacleType = rule.obstacleType;
        suggestion.blocksRouting = true;
      }
      if (rule.widthM) suggestion.widthM = rule.widthM;
      return suggestion;
    }
  }
  return { role: 'ignore', reason: '未命中任何关键字，建议忽略（可人工改选）' };
}

/** $INSUNITS 代码 → 可预填的单位（仅建议；未指定或无法映射时返回空串，绝不默认） */
export function insunitsToUnit(code: number | null | undefined): DxfUnit | '' {
  if (code === 1) return 'inch';
  if (code === 4) return 'mm';
  if (code === 5) return 'cm';
  if (code === 6) return 'm';
  return '';
}

/* ------------------------------- 映射表单 ------------------------------- */

export interface DxfMappingRowForm {
  layer: string;
  role: DxfLayerRole;
  obstacleType: DxfObstacleType | '';
  blocksRouting: boolean;
  wallThicknessM: string;
  widthM: string;
  allowedModes: DxfTransportMode[];
  oneWay: boolean;
  costMultiplier: string;
  nodeType: DxfNodeType | '';
  heightLimitM: string;
  /** 规则建议理由（展示用，不提交） */
  suggestionReason: string;
}

export interface DxfMappingForm {
  unit: DxfUnit | '';
  originLabel: string;
  dxfX: string;
  dxfY: string;
  worldX: string;
  worldY: string;
  rotationDeg: string;
  scaleCheckEnabled: boolean;
  dxfX2: string;
  dxfY2: string;
  expectedDistanceM: string;
  rows: DxfMappingRowForm[];
  arcPolicy: DxfArcPolicy;
  renderFloorplanPng: boolean;
  /** 复用 #40 已保存配置时携带的源 DXF 指纹（用于触发 SOURCE_HASH_MISMATCH 人工复核） */
  reusedSourceDxfSha256: string | null;
}

export function emptyMappingForm(): DxfMappingForm {
  return {
    unit: '',
    originLabel: '',
    dxfX: '0',
    dxfY: '0',
    worldX: '0',
    worldY: '0',
    rotationDeg: '0',
    scaleCheckEnabled: false,
    dxfX2: '',
    dxfY2: '',
    expectedDistanceM: '',
    rows: [],
    arcPolicy: 'approximate',
    renderFloorplanPng: false,
    reusedSourceDxfSha256: null,
  };
}

function defaultRow(layer: string, suggestion: LayerSuggestion): DxfMappingRowForm {
  return {
    layer,
    role: suggestion.role,
    obstacleType: suggestion.obstacleType ?? '',
    blocksRouting: suggestion.blocksRouting ?? true,
    wallThicknessM: '',
    widthM: suggestion.widthM ? String(suggestion.widthM) : '',
    allowedModes: [],
    oneWay: false,
    costMultiplier: '1',
    nodeType: '',
    heightLimitM: '',
    suggestionReason: suggestion.reason,
  };
}

/** 按图层清单生成初始表单：全部图层显式列出（未命中的建议「忽略」） */
export function suggestMappingForm(
  layerStats: DxfLayerStat[],
  insunits: number | null | undefined,
): DxfMappingForm {
  const form = emptyMappingForm();
  form.unit = insunitsToUnit(insunits);
  form.rows = layerStats.map((stat) => defaultRow(stat.layer, suggestLayerRole(stat.layer)));
  return form;
}

function isFiniteNumberText(text: string): boolean {
  if (!text.trim()) return false;
  const value = Number(text);
  return Number.isFinite(value);
}

/**
 * 映射表前端校验（与后端 _validate_mapping 同口径，全部为中文提示）：
 * 单位必填、基准点必填、旋转角范围、比例尺核验点完整性、逐图层必填属性、
 * 图层不得重复、至少产生几何或开启底图渲染。
 */
export function validateMappingForm(form: DxfMappingForm): string[] {
  const errors: string[] = [];
  if (!form.unit) {
    errors.push('请选择图纸单位（mm / cm / m / inch）；系统绝不默认单位。');
  }
  if (!form.originLabel.trim()) {
    errors.push('请填写原点说明（例如「厂房西南角柱心」）。');
  }
  const coordinateFields: Array<[keyof DxfMappingForm, string]> = [
    ['dxfX', 'DXF X'],
    ['dxfY', 'DXF Y'],
    ['worldX', '世界 X（米）'],
    ['worldY', '世界 Y（米）'],
  ];
  for (const [key, label] of coordinateFields) {
    if (!isFiniteNumberText(String(form[key]))) {
      errors.push(`基准点 ${label} 必须是数字。`);
    }
  }
  const rotation = form.rotationDeg.trim() === '' ? 0 : Number(form.rotationDeg);
  if (!Number.isFinite(rotation) || rotation < -360 || rotation > 360) {
    errors.push('旋转角必须是 [-360, 360] 内的数字（留空按 0 处理，逆时针为正）。');
  }
  if (form.scaleCheckEnabled) {
    if (
      !isFiniteNumberText(form.dxfX2) ||
      !isFiniteNumberText(form.dxfY2) ||
      !isFiniteNumberText(form.expectedDistanceM)
    ) {
      errors.push('比例尺核验点需同时填写第二个 DXF 坐标与期望距离（米）。');
    } else if (Number(form.expectedDistanceM) <= 0) {
      errors.push('比例尺核验的期望距离必须大于 0。');
    }
  }
  if (form.rows.length === 0) {
    errors.push('映射表没有任何图层，请先在第一步读取图层清单。');
  }

  const seen = new Set<string>();
  for (const row of form.rows) {
    if (seen.has(row.layer)) errors.push(`图层「${row.layer}」在映射表中重复出现。`);
    seen.add(row.layer);
    if (row.role === 'obstacle') {
      if (!row.obstacleType) errors.push(`障碍图层「${row.layer}」必须选择障碍类型。`);
      if (row.wallThicknessM.trim() && !(Number(row.wallThicknessM) > 0)) {
        errors.push(`障碍图层「${row.layer}」的单线墙厚必须大于 0（留空表示按闭合轮廓处理）。`);
      }
    }
    if (row.role === 'aisle') {
      if (!(Number(row.widthM) > 0)) {
        errors.push(`通道图层「${row.layer}」必须填写大于 0 的净宽（米）；净宽只能来自映射表。`);
      }
      if (row.allowedModes.length === 0) {
        errors.push(`通道图层「${row.layer}」至少选择 1 种允许通行方式。`);
      }
      if (!(Number(row.costMultiplier) > 0)) {
        errors.push(`通道图层「${row.layer}」的成本系数必须大于 0。`);
      }
      if (row.heightLimitM.trim() && !(Number(row.heightLimitM) > 0)) {
        errors.push(`通道图层「${row.layer}」的限高必须大于 0（留空表示不限高）。`);
      }
    }
  }

  const producesGeometry = form.rows.some(
    (row) => row.role === 'floor_boundary' || row.role === 'obstacle' || row.role === 'aisle',
  );
  if (!producesGeometry && !form.renderFloorplanPng) {
    errors.push(
      '至少需要一个「厂房边界 / 建筑障碍 / 走廊通道」图层，或开启「同步渲染为精确标尺 PNG 底图」。',
    );
  }
  return errors;
}

function toNumber(text: string): number {
  return Number(text.trim());
}

/** 表单 → #38 映射表 JSON（仅在 validateMappingForm 通过后提交） */
export function toMappingPayload(form: DxfMappingForm): DxfMapping {
  const layers: DxfLayerMappingEntry[] = form.rows.map((row) => {
    const entry: DxfLayerMappingEntry = { layer: row.layer, role: row.role };
    if (row.role === 'obstacle') {
      if (row.obstacleType) entry.obstacleType = row.obstacleType;
      entry.blocksRouting = row.blocksRouting;
      if (row.wallThicknessM.trim()) entry.wallThicknessM = toNumber(row.wallThicknessM);
    }
    if (row.role === 'aisle') {
      entry.widthM = toNumber(row.widthM);
      entry.allowedModes = [...row.allowedModes];
      entry.oneWay = row.oneWay;
      entry.costMultiplier = row.costMultiplier.trim() ? toNumber(row.costMultiplier) : 1;
      if (row.nodeType) entry.nodeType = row.nodeType;
      if (row.heightLimitM.trim()) entry.heightLimitM = toNumber(row.heightLimitM);
    }
    return entry;
  });

  const mapping: DxfMapping = {
    unit: form.unit as DxfUnit,
    origin: {
      label: form.originLabel.trim(),
      dxfX: toNumber(form.dxfX),
      dxfY: toNumber(form.dxfY),
      worldX: toNumber(form.worldX),
      worldY: toNumber(form.worldY),
      rotationDeg: form.rotationDeg.trim() ? toNumber(form.rotationDeg) : 0,
    },
    layers,
    arcPolicy: form.arcPolicy,
    mergePolicy: 'replace_mapped',
    renderFloorplanPng: form.renderFloorplanPng,
  };
  if (form.scaleCheckEnabled) {
    mapping.scaleCheck = {
      dxfX2: toNumber(form.dxfX2),
      dxfY2: toNumber(form.dxfY2),
      expectedDistanceM: toNumber(form.expectedDistanceM),
    };
  }
  return mapping;
}

/** 提交体：复用已保存配置时带 sourceDxfSha256 包装，便于后端做指纹一致性人工复核提示 */
export function toMappingSubmitPayload(form: DxfMappingForm): unknown {
  const mapping = toMappingPayload(form);
  if (form.reusedSourceDxfSha256) {
    return { mapping, sourceDxfSha256: form.reusedSourceDxfSha256 };
  }
  return mapping;
}

export interface ParsedMappingDocument {
  mapping: DxfMapping;
  sourceDxfSha256: string | null;
}

/**
 * 解析本地映射 JSON：既接受 #40 保存过的配置（含 mapping / sourceDxfSha256），
 * 也接受裸映射表。结构不合法时返回中文错误，绝不猜测。
 */
export function parseMappingDocument(
  text: string,
): { ok: true; value: ParsedMappingDocument } | { ok: false; error: string } {
  let doc: unknown;
  try {
    doc = JSON.parse(text);
  } catch {
    return { ok: false, error: '映射配置不是合法的 JSON 文件。' };
  }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
    return { ok: false, error: '映射配置必须是 JSON 对象。' };
  }
  const record = doc as Record<string, unknown>;
  const wrapped =
    record.mapping && typeof record.mapping === 'object' && !Array.isArray(record.mapping);
  const raw = (wrapped ? record.mapping : record) as Record<string, unknown>;
  if (!Array.isArray(raw.layers) || !raw.origin || typeof raw.origin !== 'object') {
    return { ok: false, error: '映射配置缺少 layers 数组或 origin 基准点对象。' };
  }
  const source = typeof record.sourceDxfSha256 === 'string' ? record.sourceDxfSha256 : null;
  return { ok: true, value: { mapping: raw as unknown as DxfMapping, sourceDxfSha256: source } };
}

function rowFromEntry(layer: string, entry: DxfLayerMappingEntry): DxfMappingRowForm {
  return {
    layer,
    role: entry.role,
    obstacleType: entry.obstacleType ?? '',
    blocksRouting: entry.blocksRouting ?? true,
    wallThicknessM: entry.wallThicknessM === undefined ? '' : String(entry.wallThicknessM),
    widthM: entry.widthM === undefined ? '' : String(entry.widthM),
    allowedModes: entry.allowedModes ? [...entry.allowedModes] : [],
    oneWay: entry.oneWay ?? false,
    costMultiplier: entry.costMultiplier === undefined ? '1' : String(entry.costMultiplier),
    nodeType: entry.nodeType ?? '',
    heightLimitM: entry.heightLimitM === undefined ? '' : String(entry.heightLimitM),
    suggestionReason: '来自已保存映射配置',
  };
}

/**
 * 把已保存 / 本地导入的映射配置套到当前图层清单上：
 * - 配置里有、当前图纸没有的图层 → 提示并丢弃；
 * - 当前图纸有、配置里没有的图层 → 显式列入并按「忽略」处理。
 */
export function applySavedMapping(
  form: DxfMappingForm,
  doc: ParsedMappingDocument,
  layerStats: DxfLayerStat[],
): { form: DxfMappingForm; warnings: string[] } {
  const warnings: string[] = [];
  const statLayers = new Set(layerStats.map((stat) => stat.layer));
  const saved = new Map(doc.mapping.layers.map((entry) => [entry.layer, entry]));
  for (const layer of saved.keys()) {
    if (!statLayers.has(layer)) {
      warnings.push(`已保存映射中的图层「${layer}」不在当前图纸中，已忽略。`);
    }
  }
  const rows = layerStats.map((stat) => {
    const entry = saved.get(stat.layer);
    if (!entry) {
      warnings.push(`图层「${stat.layer}」不在已保存映射中，已按忽略处理。`);
      return defaultRow(stat.layer, { role: 'ignore', reason: '不在已保存映射中' });
    }
    return rowFromEntry(stat.layer, entry);
  });

  const origin = doc.mapping.origin;
  const scaleCheck = doc.mapping.scaleCheck;
  return {
    form: {
      ...form,
      unit: doc.mapping.unit ?? form.unit,
      originLabel: origin?.label ?? '',
      dxfX: origin?.dxfX === undefined ? '' : String(origin.dxfX),
      dxfY: origin?.dxfY === undefined ? '' : String(origin.dxfY),
      worldX: origin?.worldX === undefined ? '' : String(origin.worldX),
      worldY: origin?.worldY === undefined ? '' : String(origin.worldY),
      rotationDeg: origin?.rotationDeg === undefined ? '0' : String(origin.rotationDeg),
      scaleCheckEnabled: Boolean(scaleCheck),
      dxfX2: scaleCheck?.dxfX2 === undefined ? '' : String(scaleCheck.dxfX2),
      dxfY2: scaleCheck?.dxfY2 === undefined ? '' : String(scaleCheck.dxfY2),
      expectedDistanceM:
        scaleCheck?.expectedDistanceM === undefined ? '' : String(scaleCheck.expectedDistanceM),
      rows,
      arcPolicy: doc.mapping.arcPolicy ?? 'approximate',
      renderFloorplanPng: Boolean(doc.mapping.renderFloorplanPng),
      reusedSourceDxfSha256: doc.sourceDxfSha256,
    },
    warnings,
  };
}

/* ------------------------------- FormData 组装 ------------------------------- */

export interface DxfImportFormOptions {
  file: File;
  dryRun: boolean;
  /** 映射表对象或已序列化 JSON 字符串；为空则不附带（#38 未传 mapping → 返回图层清单） */
  mapping?: unknown;
  newScenarioId?: string | null;
  scenarioName?: string | null;
}

/**
 * #38 表单组装：file / dryRun / mapping? / newScenarioId? / scenarioName?。
 * mapping 仅在非空时附带（JSON 字符串），未附带时后端只返回图层清单（严格零写盘）。
 */
export function buildDxfImportForm(options: DxfImportFormOptions): FormData {
  const form = new FormData();
  form.append('file', options.file);
  form.append('dryRun', options.dryRun ? 'true' : 'false');
  if (options.mapping !== undefined && options.mapping !== null) {
    const text =
      typeof options.mapping === 'string' ? options.mapping : JSON.stringify(options.mapping);
    if (text.trim()) form.append('mapping', text);
  }
  if (options.newScenarioId) form.append('newScenarioId', options.newScenarioId);
  if (options.scenarioName) form.append('scenarioName', options.scenarioName);
  return form;
}

/* ------------------------------- 展示辅助 ------------------------------- */

/** 图层类型分布 → 中文短句（如「LWPOLYLINE ×12、CIRCLE ×4」） */
export function byTypeText(byType: Record<string, number>): string {
  const entries = Object.entries(byType ?? {}).filter(([, count]) => count > 0);
  if (entries.length === 0) return '—';
  return entries.map(([type, count]) => `${type} ×${count}`).join('、');
}

/** 米制长度格式化（保留 2 位，缺失返回破折号） */
export function metersText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value.toFixed(2)} m`;
}
