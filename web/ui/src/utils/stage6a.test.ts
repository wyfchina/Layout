/**
 * 阶段 6A-2 纯函数单测：参数区间校验、成本可比性文案、偏差分类与可信度、
 * Simio 校验状态 / 拥堵校准对比 / 动态绩效格式化、业务视角脱敏零泄漏。
 */

import { describe, expect, it } from 'vitest';

import type {
  ActualCompareDistance,
  ActualDeviationRow,
  Layout2D,
  SimioCongestionBrief,
  SimioDynamicMetrics,
} from '../api/types';
import {
  ACTUAL_FILE_LIMITS,
  CONGESTION_CALIBRATED_TEXT,
  CONGESTION_STALE_HINT,
  CONGESTION_STALE_TEXT,
  CONGESTION_UNAPPROVED_TEXT,
  COVERED_DISTANCE_LABEL,
  DEVIATION_THRESHOLD_LIMITS,
  EMPTY_RETURN_PRESETS,
  LOAD_FACTOR_PRESETS,
  OPEX_NOT_COMPARABLE_TEXT,
  PARTIAL_SAMPLE_BADGE_TEXT,
  READONLY_COMMIT_HINT,
  SIMIO_FRESH_TEXT,
  SIMIO_STALE_TEXT,
  STAGE6A_TECH_TOKENS,
  TRUST_LEVEL_LABEL,
  TRUST_LEVEL_ORDER,
  annualOpexDeltaText,
  buildRealisticRequest,
  calibrationSourceText,
  canCommitSimio,
  congestionCompareRows,
  congestionSimioBadge,
  coveredCompareText,
  defaultRealisticParams,
  deviationCategoryLabel,
  deviationTone,
  distanceDualView,
  distanceText,
  filterDeviations,
  fleetDeltaText,
  fleetDeltaTone,
  fullPlanDistanceText,
  hoursText,
  leadTimeText,
  maxQueueLength,
  maxVehicleWaitPct,
  opexComparableText,
  opexText,
  parseDeviationThreshold,
  parseRatioOverrides,
  pctText,
  ratioText,
  simioIssueBusinessText,
  simioIssueLabel,
  simioIssueTechText,
  simioStatusText,
  simioStatusTone,
  simioValidationState,
  simioWarningBusinessText,
  stage6aBusinessText,
  throughputText,
  tripsText,
  trustLevelLabel,
  trustShareText,
  trustTone,
  trustTripsText,
  validateActualFile,
  validateRealisticParams,
  validateSimioFile,
  wipText,
} from './stage6a';

/** 平面夹具：1 条带中文标签、1 条靠端点标签、1 条无任何标签的通道段 */
const LAYOUT: Layout2D = {
  viewDomain: 'layout_2d',
  schemaVersion: '1.0',
  coordinateSystem: {
    unit: 'm',
    handedness: 'right',
    rotationPositive: 'ccw',
    originLabel: '厂房西南角',
  },
  floorBoundary: [
    { x: 0, y: 0 },
    { x: 40, y: 0 },
    { x: 40, y: 24 },
    { x: 0, y: 24 },
  ],
  obstacles: [],
  placements: [],
  aisleGraph: {
    nodes: [
      { nodeId: 'n-1', label: '西侧入口', x: 0, y: 12 },
      { nodeId: 'n-2', label: '东侧入口', x: 40, y: 12 },
      { nodeId: 'n-3', x: 10, y: 4 },
      { nodeId: 'n-4', x: 30, y: 4 },
    ],
    edges: [
      {
        edgeId: 'e-aisle-01',
        label: '主通道',
        fromNodeId: 'n-1',
        toNodeId: 'n-2',
        lengthM: 40,
        widthM: 3,
        allowedModes: ['forklift'],
        oneWay: false,
        costMultiplier: 1,
      },
      {
        edgeId: 'e-aisle-02',
        fromNodeId: 'n-1',
        toNodeId: 'n-2',
        lengthM: 40,
        widthM: 1.8,
        allowedModes: ['manual_cart'],
        oneWay: false,
        costMultiplier: 1,
      },
      {
        edgeId: 'e-aisle-03',
        fromNodeId: 'n-3',
        toNodeId: 'n-4',
        lengthM: 20,
        widthM: 1.2,
        allowedModes: ['pedestrian'],
        oneWay: false,
        costMultiplier: 1,
      },
    ],
  },
};

const MASK_CTX = {
  layout: LAYOUT,
  roleNameById: { 'role-01': '原料库', 'role-02': '机加工' },
  equipmentNameById: { 'eqp-forklift-09': '平衡重叉车' },
  flows: [{ flowId: 'flow-pr-01', displayName: '原料入库' }],
};

