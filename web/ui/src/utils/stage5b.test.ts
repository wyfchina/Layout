/**
 * 阶段 5B-2 前端纯函数单测：自动候选槽位参数校验与汇总、求解设置装配、可行域三态中文与悬停格匹配、
 * 预算档位解析、Pareto 坐标映射与格式化、备选走廊表单校验与 #46 同步 422 报错映射。
 */

import { describe, expect, it } from 'vitest';

import type {
  Anchors,
  FeasibilityCell,
  Layout2D,
  SolverOptView,
} from '../api/types';
import {
  axisTicks,
  bestPointWithinBudget,
  budgetSliderMax,
  budgetSummaryText,
  buildGenerateSlotsRequest,
  buildParetoScale,
  buildSolverOptWithSlots,
  canAddCorridor,
  corridorDraftToInput,
  corridorIdFromPath,
  corridorIssuesById,
  corridorNodeOptions,
  defaultAutoSlotParams,
  emptyCorridorDraft,
  EXCLUDED_REASON_KEYS,
  excludedReasonLabel,
  excludedReasonRows,
  excludedReasonTotal,
  feasibilityCodeLabel,
  feasibilityCountText,
  feasibilityReasonText,
  feasibilityStatusLabel,
  feasibilityTipText,
  investmentBadgeText,
  investmentText,
  mapCorridorIssues,
  matchHoveredCell,
  maxOpenCorridorsText,
  MAX_BUDGET_LEVELS,
  MAX_CANDIDATE_CORRIDORS,
  metricValueText,
  missingTargetRefIds,
  nextCorridorId,
  openedCorridorNames,
  opexSavingText,
  paretoLinePath,
  paretoMetricLabel,
  paretoRankText,
  paretoRoleText,
  paretoScreenPoints,
  paretoStepPath,
  paretoX,
  paretoY,
  parseBudgetLevels,
  parseOptionalAmount,
  parseOptionalCount,
  paybackText,
  relocatedRoleNames,
  slotCountText,
  snapToastText,
  transportModeLabel,
  validateAutoSlotParams,
  validateCorridorDraft,
  type CorridorDraft,
  type ParetoPointLike,
} from './stage5b';

// ---------------------------------------------------------------------------
// 测试夹具
// ---------------------------------------------------------------------------

function layoutFixture(): Layout2D {
  return {
    viewDomain: 'layout_2d',
    schemaVersion: '0.1.0',
    coordinateSystem: {
      unit: 'm',
      handedness: 'right',
      rotationPositive: 'ccw',
      originLabel: '厂房西南角',
    },
    floorBoundary: [
      { x: 0, y: 0 },
      { x: 40, y: 0 },
      { x: 40, y: 30 },
      { x: 0, y: 30 },
    ],
    obstacles: [],
    placements: [
      {
        targetRef: { kind: 'ManufacturingRole', id: 'role-a', revision: 'rev-001' },
        posX: 5,
        posY: 5,
        rotationDeg: 0,
        footprintPolygon: [
          { x: -1, y: -1 },
          { x: 1, y: -1 },
          { x: 1, y: 1 },
          { x: -1, y: 1 },
        ],
        ioPorts: [],
        isLocked: false,
      },
    ],
    aisleGraph: {
      nodes: [
        { nodeId: 'n-door-l', label: '西门', x: 2, y: 2 },
        { nodeId: 'n-02', x: 10, y: 10 },
      ],
      edges: [],
    },
  } as Layout2D;
}

function anchorsFixture(): Anchors {
  return {
    manufacturingRoles: [
      { id: 'role-a', displayName: '收货月台', kind: 'ManufacturingRole', revision: 'rev-001' },
      { id: 'role-b', displayName: '三坐标检验区', kind: 'ManufacturingRole', revision: 'rev-002' },
    ],
  } as Anchors;
}

function cell(x: number, y: number, status: FeasibilityCell['status'], reasons: string[] = []): FeasibilityCell {
  return { x, y, status, reasons, reasonCodes: [] };
}

function paretoPoint(
  totalInvestment: number,
  metricValue: number,
  extra: Partial<ParetoPointLike> = {},
): ParetoPointLike {
  return { totalInvestment, metricValue, ...extra };
}

function corridorDraft(overrides: Partial<CorridorDraft> = {}): CorridorDraft {
  return { ...emptyCorridorDraft([]), ...overrides };
}

// ---------------------------------------------------------------------------
// 一、自动候选槽位（#44）
// ---------------------------------------------------------------------------