function deviationRow(over: Partial<ActualDeviationRow>): ActualDeviationRow {
  return {
    fromRoleId: 'role-01',
    toRoleId: 'role-02',
    fromRoleName: '原料库',
    toRoleName: '机加工',
    plannedTrips: 40,
    actualTrips: 40,
    deltaTrips: 0,
    deltaPct: 0,
    category: 'MATCHED',
    categoryLabel: '基本一致',
    checkHint: '',
    isSuspectedRework: false,
    equipmentId: null,
    distanceM: null,
    ...over,
  };
}

describe('一、真实搬运双口径核算：参数区间与表单校验', () => {
  it('缺省参数合法，且缺省值对齐实测锚点（装载率 75%、空车回程 50%、空驶倍率 1.0）', () => {
    const params = defaultRealisticParams();
    expect(params.loadFactor).toBe(0.75);
    expect(params.emptyReturnRatio).toBe(0.5);
    expect(params.emptySpeedMultiplier).toBe(1.0);
    expect(params.ceilTrips).toBe(true);
    expect(params.applyLoadFactorToFromTo).toBe(false);
    expect(validateRealisticParams(params)).toBeNull();
  });

  it('装载率必须落在 (0, 1]：0 与负数被拒、1 与 0.75 通过', () => {
    const base = defaultRealisticParams();
    expect(validateRealisticParams({ ...base, loadFactor: 0 })).toContain('装载率');
    expect(validateRealisticParams({ ...base, loadFactor: -0.1 })).toContain('装载率');
    expect(validateRealisticParams({ ...base, loadFactor: 1.01 })).toContain('装载率');
    expect(validateRealisticParams({ ...base, loadFactor: Number.NaN })).toContain('装载率');
    expect(validateRealisticParams({ ...base, loadFactor: 1 })).toBeNull();
    expect(validateRealisticParams({ ...base, loadFactor: 0.75 })).toBeNull();
  });

  it('空车回程比例必须落在 [0, 1]：0 与 1 通过，越界被拒', () => {
    const base = defaultRealisticParams();
    expect(validateRealisticParams({ ...base, emptyReturnRatio: 0 })).toBeNull();
    expect(validateRealisticParams({ ...base, emptyReturnRatio: 1 })).toBeNull();
    expect(validateRealisticParams({ ...base, emptyReturnRatio: -0.01 })).toContain('空车回程比例');
    expect(validateRealisticParams({ ...base, emptyReturnRatio: 1.01 })).toContain('空车回程比例');
  });

  it('空驶速度倍率必须落在 [0.5, 2.0]', () => {
    const base = defaultRealisticParams();
    expect(validateRealisticParams({ ...base, emptySpeedMultiplier: 0.5 })).toBeNull();
    expect(validateRealisticParams({ ...base, emptySpeedMultiplier: 2.0 })).toBeNull();
    expect(validateRealisticParams({ ...base, emptySpeedMultiplier: 0.49 })).toContain('空驶速度倍率');
    expect(validateRealisticParams({ ...base, emptySpeedMultiplier: 2.01 })).toContain('空驶速度倍率');
  });

  it('分设备覆写越界时给设备中文名；未登记名称时给中文泛称，均不露内部编号', () => {
    const params = {
      ...defaultRealisticParams(),
      loadFactorByEquipment: { 'eqp-forklift-09': 1.5 },
    };
    const named = validateRealisticParams(params, { 'eqp-forklift-09': '平衡重叉车' });
    expect(named).toContain('平衡重叉车');
    expect(named).not.toContain('eqp-');
    expect(validateRealisticParams(params)).toContain('某设备');
    expect(
      validateRealisticParams(
        { ...defaultRealisticParams(), emptyReturnRatioByEquipment: { 'eqp-agv-77': 2 } },
        null,
      ),
    ).toContain('某设备');
  });

  it('分设备覆写解析：空串跳过、非数字与越界返回中文错误', () => {
    expect(parseRatioOverrides({}, '装载率', { min: 0, max: 1, exclusiveMin: true })).toEqual({
      values: {},
      error: null,
    });
    expect(
      parseRatioOverrides(
        { 'eqp-forklift-09': '', 'eqp-agv-77': '  ' },
        '装载率',
        { min: 0, max: 1, exclusiveMin: true },
      ),
    ).toEqual({ values: {}, error: null });
    const parsed = parseRatioOverrides(
      { 'eqp-forklift-09': '0.6', 'eqp-agv-77': '1' },
      '装载率',
      { min: 0, max: 1, exclusiveMin: true },
    );
    expect(parsed.error).toBeNull();
    expect(parsed.values).toEqual({ 'eqp-forklift-09': 0.6, 'eqp-agv-77': 1 });
    const notNumber = parseRatioOverrides(
      { 'eqp-forklift-09': 'abc' },
      '装载率',
      { min: 0, max: 1, exclusiveMin: true },
      { 'eqp-forklift-09': '平衡重叉车' },
    );
    expect(notNumber.error).toContain('平衡重叉车');
    expect(notNumber.error).toContain('不是数字');
    const outOfRange = parseRatioOverrides(
      { 'eqp-forklift-09': '0' },
      '装载率',
      { min: 0, max: 1, exclusiveMin: true },
      { 'eqp-forklift-09': '平衡重叉车' },
    );
    expect(outOfRange.error).toContain('大于 0');
  });

  it('请求装配：无覆写时不下发分设备字段（后端 extra="forbid"）', () => {
    const body = buildRealisticRequest(defaultRealisticParams());
    expect(body).toEqual({
      loadFactor: 0.75,
      ceilTrips: true,
      applyLoadFactorToFromTo: false,
      emptyReturnRatio: 0.5,
      emptySpeedMultiplier: 1.0,
    });
    expect(body.loadFactorByEquipment).toBeUndefined();
    expect(body.emptyReturnRatioByEquipment).toBeUndefined();
  });

  it('请求装配：有覆写时逐位下发，且不夹带未登记字段', () => {
    const body = buildRealisticRequest({
      ...defaultRealisticParams(),
      loadFactor: 0.8,
      ceilTrips: false,
      applyLoadFactorToFromTo: true,
      emptyReturnRatio: 0.25,
      emptySpeedMultiplier: 1.1,
      loadFactorByEquipment: { 'eqp-forklift-09': 0.9 },
      emptyReturnRatioByEquipment: { 'eqp-forklift-09': 0.4 },
    });
    expect(body).toEqual({
      loadFactor: 0.8,
      ceilTrips: false,
      applyLoadFactorToFromTo: true,
      emptyReturnRatio: 0.25,
      emptySpeedMultiplier: 1.1,
      loadFactorByEquipment: { 'eqp-forklift-09': 0.9 },
      emptyReturnRatioByEquipment: { 'eqp-forklift-09': 0.4 },
    });
  });

  it('预设与量纲文案', () => {
    expect(LOAD_FACTOR_PRESETS.map((item) => item.label)).toEqual(['100% 满载基准', '75% 常规装载']);
    expect(EMPTY_RETURN_PRESETS.map((item) => item.value)).toEqual([0, 0.5, 1]);
    expect(ratioText(0.75)).toBe('75%');
    expect(ratioText(0.8, 1)).toBe('80.0%');
    expect(ratioText(null)).toBe('—');
    expect(distanceText(12319.5)).toBe('12,319.5 m');
    expect(hoursText(12.345)).toBe('12.35 小时');
    expect(tripsText(126.5)).toBe('126.5 车次');
    expect(opexText(150661.868687)).toBe('150,662 元/年');
  });
});

describe('二、双口径汇总：成本可比性与需求台数跳变', () => {
  it('不可比时只给中文提示，绝不给数字', () => {
    expect(OPEX_NOT_COMPARABLE_TEXT).toBe('不构成完整成本对比（存在不可达路线）');
    expect(opexComparableText({ opexComparable: false })).toBe(OPEX_NOT_COMPARABLE_TEXT);
    expect(opexComparableText({ opexComparable: true })).toBeNull();
    expect(opexComparableText(null)).toBeNull();
    expect(annualOpexDeltaText({ opexComparable: false, annualOpexDelta: null })).toBe(
      OPEX_NOT_COMPARABLE_TEXT,
    );
    // 后端即使带数字，前端也不展示不可比成本差
    expect(annualOpexDeltaText({ opexComparable: false, annualOpexDelta: 12345 })).toBe(
      OPEX_NOT_COMPARABLE_TEXT,
    );
  });

  it('可比时给带符号年化金额（对齐实测 +47,457 元/年）', () => {
    expect(annualOpexDeltaText({ opexComparable: true, annualOpexDelta: 47457.007576 })).toBe(
      '+47,457 元/年',
    );
    expect(annualOpexDeltaText({ opexComparable: true, annualOpexDelta: -1200 })).toBe('-1,200 元/年');
    expect(annualOpexDeltaText({ opexComparable: true, annualOpexDelta: 0 })).toBe('0 元/年');
  });

  it('需求台数跳变：增加预警、减少正向、持平中性，缺失显示破折号', () => {
    expect(fleetDeltaText(2)).toBe('+2 台');
    expect(fleetDeltaText(-1)).toBe('-1 台');
    expect(fleetDeltaText(0)).toBe('±0 台');
    expect(fleetDeltaText(null)).toBe('—');
    expect(fleetDeltaTone(2)).toBe('warn');
    expect(fleetDeltaTone(-1)).toBe('ok');
    expect(fleetDeltaTone(0)).toBe('muted');
    expect(fleetDeltaTone(null)).toBe('muted');
  });
});