describe('自动候选槽位参数校验与请求装配', () => {
  it('缺省参数合法（保留当前位置 + 走廊沿线 / 步长 2.0 / 上限 24 / 旋转 0+90）', () => {
    const params = defaultAutoSlotParams();
    expect(params.strategies).toEqual(['keep_current', 'aisle_adjacent']);
    expect(params.stepM).toBe(2.0);
    expect(params.aisleClearanceM).toBe(0.2);
    expect(params.minSlotSpacingM).toBe(1.5);
    expect(params.maxSlots).toBe(24);
    expect(params.allowedRotationsDeg).toEqual([0, 90]);
    expect(params.requireAisleAccess).toBe(true);
    expect(validateAutoSlotParams(params)).toBeNull();
  });

  it('逐项拦截非法参数并给出中文原因', () => {
    const base = defaultAutoSlotParams();
    expect(validateAutoSlotParams({ ...base, strategies: [] })).toBe('请至少勾选 1 种采样策略');
    expect(validateAutoSlotParams({ ...base, stepM: 0.4 })).toContain('采样步长');
    expect(validateAutoSlotParams({ ...base, stepM: 5.1 })).toContain('采样步长');
    expect(validateAutoSlotParams({ ...base, aisleClearanceM: -0.1 })).toContain('通道安全包络');
    expect(validateAutoSlotParams({ ...base, minSlotSpacingM: 10.5 })).toContain('槽位最小间距');
    expect(validateAutoSlotParams({ ...base, maxSlots: 12.5 })).toContain('槽位上限');
    expect(validateAutoSlotParams({ ...base, maxSlots: 61 })).toContain('槽位上限');
    expect(validateAutoSlotParams({ ...base, allowedRotationsDeg: [] })).toBe('请至少选择 1 个允许旋转角');
    expect(validateAutoSlotParams({ ...base, allowedRotationsDeg: [45] })).toContain('允许旋转角');
    expect(validateAutoSlotParams({ ...base, strategies: ['grid', 'keep_current'] })).toBeNull();
  });

  it('区间边界值合法（0.5 / 5.0 / 0 / 3.0 / 0.5 / 10.0 / 1 / 60）', () => {
    expect(
      validateAutoSlotParams({
        strategies: ['grid'],
        stepM: 0.5,
        aisleClearanceM: 0,
        minSlotSpacingM: 0.5,
        maxSlots: 1,
        allowedRotationsDeg: [0, 90, 180, 270],
        requireAisleAccess: false,
      }),
    ).toBeNull();
    expect(
      validateAutoSlotParams({
        strategies: ['grid'],
        stepM: 5.0,
        aisleClearanceM: 3.0,
        minSlotSpacingM: 10.0,
        maxSlots: 60,
        allowedRotationsDeg: [270],
        requireAisleAccess: true,
      }),
    ).toBeNull();
  });

  it('草稿态附带内存平面，只读态省略 layout2dDraft', () => {
    const params = defaultAutoSlotParams();
    const draft = layoutFixture();
    const withDraft = buildGenerateSlotsRequest(params, ['role-a', 'role-b'], draft);
    expect(withDraft.layout2dDraft).toBe(draft);
    expect(withDraft.movableRoleIds).toEqual(['role-a', 'role-b']);
    const readOnly = buildGenerateSlotsRequest(params, ['role-a'], null);
    expect('layout2dDraft' in readOnly).toBe(false);
  });

  it('7 类排除原因固定顺序、缺失键按 0、总数可累加', () => {
    const rows = excludedReasonRows({ outOfBounds: 12, deduped: 3, noAisleAccess: 1 });
    expect(rows).toHaveLength(7);
    expect(rows.map((row) => row.key)).toEqual([...EXCLUDED_REASON_KEYS]);
    expect(rows[0]).toEqual({ key: 'outOfBounds', label: '超出厂房边界', count: 12 });
    expect(rows.find((row) => row.key === 'deduped')?.count).toBe(3);
    expect(rows.find((row) => row.key === 'hardGateDistance')?.count).toBe(0);
    expect(excludedReasonTotal(rows)).toBe(16);
    expect(excludedReasonRows(null).every((row) => row.count === 0)).toBe(true);
    expect(excludedReasonLabel('unknown_key')).toBe('其他排除原因');
  });

  it('槽位构成摘要为纯中文且三数自洽', () => {
    expect(slotCountText({ keptSlotCount: 12, originalSlotCount: 3, autoSlotCount: 9 })).toBe(
      '总槽位 12 个 = 原位 3 个 + 自动采样 9 个',
    );
  });
});

// ---------------------------------------------------------------------------
// 二、求解设置装配
// ---------------------------------------------------------------------------