describe('三、计划实际偏差诊断：文件、阈值、分类与可信度', () => {
  it('台账文件校验：扩展名与 5 MB 上限', () => {
    expect(validateActualFile(null)).toContain('请先选择');
    expect(validateActualFile({ name: '台账.txt', size: 10 })).toContain('.xlsx / .csv / .json');
    expect(validateActualFile({ name: '台账.XLSX', size: 10 })).toBeNull();
    expect(validateActualFile({ name: '台账.csv', size: ACTUAL_FILE_LIMITS.maxBytes })).toBeNull();
    expect(validateActualFile({ name: '台账.json', size: ACTUAL_FILE_LIMITS.maxBytes + 1 })).toContain('5 MB');
  });

  it('Simio 回传文件校验：仅 .json', () => {
    expect(validateSimioFile(null)).toContain('请先选择');
    expect(validateSimioFile({ name: '回传.xlsx', size: 10 })).toContain('.json');
    expect(validateSimioFile({ name: '回传.json', size: 10 })).toBeNull();
  });

  it('偏差阈值：空串回退 25%，区间 1–200%', () => {
    expect(parseDeviationThreshold('')).toEqual({ value: 25, error: null });
    expect(parseDeviationThreshold('  ')).toEqual({ value: DEVIATION_THRESHOLD_LIMITS.default, error: null });
    expect(parseDeviationThreshold('30')).toEqual({ value: 30, error: null });
    expect(parseDeviationThreshold('1').error).toBeNull();
    expect(parseDeviationThreshold('200').error).toBeNull();
    expect(parseDeviationThreshold('0.5').error).toContain('1%–200%');
    expect(parseDeviationThreshold('201').error).toContain('1%–200%');
    expect(parseDeviationThreshold('abc').error).toContain('必须是数字');
  });

  it('偏差分类工程码 → 中文标签', () => {
    expect(deviationCategoryLabel(deviationRow({ category: 'UNPLANNED_ROUTE' }))).toBe('计划外路线');
    expect(deviationCategoryLabel(deviationRow({ category: 'SURGE_OVER_PLAN' }))).toBe('超计划搬运');
    expect(deviationCategoryLabel(deviationRow({ category: 'UNDER_PLAN' }))).toBe('低于计划');
    expect(deviationCategoryLabel(deviationRow({ category: 'MATCHED' }))).toBe('基本一致');
  });

  it('疑似返工/逆流优先于分类标签', () => {
    expect(
      deviationCategoryLabel(
        deviationRow({ category: 'UNPLANNED_ROUTE', categoryLabel: '计划外路线', isSuspectedRework: true }),
      ),
    ).toBe('疑似返工/逆流');
  });

  it('未登记分类给中文兜底，业务视角不露英文枚举', () => {
    expect(
      deviationCategoryLabel(deviationRow({ category: 'WEIRD_CODE', categoryLabel: '' })),
    ).toBe('未登记分类');
  });

  it('偏差徽标等级：计划外与返工阻断级、超计划与低于计划预警、一致正向', () => {
    expect(deviationTone(deviationRow({ category: 'UNPLANNED_ROUTE' }))).toBe('bad');
    expect(deviationTone(deviationRow({ category: 'SURGE_OVER_PLAN' }))).toBe('warn');
    expect(deviationTone(deviationRow({ category: 'UNDER_PLAN' }))).toBe('warn');
    expect(deviationTone(deviationRow({ category: 'MATCHED' }))).toBe('ok');
    expect(
      deviationTone(deviationRow({ category: 'SURGE_OVER_PLAN', isSuspectedRework: true })),
    ).toBe('bad');
    expect(deviationTone(deviationRow({ category: 'WEIRD_CODE' }))).toBe('muted');
  });

  it('偏差筛选：全部 / 仅看异常 / 疑似返工', () => {
    const rows = [
      deviationRow({ category: 'MATCHED' }),
      deviationRow({ category: 'SURGE_OVER_PLAN' }),
      deviationRow({ category: 'UNPLANNED_ROUTE', isSuspectedRework: true }),
      deviationRow({ category: 'UNDER_PLAN' }),
    ];
    expect(filterDeviations(rows, 'all')).toHaveLength(4);
    expect(filterDeviations(rows, 'abnormal').map((row) => row.category)).toEqual([
      'SURGE_OVER_PLAN',
      'UNPLANNED_ROUTE',
      'UNDER_PLAN',
    ]);
    expect(filterDeviations(rows, 'rework')).toHaveLength(1);
    expect(filterDeviations(null, 'rework')).toEqual([]);
  });

  it('可信度 5 级顺序与中文标签', () => {
    expect(TRUST_LEVEL_ORDER).toEqual([
      'wms_task',
      'rtls_track',
      'mes_completion',
      'field_survey',
      'manual_estimate',
    ]);
    for (const level of TRUST_LEVEL_ORDER) {
      expect(trustLevelLabel({ level, label: '后端标签' })).toBe(TRUST_LEVEL_LABEL[level]);
    }
    expect(TRUST_LEVEL_LABEL.wms_task).toBe('实际业务记录');
    expect(TRUST_LEVEL_LABEL.manual_estimate).toBe('待确认估算');
  });

  it('可信度占比与车次格式化', () => {
    expect(trustShareText({ tripSharePct: 33.333 })).toBe('33.3%');
    expect(trustShareText({ tripSharePct: 0 })).toBe('0.0%');
    expect(trustTripsText({ tripTotal: 126.5 })).toBe('126.5 车次');
  });

  it('可信度色调与未登记兜底', () => {
    expect(trustTone('wms_task')).toBe('ok');
    expect(trustTone('rtls_track')).toBe('ok');
    expect(trustTone('mes_completion')).toBe('warn');
    expect(trustTone('field_survey')).toBe('warn');
    expect(trustTone('manual_estimate')).toBe('bad');
    expect(trustTone(null)).toBe('muted');
    expect(trustLevelLabel({ level: 'unknown', label: '' })).toBe('未登记来源');
  });
});

describe('四、Simio 双向桥：校验状态、写回门禁、拥堵校准对比与动态绩效', () => {
  it('校验状态文案', () => {
    const ok = simioValidationState(true, 0);
    expect(ok.tone).toBe('ok');
    expect(ok.title).toBe('校验通过');
    const bad = simioValidationState(false, 2);
    expect(bad.tone).toBe('bad');
    expect(bad.title).toBe('校验未通过（2 项）');
    expect(bad.detail).toContain('未改动');
  });

  it('写回门禁：仅校验通过且可写草稿时可确认写回', () => {
    expect(canCommitSimio({ valid: true, isReadOnly: false })).toBe(true);
    expect(canCommitSimio({ valid: true, isReadOnly: true })).toBe(false);
    expect(canCommitSimio({ valid: false, isReadOnly: false })).toBe(false);
    expect(canCommitSimio({ valid: true, isReadOnly: false, busy: true })).toBe(false);
    expect(READONLY_COMMIT_HINT).toBe('只读基准禁止写入仿真校准，请先克隆为草稿');
  });

  it('仿真绩效状态文案与徽标色调', () => {
    expect(SIMIO_STALE_TEXT).toBe('基于旧版布局（待重跑仿真）');
    expect(SIMIO_FRESH_TEXT).toBe('与当前布局一致');
    expect(simioStatusText(true)).toBe(SIMIO_STALE_TEXT);
    expect(simioStatusText(false)).toBe(SIMIO_FRESH_TEXT);
    expect(simioStatusTone(true)).toBe('warn');
    expect(simioStatusTone(false)).toBe('ok');
  });

  it('拥堵校准前后对比：来源由未批准假设变已由仿真校准', () => {
    const before: SimioCongestionBrief = {
      hasDesSim: false,
      isUnapprovedAssumption: true,
      maxRhoPeak: 0.598958,
      redCount: 0,
      amberCount: 1,
      greenCount: 20,
    };
    const after: SimioCongestionBrief = {
      hasDesSim: true,
      isUnapprovedAssumption: false,
      maxRhoPeak: 0.808594,
      redCount: 1,
      amberCount: 2,
      greenCount: 18,
    };
    const rows = congestionCompareRows(before, after);
    expect(rows[0]).toEqual({
      key: 'source',
      label: '参数口径',
      before: '基于未批准假设',
      after: '已由仿真校准',
    });
    expect(rows.find((row) => row.key === 'rho')?.before).toBe('59.9%');
    expect(rows.find((row) => row.key === 'rho')?.after).toBe('80.9%');
    expect(rows.find((row) => row.key === 'red')?.before).toBe('0 段');
    expect(rows.find((row) => row.key === 'red')?.after).toBe('1 段');
    expect(rows.find((row) => row.key === 'amber')?.after).toBe('2 段');
    expect(rows.find((row) => row.key === 'green')?.after).toBe('18 段');
    expect(calibrationSourceText(null)).toBe('—');
  });

  it('校验未通过（after 为 null）时对比列全为破折号', () => {
    const rows = congestionCompareRows(
      {
        hasDesSim: false,
        isUnapprovedAssumption: true,
        maxRhoPeak: 0.5,
        redCount: 0,
        amberCount: 0,
        greenCount: 3,
      },
      null,
    );
    expect(rows.every((row) => row.after === '—')).toBe(true);
  });

  it('动态绩效格式化与跨设备最大值', () => {
    const metrics: SimioDynamicMetrics = {
      dailyThroughput: 1234.5,
      avgWip: 12.5,
      avgLeadTimeHr: 3.46,
      vehicleWaitPctByEquipment: { 'eqp-forklift-09': 12.5, 'eqp-agv-77': 30.25 },
      avgQueueLengthByEdge: { 'e-aisle-01': 0.5, 'e-aisle-02': 1.75 },
    };
    expect(throughputText(metrics.dailyThroughput)).toBe('1,234.5');
    expect(wipText(metrics.avgWip)).toBe('12.5');
    expect(leadTimeText(metrics.avgLeadTimeHr)).toBe('3.46 小时');
    expect(maxVehicleWaitPct(metrics)).toBe(30.25);
    expect(maxQueueLength(metrics)).toBe(1.75);
    expect(pctText(30.25)).toBe('30.3%');
  });

  it('缺失值一律显示破折号，不做前端估算', () => {
    expect(throughputText(null)).toBe('—');
    expect(wipText(undefined)).toBe('—');
    expect(leadTimeText(Number.NaN)).toBe('—');
    expect(pctText(null)).toBe('—');
    expect(maxVehicleWaitPct(null)).toBeNull();
    expect(maxVehicleWaitPct({})).toBeNull();
    expect(maxQueueLength({})).toBeNull();
  });
});