describe('buildSolverOptWithSlots', () => {
  const slots = [
    { slotId: 'slot-orig-01', x: 5, y: 5, maxWidthM: 6, maxLengthM: 4 },
    { slotId: 'slot-auto-01', x: 9, y: 7, maxWidthM: 6, maxLengthM: 4 },
  ];

  it('targetRef 取自主锚点、搬迁惩罚沿用模板、槽位补空能力数组', () => {
    const template = {
      viewDomain: 'solver_opt',
      schemaVersion: '0.2.0',
      solverMethod: 'qap_mip',
      timeLimitSec: 60,
      topN: 5,
      movableRoles: [
        {
          targetRef: { kind: 'ManufacturingRole', id: 'role-a', revision: 'rev-001' },
          relocationPenalty: 3.5,
        },
      ],
      candidateSlots: [],
      allowedRotationsDeg: [0],
      objectiveWeights: { tvdActual: 2, handlingHours: 10, crossings: 2, relocationPenalty: 0.1 },
    } as SolverOptView;

    const view = buildSolverOptWithSlots({
      candidateSlots: slots,
      movableRoleIds: ['role-a', 'role-b'],
      anchors: anchorsFixture(),
      layout: layoutFixture(),
      template,
      allowedRotationsDeg: [0, 90, 180],
    });

    expect(view.viewDomain).toBe('solver_opt');
    expect(view.schemaVersion).toBe('0.2.0');
    expect(view.solverMethod).toBe('qap_mip');
    expect(view.timeLimitSec).toBe(60);
    expect(view.topN).toBe(5);
    expect(view.movableRoles).toEqual([
      {
        targetRef: { kind: 'ManufacturingRole', id: 'role-a', revision: 'rev-001' },
        relocationPenalty: 3.5,
      },
      {
        targetRef: { kind: 'ManufacturingRole', id: 'role-b', revision: 'rev-002' },
        relocationPenalty: 0,
      },
    ]);
    expect(view.candidateSlots).toEqual([
      { slotId: 'slot-orig-01', x: 5, y: 5, maxWidthM: 6, maxLengthM: 4, allowedCapabilities: [] },
      { slotId: 'slot-auto-01', x: 9, y: 7, maxWidthM: 6, maxLengthM: 4, allowedCapabilities: [] },
    ]);
    expect(view.allowedRotationsDeg).toEqual([0, 90, 180]);
    expect(view.objectiveWeights).toEqual({
      tvdActual: 2,
      handlingHours: 10,
      crossings: 2,
      relocationPenalty: 0.1,
    });
  });

  it('无模板时回退引擎缺省口径（0.1.0 / qap_cp_sat / 30 秒 / Top-3 / 默认权重）', () => {
    const view = buildSolverOptWithSlots({
      candidateSlots: slots,
      movableRoleIds: ['role-a'],
      anchors: anchorsFixture(),
    });
    expect(view.schemaVersion).toBe('0.1.0');
    expect(view.solverMethod).toBe('qap_cp_sat');
    expect(view.timeLimitSec).toBe(30);
    expect(view.topN).toBe(3);
    expect(view.allowedRotationsDeg).toEqual([0, 90]);
    expect(view.objectiveWeights).toEqual({
      tvdActual: 1.0,
      handlingHours: 10.0,
      crossings: 2.0,
      relocationPenalty: 0.1,
    });
  });

  it('保留槽位自带能力限制（不覆盖后端给出的非空数组）', () => {
    const view = buildSolverOptWithSlots({
      candidateSlots: [{ ...slots[0], allowedCapabilities: ['receiving'] }],
      movableRoleIds: ['role-a'],
      anchors: anchorsFixture(),
    });
    expect(view.candidateSlots[0].allowedCapabilities).toEqual(['receiving']);
  });

  it('无法解析主锚点引用的工位必须被报出（绝不伪造 revision）', () => {
    const input = {
      candidateSlots: slots,
      movableRoleIds: ['role-a', 'role-ghost'],
      anchors: anchorsFixture(),
    };
    expect(missingTargetRefIds(input)).toEqual(['role-ghost']);
    const view = buildSolverOptWithSlots(input);
    expect(view.movableRoles.map((item) => item.targetRef.id)).toEqual(['role-a']);
  });

  it('主锚点缺失时回退当前平面摆放的 targetRef', () => {
    const view = buildSolverOptWithSlots({
      candidateSlots: slots,
      movableRoleIds: ['role-a'],
      layout: layoutFixture(),
    });
    expect(view.movableRoles[0].targetRef).toEqual({
      kind: 'ManufacturingRole',
      id: 'role-a',
      revision: 'rev-001',
    });
  });
});

// ---------------------------------------------------------------------------
// 三、可行域（#45）
// ---------------------------------------------------------------------------