describe('五、业务视角脱敏（默认视角零内部编号 / 英文枚举泄漏）', () => {
  it('通道段编号 → 中文走廊名', () => {
    const masked = stage6aBusinessText(
      '通道段 e-aisle-01 在当前情景通道图中不存在，请重新导出 Simio 包。',
      MASK_CTX,
    );
    expect(masked).toContain('主通道');
    expect(masked).not.toContain('e-aisle-01');
  });

  it('无中文标签的通道段回退端点名或序号；未登记通道段回退泛称', () => {
    expect(stage6aBusinessText('通道段 e-aisle-02 不存在', MASK_CTX)).toContain('西侧入口—东侧入口 走廊段');
    expect(stage6aBusinessText('通道段 e-aisle-03 不存在', MASK_CTX)).toContain('通道段 #3');
    expect(stage6aBusinessText('通道段 e-unknown-99 不存在', MASK_CTX)).toContain('某通道段');
    expect(stage6aBusinessText('通道段 e-aisle-01 不存在', {})).toContain('某通道段');
  });

  it('搬运设备编号 → 中文名；未登记回退泛称', () => {
    expect(stage6aBusinessText('搬运设备 eqp-forklift-09 未在主锚点中登记。', MASK_CTX)).toContain(
      '平衡重叉车',
    );
    expect(stage6aBusinessText('搬运设备 eqp-agv-77 未在主锚点中登记。', MASK_CTX)).toContain('某设备');
  });

  it('流线编号 → 流线中文名；未登记回退泛称', () => {
    expect(stage6aBusinessText('流线 flow-pr-01 的空车回程不可达。', MASK_CTX)).toContain('原料入库');
    expect(stage6aBusinessText('流线 flow-ft-99 的空车回程不可达。', MASK_CTX)).toContain('某流线');
  });

  it('工位编号 → 工位中文名', () => {
    expect(stage6aBusinessText('起点 role-01 未接入走廊', MASK_CTX)).toContain('原料库');
    expect(stage6aBusinessText('起点 role-99 未接入走廊', MASK_CTX)).toContain('某工位');
  });

  it('英文枚举与错误码 → 中文', () => {
    expect(stage6aBusinessText('偏差分类 UNPLANNED_ROUTE', {})).toContain('计划外路线');
    expect(stage6aBusinessText('偏差分类 SURGE_OVER_PLAN', {})).toContain('超计划搬运');
    expect(stage6aBusinessText('偏差分类 UNDER_PLAN', {})).toContain('低于计划');
    expect(stage6aBusinessText('偏差分类 MATCHED', {})).toContain('基本一致');
    expect(stage6aBusinessText('EDGE_NOT_FOUND', {})).toBe('通道段未登记');
    expect(stage6aBusinessText('EQUIPMENT_NOT_FOUND', {})).toBe('搬运设备未登记');
    expect(
      stage6aBusinessText('SOURCE_HASH_MISMATCH：回传绑定的主锚点指纹与当前情景不一致。', {}),
    ).toContain('来源指纹不一致');
    expect(stage6aBusinessText('空车回程不可达（NO_AISLE_ACCESS：起点未接入走廊）', {})).toContain(
      '缺少走廊接入',
    );
  });

  it('Simio 字段名与运行编号 → 中文', () => {
    expect(stage6aBusinessText('回传缺少 desSim 对象，无法组装 views/des_sim.json。', {})).toContain(
      '高峰仿真视图',
    );
    expect(stage6aBusinessText('动态指标 dynamicMetrics/avgWip 必须是非负有限数值。', {})).toContain(
      '平均在制品',
    );
    expect(stage6aBusinessText('台账 runId=simio-20261227-1a2b3c4d5e6f 已写入', {})).toContain(
      '某次仿真',
    );
    expect(stage6aBusinessText('isStale 判定', {})).not.toContain('isStale');
  });

  it('校验问题业务文案只给中文类型 + 脱敏描述，不露 code / path', () => {
    const text = simioIssueBusinessText(
      {
        code: 'EDGE_NOT_FOUND',
        path: 'desSim/aisleCapacities/0/edgeId',
        message: '通道段 e-aisle-01 在当前情景通道图中不存在，请重新导出 Simio 包。',
      },
      MASK_CTX,
    );
    expect(text).toContain('通道段未登记');
    expect(text).toContain('主通道');
    expect(text).not.toContain('EDGE_NOT_FOUND');
    expect(text).not.toContain('e-aisle-01');
    expect(text).not.toContain('desSim');
    expect(simioIssueLabel(null)).toBe('校验问题');
    expect(simioIssueLabel('WEIRD')).toBe('校验问题');
  });

  it('工程视角保留原文', () => {
    expect(
      simioIssueTechText({
        code: 'EDGE_NOT_FOUND',
        path: 'desSim/aisleCapacities/0/edgeId',
        message: '通道段 e-aisle-01 不存在',
      }),
    ).toBe('EDGE_NOT_FOUND · desSim/aisleCapacities/0/edgeId · 通道段 e-aisle-01 不存在');
  });

  it('告警脱敏：业务视角零技术标识泄漏', () => {
    const samples = [
      '回传缺少 desSim 对象，无法组装 views/des_sim.json。',
      '通道段 e-aisle-01 在当前情景通道图中不存在，请重新导出 Simio 包。',
      '搬运设备 eqp-forklift-09 未在主锚点中登记，无法构造 targetRef。',
      'SOURCE_HASH_MISMATCH：回传绑定的平面布局视图指纹与当前情景不一致，仿真结果可能对应旧版本数据。',
      '动态指标 dynamicMetrics/avgWip 必须是非负有限数值。',
      '流线 flow-pr-01 的空车回程不可达（NO_AISLE_ACCESS：起点 role-01 未接入走廊）。',
      '存在不可达路线（重车或空车回程），成本差值不构成完整经济性对比。',
      '台账 simio-20261227-1a2b3c4d5e6f 已写入；isStale 判定已更新。',
    ];
    for (const sample of samples) {
      const masked = simioWarningBusinessText(sample, MASK_CTX);
      for (const token of STAGE6A_TECH_TOKENS) {
        expect(masked).not.toContain(token);
      }
    }
  });

  it('空值与空串保持原语义', () => {
    expect(stage6aBusinessText(null)).toBe('');
    expect(stage6aBusinessText('')).toBe('');
    expect(simioWarningBusinessText(undefined)).toBe('');
  });
});