describe('可行域三态中文与悬停格匹配', () => {
  it('状态与工程码中文映射', () => {
    expect(feasibilityStatusLabel('feasible')).toBe('可放置');
    expect(feasibilityStatusLabel('warning')).toBe('可放置（有预警）');
    expect(feasibilityStatusLabel('infeasible')).toBe('不可放置');
    expect(feasibilityCodeLabel('HARD_GATE_DISTANCE')).toBe('违反硬约束净距');
    expect(feasibilityCodeLabel('WARNING_DISTANCE')).toBe('低于建议净距');
    expect(feasibilityCodeLabel('UNKNOWN')).toBe('未知原因');
  });

  it('悬停浮条为「状态：中文原因」，无原因时只给状态', () => {
    expect(
      feasibilityTipText(
        cell(1, 1, 'infeasible', ['与精密三坐标检验区净距 2.10 m，小于硬约束要求 4.00 m']),
      ),
    ).toBe('不可放置：与精密三坐标检验区净距 2.10 m，小于硬约束要求 4.00 m');
    expect(feasibilityTipText(cell(1, 1, 'feasible'))).toBe('可放置');
    expect(feasibilityReasonText(['原因一', '  ', '原因二'])).toBe('原因一；原因二');
    expect(feasibilityReasonText(null)).toBe('');
  });

  it('三态点数摘要', () => {
    expect(
      feasibilityCountText({ feasible: 12, warning: 3, infeasible: 40, total: 55 }),
    ).toBe('可放置 12 格 · 有预警 3 格 · 不可放置 40 格');
  });

  it('悬停格匹配：命中阈值为步长 × 0.6（含边界），取最近中心', () => {
    const cells = [cell(0, 0, 'feasible'), cell(1, 0, 'infeasible'), cell(2, 0, 'warning')];
    expect(matchHoveredCell(cells, { x: 0.4, y: 0 }, 1.0)?.x).toBe(0);
    expect(matchHoveredCell(cells, { x: 0.7, y: 0 }, 1.0)?.x).toBe(1);
    expect(matchHoveredCell(cells, { x: 1.9, y: 0 }, 1.0)?.x).toBe(2);
    expect(matchHoveredCell(cells, { x: 0.5, y: 0 }, 1.0)?.x).toBe(0); // 并列取先出现者
    expect(matchHoveredCell(cells, { x: 5, y: 5 }, 1.0)).toBeNull();
    expect(matchHoveredCell(cells, { x: 0, y: 0 }, 0)).toBeNull();
    expect(matchHoveredCell([], { x: 0, y: 0 }, 1.0)).toBeNull();
    expect(matchHoveredCell(null, null, 1.0)).toBeNull();

    // 阈值边界：恰好等于 步长 × 0.6 命中，略超即不命中（另一格远在阈值之外）
    const sparse = [cell(0, 0, 'feasible'), cell(5, 0, 'infeasible')];
    expect(matchHoveredCell(sparse, { x: 0.6, y: 0 }, 1.0)?.x).toBe(0);
    expect(matchHoveredCell(sparse, { x: 0.61, y: 0 }, 1.0)).toBeNull();
  });

  it('吸附 Toast 文案：旋转时追加朝向', () => {
    expect(snapToastText({ distanceM: 1.25, rotated: false, rotationDeg: 0 })).toBe(
      '已吸附至最近可行位（移动 1.25 m）',
    );
    expect(snapToastText({ distanceM: 2, rotated: true, rotationDeg: 90 })).toBe(
      '已吸附至最近可行位（移动 2.00 m），已旋转至 90°',
    );
  });
});

// ---------------------------------------------------------------------------
// 四、可选数值与预算档位
// ---------------------------------------------------------------------------