/* ===========================================================================
 * 阶段 5A–6A 审计整改：P1-01 距离双口径 / P1-02 拥堵页仿真过期徽标
 * ========================================================================= */

/** 单条台账（收货月台→原料货架区 40 趟）实测回执：全计划 6090 m、实际 480 m */
const PARTIAL_DISTANCE: ActualCompareDistance = {
  plannedTotalDistanceM: 6090,
  actualTotalDistanceM: 480,
  distanceDeltaPct: -92.118227,
  fullPlannedTotalDistanceM: 6090,
  coveredPlannedTotalDistanceM: 240,
  fullDistanceDeltaPct: -92.118227,
  coveredDistanceDeltaPct: 100,
  plannedPairCount: 11,
  coveredPlannedPairCount: 1,
  plannedRouteCoveragePct: 9.090909,
  plannedTripsCoveragePct: 7.692308,
  isPartialSample: true,
};

describe('阶段 5A–6A 审计 P1-01：距离双口径视图', () => {
  it('新字段优先：全计划总距与同范围计划总距分别列示', () => {
    const view = distanceDualView(PARTIAL_DISTANCE);
    expect(view).not.toBeNull();
    expect(view?.fullPlannedM).toBe(6090);
    expect(view?.actualM).toBe(480);
    expect(view?.fullDeltaPct).toBe(-92.118227);
    expect(view?.coveredPlannedM).toBe(240);
    expect(view?.coveredDeltaPct).toBe(100);
    expect(view?.routeCoveragePct).toBe(9.090909);
    expect(view?.tripsCoveragePct).toBe(7.692308);
    expect(view?.isPartialSample).toBe(true);
  });

  it('全计划文案绝不把抽样计划距离当作全厂总计划距离', () => {
    const view = distanceDualView(PARTIAL_DISTANCE)!;
    const full = fullPlanDistanceText(view);
    expect(full).toBe('全计划 6,090.0 m vs 实际 480.0 m');
    expect(full).not.toContain('240.0');
    const covered = coveredCompareText(view);
    expect(covered).toContain(COVERED_DISTANCE_LABEL);
    expect(covered).toContain('计划 240.0 m vs 实际 480.0 m');
    expect(covered).toContain('覆盖率 9.09%');
    expect(PARTIAL_SAMPLE_BADGE_TEXT).toBe('部分抽样台账');
  });

  it('全覆盖台账不渲染同范围对比卡', () => {
    const view = distanceDualView({ ...PARTIAL_DISTANCE, isPartialSample: false });
    expect(view?.isPartialSample).toBe(false);
    expect(coveredCompareText(view!)).toBeNull();
  });

  it('旧后端仅给兼容键时回退，且不伪造同范围口径', () => {
    const legacy: Partial<ActualCompareDistance> = {
      plannedTotalDistanceM: 6090,
      actualTotalDistanceM: 480,
      distanceDeltaPct: -92.118227,
    };
    const view = distanceDualView(legacy);
    expect(view?.fullPlannedM).toBe(6090);
    expect(view?.fullDeltaPct).toBe(-92.118227);
    expect(view?.coveredPlannedM).toBeNull();
    expect(view?.isPartialSample).toBe(false);
    expect(coveredCompareText(view!)).toBeNull();
  });

  it('部分抽样但同范围字段缺失时不渲染同范围卡（不做前端估算）', () => {
    const view = distanceDualView({
      plannedTotalDistanceM: 6090,
      actualTotalDistanceM: 480,
      distanceDeltaPct: -92.118227,
      isPartialSample: true,
    });
    expect(coveredCompareText(view!)).toBeNull();
  });

  it('缺关键字段返回 null', () => {
    expect(distanceDualView(null)).toBeNull();
    expect(distanceDualView(undefined)).toBeNull();
    expect(distanceDualView({ plannedTotalDistanceM: 6090 })).toBeNull();
    expect(distanceDualView({ actualTotalDistanceM: 480 })).toBeNull();
  });
});