describe('可选数值与预算档位解析', () => {
  it('金额：留空 → null；负数与非法值报错', () => {
    expect(parseOptionalAmount('', '搬迁预算上限')).toEqual({ value: null, error: null });
    expect(parseOptionalAmount('  ', '搬迁预算上限')).toEqual({ value: null, error: null });
    expect(parseOptionalAmount('50000', '搬迁预算上限')).toEqual({ value: 50000, error: null });
    expect(parseOptionalAmount('0', '搬迁预算上限')).toEqual({ value: 0, error: null });
    expect(parseOptionalAmount('-1', '搬迁预算上限').error).toContain('不能为负数');
    expect(parseOptionalAmount('abc', '搬迁预算上限').error).toContain('须为数值');
  });

  it('数量：须为非负整数', () => {
    expect(parseOptionalCount('3', '最多搬迁工位数')).toEqual({ value: 3, error: null });
    expect(parseOptionalCount('2.5', '最多搬迁工位数').error).toContain('须为整数');
    expect(parseOptionalCount('-2', '最多搬迁工位数').error).toContain('不能为负数');
    expect(parseOptionalCount('', '最多搬迁工位数')).toEqual({ value: null, error: null });
  });

  it('预算档位：空串 → 自动 5 档（null）；中英文逗号 / 空白 / 分号分隔', () => {
    expect(parseBudgetLevels('')).toEqual({ values: null, error: null });
    expect(parseBudgetLevels('   ')).toEqual({ values: null, error: null });
    expect(parseBudgetLevels('0, 50000')).toEqual({ values: [0, 50000], error: null });
    expect(parseBudgetLevels('0，50000；100000')).toEqual({ values: [0, 50000, 100000], error: null });
    expect(parseBudgetLevels('0 25000 50000')).toEqual({ values: [0, 25000, 50000], error: null });
  });

  it('预算档位：负数 / 非数字 / 超 8 档一律报错且不返回数值', () => {
    expect(parseBudgetLevels('0,-100').error).toBe('预算档位不能为负数');
    expect(parseBudgetLevels('0,abc').error).toContain('不是有效金额');
    const nine = '0,1,2,3,4,5,6,7,8';
    expect(parseBudgetLevels(nine).error).toBe(`预算档位最多 ${MAX_BUDGET_LEVELS} 档`);
    expect(parseBudgetLevels(nine).values).toBeNull();
    expect(parseBudgetLevels('0,1,2,3,4,5,6,7').values).toHaveLength(8);
  });
});

// ---------------------------------------------------------------------------
// 五、Pareto 坐标映射与格式化
// ---------------------------------------------------------------------------

describe('Pareto 坐标映射与格式化', () => {
  const points = [paretoPoint(0, 3160), paretoPoint(50000, 2520)];

  it('坐标轴范围：空集回退 0–1，单点两侧各扩 1', () => {
    expect(buildParetoScale([])).toEqual({ xMin: 0, xMax: 1, yMin: 0, yMax: 1 });
    expect(buildParetoScale([paretoPoint(100, 200)])).toEqual({
      xMin: 99,
      xMax: 101,
      yMin: 199,
      yMax: 201,
    });
    expect(buildParetoScale(points)).toEqual({ xMin: 0, xMax: 50000, yMin: 2520, yMax: 3160 });
  });

  it('屏幕坐标：x 向右递增、y 向上递增（SVG 坐标系翻转）', () => {
    const scale = buildParetoScale(points);
    expect(paretoX(scale, 0, 200, 10)).toBeCloseTo(10);
    expect(paretoX(scale, 50000, 200, 10)).toBeCloseTo(190);
    expect(paretoY(scale, 3160, 100, 10)).toBeCloseTo(10);
    expect(paretoY(scale, 2520, 100, 10)).toBeCloseTo(90);
  });

  it('前沿点按总投入升序映射，折线与阶梯路径可生成', () => {
    const scale = buildParetoScale([...points].reverse());
    const screen = paretoScreenPoints([...points].reverse(), scale, 200, 100, 10);
    expect(screen.map((item) => item.point.totalInvestment)).toEqual([0, 50000]);
    expect(paretoLinePath(screen)).toBe('M10.00,10.00 L190.00,90.00');
    expect(paretoStepPath(screen)).toBe('M10.00,10.00 L190.00,10.00 L190.00,90.00');
    expect(paretoLinePath([])).toBe('');
    expect(paretoStepPath([])).toBe('');
  });

  it('缺少数值的点被跳过（绝不补零）', () => {
    const screen = paretoScreenPoints(
      [paretoPoint(0, 3160), { totalInvestment: 100 } as ParetoPointLike],
      buildParetoScale(points),
      200,
      100,
      10,
    );
    expect(screen).toHaveLength(1);
  });

  it('坐标轴刻度等分且含两端', () => {
    expect(axisTicks(0, 100, 4)).toEqual([0, 25, 50, 75, 100]);
    expect(axisTicks(5, 5, 4)).toEqual([5]);
    expect(axisTicks(0, 100, 0)).toEqual([0]);
  });

  it('回收期三态：零投入 / 成本口径不完整 / 无正向节约，且绝不显示 0', () => {
    // 有效正数 → 两位小数
    expect(paybackText(3.5)).toBe('3.50 年');
    expect(paybackText(14.4, { totalInvestment: 50000, annualOpexSaving: 3472 })).toBe('14.40 年');
    // 1) 零投入：现状零投入行不再标成「成本口径不完整」
    expect(paybackText(null, { totalInvestment: 0, annualOpexSaving: null })).toBe('无需回本（零投入）');
    expect(paybackText(null, { totalInvestment: 0, annualOpexSaving: 0 })).toBe('无需回本（零投入）');
    expect(paybackText(0, { totalInvestment: 0, annualOpexSaving: 3472 })).toBe('无需回本（零投入）');
    // 2) 成本口径不完整（年节约缺失）
    expect(paybackText(null, { totalInvestment: 50000, annualOpexSaving: null })).toBe(
      '不适用（成本口径不完整）',
    );
    expect(paybackText(undefined, { totalInvestment: 50000, annualOpexSaving: undefined })).toBe(
      '不适用（成本口径不完整）',
    );
    expect(paybackText(null)).toBe('不适用（成本口径不完整）');
    expect(paybackText(Number.NaN, { totalInvestment: 50000, annualOpexSaving: Number.NaN })).toBe(
      '不适用（成本口径不完整）',
    );
    // 3) 无正向节约
    expect(paybackText(null, { totalInvestment: 50000, annualOpexSaving: 0 })).toBe(
      '不回本（无正向节约）',
    );
    expect(paybackText(null, { totalInvestment: 50000, annualOpexSaving: -120 })).toBe(
      '不回本（无正向节约）',
    );
    // 兜底：投入 > 0 且节约 > 0 但回收期缺失 / 非正 → 不显示 0 或 ∞
    expect(paybackText(null, { totalInvestment: 50000, annualOpexSaving: 3472 })).toBe(
      '—（不构成回本结论）',
    );
    expect(paybackText(Number.NaN, { totalInvestment: 50000, annualOpexSaving: 3472 })).toBe(
      '—（不构成回本结论）',
    );
  });

  it('投入与成本口径文案', () => {
    expect(investmentText(50000)).toBe('50,000 元');
    expect(investmentText(null)).toBe('—');
    expect(investmentBadgeText(true)).toBe('基于未批准估算');
    expect(investmentBadgeText(false)).toBe('');
    expect(investmentBadgeText(null)).toBe('');
    expect(opexSavingText(390)).toBe('390 元/年');
    expect(opexSavingText(null)).toBe('不适用 / 成本口径不完整');
  });

  it('指标文案按口径区分单位', () => {
    expect(metricValueText('tvdActualPr', 2520)).toBe('2,520.0 m/日');
    expect(metricValueText('objectiveScore', 12.345)).toBe('12.35');
    expect(metricValueText('tvdActualPr', null)).toBe('—');
    expect(paretoMetricLabel('tvdActualPr')).toBe('主力工艺实际总距');
    expect(paretoMetricLabel('unknown')).toBe('优化指标');
  });

  it('角色标签、排名、中文名列表', () => {
    expect(paretoRoleText({ roleLabel: '低投入快回本', roleLabelSecondary: '最优改造方案' })).toBe(
      '低投入快回本（最优改造方案）',
    );
    expect(paretoRoleText({ roleLabel: '现状零投入', roleLabelSecondary: null })).toBe('现状零投入');
    expect(paretoRoleText({})).toBe('候选方案');
    expect(paretoRankText({ frontierRank: 2, rank: 5 })).toBe('2');
    expect(paretoRankText({ frontierRank: null, rank: 5 })).toBe('5');
    expect(paretoRankText({})).toBe('—');
    expect(
      relocatedRoleNames({ relocatedRoleIds: ['role-a', 'role-ghost'] }, anchorsFixture()),
    ).toEqual(['收货月台', '未命名工位']);
    expect(
      openedCorridorNames({
        openedCorridors: [
          { corridorId: 'corr-draft-01', label: '中央窄门重载旁路', constructionCost: 50000 },
          { corridorId: 'corr-draft-02', label: '  ', constructionCost: 0 },
        ],
      }),
    ).toEqual(['中央窄门重载旁路', '未命名走廊']);
    expect(openedCorridorNames({})).toEqual([]);
  });

  it('预算内最佳前沿点：含等号边界、指标并列取投入更小', () => {
    expect(bestPointWithinBudget(points, 0)?.totalInvestment).toBe(0);
    expect(bestPointWithinBudget(points, 49999)?.totalInvestment).toBe(0);
    expect(bestPointWithinBudget(points, 50000)?.totalInvestment).toBe(50000);
    expect(bestPointWithinBudget(points, 100000)?.metricValue).toBe(2520);
    expect(bestPointWithinBudget(points, -1)).toBeNull();
    const tie = [paretoPoint(30000, 2520), paretoPoint(10000, 2520)];
    expect(bestPointWithinBudget(tie, 50000)?.totalInvestment).toBe(10000);
    expect(budgetSliderMax(points)).toBe(50000);
    expect(budgetSliderMax([])).toBe(1);
  });

  it('预算滑块摘要：投入 / 指标 / 后端较现状比例 / 开启走廊', () => {
    const point = paretoPoint(50000, 2520, {
      deltaVsBaseline: { tvdActualPrPct: -20.25 },
      openedCorridors: [{ corridorId: 'corr-draft-01', label: '中央窄门重载旁路', constructionCost: 50000 }],
    });
    expect(budgetSummaryText(point, 'tvdActualPr')).toBe(
      '投入 50,000 元 · 主力工艺实际总距 2,520.0 m/日 · 较现状 -20.25% · 开启走廊：中央窄门重载旁路',
    );
    expect(budgetSummaryText(paretoPoint(0, 3160), 'tvdActualPr')).toBe(
      '投入 0 元 · 主力工艺实际总距 3,160.0 m/日 · 开启走廊：未开启备选走廊',
    );
    expect(budgetSummaryText(null, 'tvdActualPr')).toBe('当前预算内没有可承受的前沿方案');
  });
});