describe('阶段 5A–6A 审计 P1-02：拥堵页仿真校准徽标', () => {
  it('绑定指纹与当前布局不符一律黄色待重跑，绝不洗白为已校准', () => {
    const badge = congestionSimioBadge({
      hasDesSim: true,
      isUnapprovedAssumption: false,
      simioStale: true,
      simioCalibrationStatus: 'stale',
    });
    expect(badge.tone).toBe('warn');
    expect(badge.text).toBe(CONGESTION_STALE_TEXT);
    expect(badge.hint).toBe(CONGESTION_STALE_HINT);
  });

  it('simioStale 或 simioCalibrationStatus 任一为过期即判定过期', () => {
    expect(
      congestionSimioBadge({
        hasDesSim: true,
        isUnapprovedAssumption: false,
        simioStale: true,
      }).text,
    ).toBe(CONGESTION_STALE_TEXT);
    expect(
      congestionSimioBadge({
        hasDesSim: true,
        isUnapprovedAssumption: false,
        simioCalibrationStatus: 'stale',
      }).text,
    ).toBe(CONGESTION_STALE_TEXT);
  });

  it('仅在有仿真参数、非未批准假设且未过期时显示绿色已校准', () => {
    const badge = congestionSimioBadge({
      hasDesSim: true,
      isUnapprovedAssumption: false,
      simioStale: false,
      simioCalibrationStatus: 'calibrated',
    });
    expect(badge.tone).toBe('ok');
    expect(badge.text).toBe(CONGESTION_CALIBRATED_TEXT);
    expect(badge.hint).toBeNull();
  });

  it('无仿真参数或仍为未批准假设一律黄色基于未批准假设', () => {
    expect(congestionSimioBadge({ hasDesSim: false, isUnapprovedAssumption: false }).text).toBe(
      CONGESTION_UNAPPROVED_TEXT,
    );
    const unapproved = congestionSimioBadge({
      hasDesSim: true,
      isUnapprovedAssumption: true,
      simioStale: false,
      simioCalibrationStatus: 'none',
    });
    expect(unapproved.tone).toBe('warn');
    expect(unapproved.text).toBe(CONGESTION_UNAPPROVED_TEXT);
    expect(unapproved.hint).toBeNull();
  });
});