// ---------------------------------------------------------------------------
// 六、备选走廊表单与 #46 报错映射
// ---------------------------------------------------------------------------

describe('备选走廊表单', () => {
  it('走廊标识自动生成 corr-draft-01 / 02（业务视角不直出）', () => {
    expect(nextCorridorId([])).toBe('corr-draft-01');
    expect(nextCorridorId(['corr-draft-01'])).toBe('corr-draft-02');
    expect(nextCorridorId(['corr-draft-09', 'other'])).toBe('corr-draft-10');
    expect(emptyCorridorDraft(['corr-draft-01']).corridorId).toBe('corr-draft-02');
  });

  it('条数上限 5 条', () => {
    expect(MAX_CANDIDATE_CORRIDORS).toBe(5);
    expect(canAddCorridor(4)).toBe(true);
    expect(canAddCorridor(5)).toBe(false);
    expect(maxOpenCorridorsText(0)).toBe('0 条（不开启备选走廊）');
    expect(maxOpenCorridorsText(2)).toBe('2 条');
  });

  it('通行方式中文标签', () => {
    expect(transportModeLabel('manual_cart')).toBe('手推车');
    expect(transportModeLabel('pallet_jack')).toBe('手动液压车');
    expect(transportModeLabel('crane')).toBe('行车');
    expect(transportModeLabel('teleport')).toBe('未知方式');
  });

  it('通道节点下拉：中文 label 优先，纯 ASCII 编号回退「通道节点 N」', () => {
    expect(corridorNodeOptions(layoutFixture())).toEqual([
      { nodeId: 'n-door-l', label: '西门' },
      { nodeId: 'n-02', label: '通道节点 2' },
    ]);
    expect(corridorNodeOptions(null)).toEqual([]);
  });

  it('表单校验：名称 / 端点 / 宽度 / 限高 / 通行方式 / 费用', () => {
    const bad = corridorDraft({
      label: '  ',
      fromMode: 'node',
      fromNodeId: '',
      toMode: 'point',
      toX: '',
      toY: 'abc',
      widthM: '0',
      heightLimitM: '-1',
      allowedModes: [],
      constructionCost: '-5',
    });
    const issues = validateCorridorDraft(bad);
    const fields = issues.map((issue) => issue.field);
    expect(fields).toEqual([
      'label',
      'from',
      'to',
      'widthM',
      'heightLimitM',
      'allowedModes',
      'constructionCost',
    ]);
    expect(issues[0].message).toBe('请填写走廊中文名称');
    expect(issues[1].message).toBe('请选择起点的既有通道节点');
    expect(issues[2].message).toBe('请填写终点的 X / Y 坐标');
  });

  it('表单校验：合法草稿零问题（限高留空 = 不限高）', () => {
    const ok = corridorDraft({
      label: '中央窄门重载旁路',
      fromNodeId: 'n-door-l',
      toMode: 'point',
      toX: '12.5',
      toY: '8',
      toLabel: '重载旁路出口',
      widthM: '3.0',
      constructionCost: '50000',
    });
    expect(validateCorridorDraft(ok)).toEqual([]);
  });

  it('草稿 → #46 输入：节点模式只给 nodeId，坐标模式给 x/y + 中文标签，限高留空不传键', () => {
    const input = corridorDraftToInput(
      corridorDraft({
        label: '中央窄门重载旁路',
        fromNodeId: 'n-door-l',
        toMode: 'point',
        toX: '12.5',
        toY: '8',
        toLabel: ' 重载旁路出口 ',
        widthM: '3.0',
        constructionCost: '50000',
        oneWay: true,
        allowedModes: ['forklift', 'manual_cart'],
      }),
    );
    expect(input).toEqual({
      corridorId: 'corr-draft-01',
      label: '中央窄门重载旁路',
      fromNode: { nodeId: 'n-door-l' },
      toNode: { x: 12.5, y: 8, label: '重载旁路出口' },
      widthM: 3,
      allowedModes: ['forklift', 'manual_cart'],
      constructionCost: 50000,
      oneWay: true,
    });
    expect('heightLimitM' in input).toBe(false);

    const withHeight = corridorDraftToInput(
      corridorDraft({ fromNodeId: 'n-door-l', toNodeId: 'n-02', heightLimitM: '2.8' }),
    );
    expect(withHeight.heightLimitM).toBe(2.8);
    expect(withHeight.toNode).toEqual({ nodeId: 'n-02' });
  });
});

describe('#46 同步 422 报错映射', () => {
  it('path 精确绑定回走廊行', () => {
    expect(corridorIdFromPath('candidateCorridors[corr-draft-01]')).toBe('corr-draft-01');
    expect(corridorIdFromPath('candidateCorridors')).toBeNull();
    expect(corridorIdFromPath(null)).toBeNull();
  });

  it('穿墙问题：保留后端纯中文细节（墙体中文名），不重复分类说明', () => {
    const views = mapCorridorIssues([
      {
        code: 'CORRIDOR_BLOCKED_BY_OBSTACLE',
        path: 'candidateCorridors[corr-draft-01]',
        message: '走廊穿越了阻断通行的墙体或障碍：中央隔墙（北段）。',
      },
    ]);
    expect(views[0].corridorId).toBe('corr-draft-01');
    expect(views[0].businessText).toBe('走廊穿越了阻断通行的墙体或障碍：中央隔墙（北段）。');
    expect(views[0].engineeringText).toContain('CORRIDOR_BLOCKED_BY_OBSTACLE');
  });

  it('含内部编号 / 英文枚举的原文不得进入业务视角', () => {
    const views = mapCorridorIssues([
      {
        code: 'DUPLICATE_CORRIDOR_ID',
        path: 'candidateCorridors[corr-draft-01]',
        message: '走廊 ID 与既有通道边或其他备选走廊重名：corr-draft-01。',
      },
      {
        code: 'CORRIDOR_ATTRIBUTE_INVALID',
        path: 'candidateCorridors[corr-draft-02]',
        message:
          "走廊允许通行方式必须为 ['manual_cart', 'pallet_jack', 'forklift'] 的非空子集。",
      },
      {
        code: 'DANGLING_NODE_REF',
        path: 'candidateCorridors[corr-draft-03]',
        message: '走廊 起点 端点引用了不存在的通道节点：n-ghost。',
      },
    ]);
    expect(views[0].businessText).toBe('走廊标识与既有通道或其他备选走廊重名');
    expect(views[1].businessText).toBe('走廊属性不合法');
    expect(views[2].businessText).toBe('端点引用了不存在的通道节点');
    for (const view of views) {
      expect(view.businessText).not.toMatch(/[A-Za-z_]{3,}/);
      expect(view.engineeringText).toContain(view.code);
    }
  });

  it('全局问题与未知码回退', () => {
    const views = mapCorridorIssues([
      { code: 'TOO_MANY_CANDIDATE_CORRIDORS', path: 'candidateCorridors', message: '备选走廊最多 5 条，收到 7 条。' },
      { code: 'SOMETHING_NEW', path: '', message: '' },
    ]);
    expect(views[0].corridorId).toBeNull();
    expect(views[0].businessText).toBe('备选走廊超过 5 条上限：备选走廊最多 5 条，收到 7 条。');
    expect(views[1].businessText).toBe('备选走廊校验未通过');
    expect(mapCorridorIssues(null)).toEqual([]);
  });

  it('按走廊标识分组（全局问题单独成组）', () => {
    const grouped = corridorIssuesById(
      mapCorridorIssues([
        { code: 'CORRIDOR_OUT_OF_BOUNDS', path: 'candidateCorridors[corr-draft-01]', message: '走廊未完全位于厂房边界内。' },
        { code: 'CORRIDOR_BLOCKED_BY_OBSTACLE', path: 'candidateCorridors[corr-draft-01]', message: '走廊穿越了阻断通行的墙体或障碍：隔墙。' },
        { code: 'TOO_MANY_CANDIDATE_CORRIDORS', path: 'candidateCorridors', message: '备选走廊最多 5 条，收到 7 条。' },
      ]),
    );
    expect(grouped.get('corr-draft-01')).toHaveLength(2);
    expect(grouped.get('')).toHaveLength(1);
  });
});
