/**
 * 阶段 5A-2 前端纯函数单测：DXF 图种与图层中文标签、拖拽即时算账（零前端估算）、
 * From-To 矩阵构建与双向往返识别、Excel / WPS TSV 解析、#43 问题项中文脱敏文案。
 */

import { describe, expect, it } from 'vitest';

import type {
  EvaluationPayload,
  FlowEvaluation,
  Layout2D,
  Placement,
  Receipt,
  Violation,
} from '../api/types';
import {
  buildFromToMatrix,
  computeDragEconomics,
  defaultLayerSelection,
  directionText,
  DXF_EXPORT_PRESETS,
  DXF_PRESET_LAYERS,
  DXF_STANDARD_LAYERS,
  exportUnitLabel,
  heatLevelFor,
  layerDisplayText,
  layerLabel,
  layerOptionsForPreset,
  matrixCellAt,
  matrixIssueBusinessText,
  matrixIssueEngineeringText,
  matrixIssueSeverityLabel,
  matrixIssueTitle,
  matrixModeHint,
  matrixModeLabel,
  matrixSummaryText,
  normalizeDeltaDeg,
  parseFromToTsv,
  presetLabel,
  presetNeedsBaseline,
  sanitizeInternalIds,
  zeroPolicyLabel,
} from './stage5a';

// ---------------------------------------------------------------------------
// 测试夹具
// ---------------------------------------------------------------------------

function placement(roleId: string, posX: number, posY: number, rotationDeg = 0): Placement {
  return {
    targetRef: { kind: 'ManufacturingRole', id: roleId, revision: 'rev-001' },
    posX,
    posY,
    rotationDeg,
    footprintPolygon: [
      { x: -1, y: -1 },
      { x: 1, y: -1 },
      { x: 1, y: 1 },
      { x: -1, y: 1 },
    ],
    ioPorts: [],
    isLocked: false,
  };
}

function layout(placements: Placement[]): Layout2D {
  return {
    viewDomain: 'layout_2d',
    schemaVersion: '1.0',
    coordinateSystem: {
      unit: 'm',
      handedness: 'right',
      rotationPositive: 'ccw',
      originLabel: '西南角',
    },
    floorBoundary: [
      { x: 0, y: 0 },
      { x: 40, y: 0 },
      { x: 40, y: 30 },
      { x: 0, y: 30 },
    ],
    obstacles: [],
    placements,
    aisleGraph: { nodes: [], edges: [] },
  };
}

function flow(overrides: Partial<FlowEvaluation> = {}): FlowEvaluation {
  return {
    flowId: 'flow-001',
    flowCode: 'F-001',
    displayName: '原料库 → CNC 铣削',
    flowType: 'from_to_trip',
    category: 'material',
    intensity: 10,
    fromRoleId: 'role-raw',
    toRoleId: 'role-cnc',
    fromRoleName: '原料库',
    toRoleName: 'CNC 铣削',
    equipmentId: 'eqp-forklift-01',
    equipmentName: '3 吨叉车',
    transportMode: 'forklift',
    euclidDistanceM: 12,
    actualDistanceM: 18,
    tripTimeSec: 120,
    reachable: true,
    reasonCode: null,
    detail: '',
    nodePath: [],
    edgePath: [],
    accessStartM: 1,
    accessEndM: 1,
    sourceRefs: [],
    ...overrides,
  };
}

function violation(severity: string): Violation {
  return {
    violationType: 'MIN_CLEARANCE',
    affectedRoles: [],
    severity,
    measuredValueM: 0.4,
    requiredValueM: 1.0,
    businessExplanation: {
      trigger: '净距不足',
      systemAction: '标记违约',
      shopfloorHandling: '现场调整',
    },
  };
}

function evaluation(options: {
  tvdActualPr?: number;
  hours?: Record<string, number>;
  annualOpex?: number;
  unreachable?: number;
  violations?: string[];
  flows?: FlowEvaluation[];
}): EvaluationPayload {
  const receipt: Receipt = {
    receiptId: 'rcpt-001',
    caseId: 'bm_mfg_wh_01',
    scenarioId: 's01',
    engineVersion: 'test',
    computedAt: '2026-12-26T00:00:00+08:00',
    inputHashes: {
      anchorSha256: 'a',
      assumptionsSha256: 'b',
      layout2dViewSha256: 'c',
      heatmapViewSha256: null,
      solverViewSha256: null,
      desViewSha256: null,
      blender3dViewSha256: null,
    },
    metrics: {
      tvdEuclidPr: 0,
      tvdActualPr: options.tvdActualPr ?? 100,
      tvdEuclidFt: 0,
      tvdActualFt: 0,
      tvdEuclidSu: 0,
      tvdActualSu: 0,
      aisleEffectivenessPrPct: 0,
      aisleEffectivenessFtPct: 0,
      aisleEffectivenessSuPct: 0,
      handlingHoursByEquipment: options.hours ?? { 'eqp-forklift-01': 8 },
      requiredFleetByEquipment: {},
      annualOpex: options.annualOpex ?? 1_000_000,
    },
    unreachableFlows: Array.from({ length: options.unreachable ?? 0 }, (_, i) => ({
      flowRef: { kind: 'MaterialFlowSpec', id: `flow-x-${i}`, revision: 'rev-001' },
      reasonCode: 'NO_PATH',
      businessExplanation: {
        trigger: '路径不可达',
        systemAction: '标记断路',
        shopfloorHandling: '现场核实',
      },
    })),
    violations: (options.violations ?? []).map(violation),
  };
  return {
    receipt,
    flows: options.flows ?? [],
    edgeLoads: [],
    heatmapSummary: [],
    warnings: [],
  };
}

const EQUIPMENTS = [
  { id: 'eqp-forklift-01', transportMode: 'forklift' },
  { id: 'eqp-cart-01', transportMode: 'manual_cart' },
];

// ---------------------------------------------------------------------------
// 一、DXF 图种与图层标签
// ---------------------------------------------------------------------------

describe('DXF 图种与 10 层标准图层标签', () => {
  it('提供 3 种图种且仅搬迁图需要基线', () => {
    expect(DXF_EXPORT_PRESETS.map((item) => item.key)).toEqual(['layout', 'flow', 'relocation']);
    expect(DXF_EXPORT_PRESETS.map((item) => item.label)).toEqual([
      '当前平面定位图',
      '物流路径与强度分析图',
      '设备搬迁对比图',
    ]);
    expect(presetNeedsBaseline('relocation')).toBe(true);
    expect(presetNeedsBaseline('layout')).toBe(false);
    expect(presetLabel('flow')).toBe('物流路径与强度分析图');
  });

  it('标准图层固定 10 层且各图种图层是标准图层的子集', () => {
    expect(DXF_STANDARD_LAYERS).toHaveLength(10);
    const standard = new Set(DXF_STANDARD_LAYERS.map((item) => item.name));
    for (const preset of ['layout', 'flow', 'relocation'] as const) {
      for (const layer of DXF_PRESET_LAYERS[preset]) {
        expect(standard.has(layer)).toBe(true);
      }
    }
  });

  it('图种图层与后端一致：flow 仅多流线层，relocation 仅多原位与搬迁层', () => {
    expect(DXF_PRESET_LAYERS.layout).toHaveLength(7);
    expect(DXF_PRESET_LAYERS.flow).toHaveLength(8);
    expect(DXF_PRESET_LAYERS.relocation).toHaveLength(9);
    expect(DXF_PRESET_LAYERS.flow).toContain('LAYOUT-FLOW');
    expect(DXF_PRESET_LAYERS.flow).not.toContain('LAYOUT-OLD');
    expect(DXF_PRESET_LAYERS.flow).not.toContain('LAYOUT-MOVE');
    expect(DXF_PRESET_LAYERS.relocation).toContain('LAYOUT-OLD');
    expect(DXF_PRESET_LAYERS.relocation).toContain('LAYOUT-MOVE');
    expect(DXF_PRESET_LAYERS.relocation).not.toContain('LAYOUT-FLOW');
  });

  it('业务视角只出中文层名，工程视角附 LAYOUT-* 原始名', () => {
    expect(layerLabel('LAYOUT-BUILDING')).toBe('厂房边界');
    expect(layerDisplayText('LAYOUT-TITLEBLOCK', false)).toBe('审计图签');
    expect(layerDisplayText('LAYOUT-TITLEBLOCK', true)).toBe('审计图签（LAYOUT-TITLEBLOCK）');
  });

  it('图层选项与默认白名单按图种收敛', () => {
    expect(layerOptionsForPreset('relocation').map((item) => item.name)).toEqual(
      DXF_PRESET_LAYERS.relocation,
    );
    expect(defaultLayerSelection('flow')).toEqual(DXF_PRESET_LAYERS.flow);
    expect(exportUnitLabel('mm')).toBe('毫米 (mm)');
    expect(exportUnitLabel('m')).toBe('米 (m)');
  });
});

// ---------------------------------------------------------------------------
// 二、拖拽即时算账
// ---------------------------------------------------------------------------

describe('位移与旋转的中文描述', () => {
  it('方向文本按 +X 向东、+Y 向北', () => {
    expect(directionText(6, 1.5)).toBe('东移 6.0 m、北移 1.5 m');
    expect(directionText(-2, 0)).toBe('西移 2.0 m');
    expect(directionText(0, -3)).toBe('南移 3.0 m');
    expect(directionText(0.001, -0.001)).toBe('');
  });

  it('角度差归一化到 (-180, 180]', () => {
    expect(normalizeDeltaDeg(270)).toBe(-90);
    expect(normalizeDeltaDeg(-270)).toBe(90);
    expect(normalizeDeltaDeg(180)).toBe(180);
    expect(normalizeDeltaDeg(360)).toBe(0);
  });
});

describe('computeDragEconomics', () => {
  const refLayout = layout([
    placement('role-raw', 10, 10, 0),
    placement('role-cnc', 20, 10, 0),
  ]);
  const currentLayout = layout([
    placement('role-raw', 16, 11.5, 90),
    placement('role-cnc', 20, 10, 0),
  ]);

  it('缺参考回执时不给任何成本结论', () => {
    const result = computeDragEconomics(evaluation({}), null, currentLayout, null, 500_000);
    expect(result.hasReference).toBe(false);
    expect(result.annualOpexSaving).toBeNull();
    expect(result.paybackYears).toBeNull();
    expect(result.movedRoles).toHaveLength(0);
  });

  it('列出移动工位与位移 / 旋转中文描述，未动工位不出现', () => {
    const result = computeDragEconomics(
      evaluation({}),
      evaluation({}),
      currentLayout,
      refLayout,
      null,
      { roleNames: { 'role-raw': '原料库', 'role-cnc': 'CNC 铣削' } },
    );
    expect(result.movedRoles).toHaveLength(1);
    const moved = result.movedRoles[0];
    expect(moved.roleName).toBe('原料库');
    expect(moved.distanceM).toBeCloseTo(Math.hypot(6, 1.5), 6);
    expect(moved.directionText).toBe('东移 6.0 m、北移 1.5 m');
    expect(moved.rotationDeltaDeg).toBe(90);
    expect(moved.rotationText).toBe('旋转 90°（原 0°）');
  });

  it('总距与日搬运工时按两份回执做差，并按叉车 / 手推车分项', () => {
    const current = evaluation({
      tvdActualPr: 90,
      hours: { 'eqp-forklift-01': 6, 'eqp-cart-01': 2 },
    });
    const ref = evaluation({
      tvdActualPr: 100,
      hours: { 'eqp-forklift-01': 8, 'eqp-cart-01': 1 },
    });
    const result = computeDragEconomics(current, ref, currentLayout, refLayout, null, {
      equipments: EQUIPMENTS,
    });
    expect(result.tvdDeltaM).toBe(-10);
    expect(result.tvdDeltaPct).toBe(-10);
    expect(result.hoursCurrent.total).toBe(8);
    expect(result.hoursRef.total).toBe(9);
    expect(result.hoursDelta.forklift).toBe(-2);
    expect(result.hoursDelta.manualCart).toBe(1);
    expect(result.hoursDelta.total).toBe(-1);
  });

  it('口径完整时给出年化节约与静态回收期', () => {
    const current = evaluation({ annualOpex: 800_000 });
    const ref = evaluation({ annualOpex: 1_000_000 });
    const result = computeDragEconomics(current, ref, currentLayout, refLayout, 500_000);
    expect(result.costIncomplete).toBe(false);
    expect(result.annualOpexSaving).toBe(200_000);
    expect(result.annualOpexDeltaPct).toBe(-20);
    expect(result.paybackYears).toBeCloseTo(2.5, 6);
    expect(result.paybackNote).toContain('试算参考');
  });

  it('任一方存在断路流线时成本与回收期强制置空并说明原因', () => {
    const current = evaluation({ annualOpex: 800_000, unreachable: 1 });
    const ref = evaluation({ annualOpex: 1_000_000 });
    const result = computeDragEconomics(current, ref, currentLayout, refLayout, 500_000);
    expect(result.costIncomplete).toBe(true);
    expect(result.costIncompleteReason).toContain('断路');
    expect(result.annualOpexSaving).toBeNull();
    expect(result.annualOpexDeltaPct).toBeNull();
    expect(result.paybackYears).toBeNull();
    expect(result.paybackNote).toContain('断路');
  });

  it('年化成本未下降或未填投资时不给出回收期', () => {
    const current = evaluation({ annualOpex: 1_200_000 });
    const ref = evaluation({ annualOpex: 1_000_000 });
    const noSaving = computeDragEconomics(current, ref, currentLayout, refLayout, 500_000);
    expect(noSaving.annualOpexSaving).toBe(-200_000);
    expect(noSaving.paybackYears).toBeNull();
    expect(noSaving.paybackNote).toContain('未下降');

    const saving = evaluation({ annualOpex: 800_000 });
    const noCapex = computeDragEconomics(saving, ref, currentLayout, refLayout, 0);
    expect(noCapex.paybackYears).toBeNull();
    expect(noCapex.paybackNote).toContain('估算搬迁投资');
  });

  it('违约三值按硬约束 / 预警 / 断路分别做差', () => {
    const current = evaluation({ violations: ['hard_gate', 'warning'], unreachable: 0 });
    const ref = evaluation({ violations: ['warning'], unreachable: 1 });
    const result = computeDragEconomics(current, ref, currentLayout, refLayout, null);
    expect(result.violationsCurrent).toEqual({
      hardGateViolations: 1,
      warningViolations: 1,
      unreachableFlows: 0,
    });
    expect(result.violationsRef.unreachableFlows).toBe(1);
    expect(result.violationsDelta).toEqual({
      hardGateViolations: 1,
      warningViolations: 0,
      unreachableFlows: -1,
    });
  });

  it('Top-5 受影响流线按 |Δ距离 × 强度| 降序并包含可达性变化', () => {
    const refFlows = [
      flow({ flowId: 'flow-a', intensity: 10, actualDistanceM: 20 }),
      flow({ flowId: 'flow-b', intensity: 30, actualDistanceM: 20 }),
      flow({ flowId: 'flow-c', intensity: 50, actualDistanceM: 20 }),
      flow({ flowId: 'flow-d', intensity: 5, actualDistanceM: 20, reachable: true }),
      flow({ flowId: 'flow-e', intensity: 40, actualDistanceM: 20 }),
      flow({ flowId: 'flow-f', intensity: 60, actualDistanceM: 20 }),
      flow({ flowId: 'flow-keep', intensity: 99, actualDistanceM: 20 }),
    ];
    const currentFlows = [
      flow({ flowId: 'flow-a', intensity: 10, actualDistanceM: 21 }), // Δ1 × 10 = 10
      flow({ flowId: 'flow-b', intensity: 30, actualDistanceM: 23 }), // Δ3 × 30 = 90
      flow({ flowId: 'flow-c', intensity: 50, actualDistanceM: 20.005 }), // 未达阈值
      flow({ flowId: 'flow-d', intensity: 5, actualDistanceM: 20, reachable: false }), // 可达性变化
      flow({ flowId: 'flow-e', intensity: 40, actualDistanceM: 20.5 }), // Δ0.5 × 40 = 20
      flow({ flowId: 'flow-f', intensity: 60, actualDistanceM: 22 }), // Δ2 × 60 = 120
      flow({ flowId: 'flow-keep', intensity: 99, actualDistanceM: 20 }), // 未变化
    ];
    const result = computeDragEconomics(
      evaluation({ flows: currentFlows }),
      evaluation({ flows: refFlows }),
      currentLayout,
      refLayout,
      null,
    );
    expect(result.affectedFlowTotal).toBe(5);
    expect(result.affectedFlows.map((item) => item.flowId)).toEqual([
      'flow-f',
      'flow-b',
      'flow-e',
      'flow-a',
      'flow-d',
    ]);
    const unreachableItem = result.affectedFlows[4];
    expect(unreachableItem.reachabilityChanged).toBe(true);
    expect(unreachableItem.currentDistanceM).toBeNull();
    expect(unreachableItem.deltaDistanceM).toBeNull();
    expect(unreachableItem.score).toBe(5);
  });

  it('无任何差异时 hasChange 为 false', () => {
    const same = evaluation({});
    const result = computeDragEconomics(same, evaluation({}), refLayout, refLayout, null);
    expect(result.hasChange).toBe(false);
    expect(result.movedRoles).toHaveLength(0);
    expect(result.affectedFlowTotal).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// 三、From-To 矩阵
// ---------------------------------------------------------------------------

describe('From-To 矩阵构建与双向往返识别', () => {
  const roles = [
    { roleId: 'role-raw', roleName: '原料库', roleCode: 'WH-RAW' },
    { roleId: 'role-cnc', roleName: 'CNC 铣削', roleCode: 'CNC-01' },
    { roleId: 'role-asm', roleName: '总装', roleCode: 'ASM-01' },
  ];
  const flows = [
    flow({ flowId: 'flow-pr-1', flowType: 'process_routing', intensity: 12, fromRoleId: 'role-raw', toRoleId: 'role-cnc' }),
    flow({ flowId: 'flow-ft-1', flowType: 'from_to_trip', intensity: 8, fromRoleId: 'role-raw', toRoleId: 'role-cnc' }),
    flow({ flowId: 'flow-ft-2', flowType: 'from_to_trip', intensity: 3, fromRoleId: 'role-cnc', toRoleId: 'role-raw' }),
    flow({ flowId: 'flow-ft-3', flowType: 'from_to_trip', intensity: 5, fromRoleId: 'role-cnc', toRoleId: 'role-asm' }),
  ];

  it('三态模式分别汇总，且全部态保留工艺与频次分项', () => {
    const all = buildFromToMatrix({ flows, roles, mode: 'all' });
    const cell = matrixCellAt(all, 'role-raw', 'role-cnc');
    expect(cell?.prIntensity).toBe(12);
    expect(cell?.ftIntensity).toBe(8);
    expect(cell?.totalIntensity).toBe(20);
    expect(cell?.value).toBe(20);
    expect(cell?.prCount).toBe(1);
    expect(cell?.ftCount).toBe(1);

    const ft = buildFromToMatrix({ flows, roles, mode: 'ft' });
    expect(matrixCellAt(ft, 'role-raw', 'role-cnc')?.value).toBe(8);
    const pr = buildFromToMatrix({ flows, roles, mode: 'pr' });
    expect(matrixCellAt(pr, 'role-raw', 'role-cnc')?.value).toBe(12);
    expect(matrixCellAt(pr, 'role-cnc', 'role-raw')?.value).toBe(0);
  });

  it('对角线置灰禁编，仅起止频次模式可编辑非对角线', () => {
    const ft = buildFromToMatrix({ flows, roles, mode: 'ft' });
    const diagonal = matrixCellAt(ft, 'role-raw', 'role-raw');
    expect(diagonal?.isDiagonal).toBe(true);
    expect(diagonal?.editable).toBe(false);
    expect(diagonal?.value).toBe(0);
    expect(matrixCellAt(ft, 'role-raw', 'role-cnc')?.editable).toBe(true);

    const all = buildFromToMatrix({ flows, roles, mode: 'all' });
    expect(matrixCellAt(all, 'role-raw', 'role-cnc')?.editable).toBe(false);
    const pr = buildFromToMatrix({ flows, roles, mode: 'pr' });
    expect(matrixCellAt(pr, 'role-raw', 'role-cnc')?.editable).toBe(false);
  });

  it('识别对称双向对并按合计强度降序汇总', () => {
    const matrix = buildFromToMatrix({ flows, roles, mode: 'all' });
    expect(matrix.bidirectionalPairs).toHaveLength(1);
    const pair = matrix.bidirectionalPairs[0];
    expect(pair.aRoleId).toBe('role-raw');
    expect(pair.bRoleId).toBe('role-cnc');
    expect(pair.forward).toBe(20);
    expect(pair.backward).toBe(3);
    expect(pair.total).toBe(23);
    expect(matrixCellAt(matrix, 'role-raw', 'role-cnc')?.isBidirectional).toBe(true);
    expect(matrixCellAt(matrix, 'role-cnc', 'role-raw')?.isBidirectional).toBe(true);
    expect(matrixCellAt(matrix, 'role-cnc', 'role-asm')?.isBidirectional).toBe(false);
  });

  it('同一工位对存在多条起止频次记录时标记歧义', () => {
    const ambiguous = buildFromToMatrix({
      flows: [
        flow({ flowId: 'flow-ft-a', intensity: 4, fromRoleId: 'role-raw', toRoleId: 'role-cnc', equipmentId: 'eqp-forklift-01' }),
        flow({ flowId: 'flow-ft-b', intensity: 6, fromRoleId: 'role-raw', toRoleId: 'role-cnc', equipmentId: 'eqp-cart-01', equipmentName: '手推车' }),
      ],
      roles,
      mode: 'ft',
    });
    const cell = matrixCellAt(ambiguous, 'role-raw', 'role-cnc');
    expect(cell?.ftAmbiguous).toBe(true);
    expect(cell?.ftRecords).toHaveLength(2);
  });

  it('回填主锚点趟次与设备，供行内改数使用', () => {
    const matrix = buildFromToMatrix({
      flows: [flow({ flowId: 'flow-ft-1', intensity: 8, fromRoleId: 'role-raw', toRoleId: 'role-cnc' })],
      roles,
      mode: 'ft',
      specs: [
        {
          id: 'flow-ft-1',
          tripCountPerPeriod: 15,
          equipmentProfileRef: { id: 'eqp-forklift-01' },
        },
      ],
    });
    const record = matrixCellAt(matrix, 'role-raw', 'role-cnc')?.ftRecords[0];
    expect(record?.tripCountPerPeriod).toBe(15);
    expect(record?.equipmentId).toBe('eqp-forklift-01');
  });

  it('流线中出现但角色清单缺失的工位自动补入行列', () => {
    const matrix = buildFromToMatrix({
      flows: [flow({ fromRoleId: 'role-x', fromRoleName: '外协件库', toRoleId: 'role-cnc' })],
      roles,
      mode: 'all',
    });
    expect(matrix.roles.map((item) => item.roleId)).toContain('role-x');
    expect(matrix.rows).toHaveLength(matrix.roles.length);
  });

  it('热力分档按相对强度四级划分', () => {
    expect(heatLevelFor(0, 100)).toBe(0);
    expect(heatLevelFor(10, 100)).toBe(1);
    expect(heatLevelFor(25, 100)).toBe(1);
    expect(heatLevelFor(26, 100)).toBe(2);
    expect(heatLevelFor(50, 100)).toBe(2);
    expect(heatLevelFor(51, 100)).toBe(3);
    expect(heatLevelFor(75, 100)).toBe(3);
    expect(heatLevelFor(76, 100)).toBe(4);
    expect(heatLevelFor(5, 0)).toBe(0);
  });

  it('模式标签与提示均为中文业务表达', () => {
    expect(matrixModeLabel('all')).toBe('全部搬运');
    expect(matrixModeLabel('ft')).toBe('仅起止频次');
    expect(matrixModeLabel('pr')).toBe('仅工艺路线');
    expect(matrixModeHint('ft')).toContain('可编辑');
    expect(matrixModeHint('pr')).toContain('只读');
  });
});

// ---------------------------------------------------------------------------
// 四、Excel / WPS TSV 解析
// ---------------------------------------------------------------------------

describe('parseFromToTsv', () => {
  const roles = [
    { roleId: 'role-raw', displayName: '原料库', roleCode: 'WH-RAW' },
    { roleId: 'role-cnc', displayName: 'CNC 铣削', roleCode: 'CNC-01' },
    { roleId: 'role-asm', displayName: '总装', roleCode: 'ASM-01' },
  ];

  it('解析合法矩阵，忽略对角线与空行', () => {
    const raw = ['起点\\终点\t原料库\tCNC 铣削\t总装', '原料库\t0\t15\t', '', 'CNC 铣削\t3\t0\t5'].join('\n');
    const result = parseFromToTsv(raw, roles);
    expect(result.errors).toHaveLength(0);
    expect(result.cells).toEqual([
      { fromRoleId: 'role-raw', toRoleId: 'role-cnc', tripCountPerPeriod: 15 },
      { fromRoleId: 'role-cnc', toRoleId: 'role-raw', tripCountPerPeriod: 3 },
      { fromRoleId: 'role-cnc', toRoleId: 'role-asm', tripCountPerPeriod: 5 },
    ]);
    expect(result.ignoredDiagonal).toBe(2);
    expect(result.ignoredEmptyRows).toBe(1);
    expect(result.ignoredEmptyCells).toBe(1);
    expect(result.headerRoleIds).toEqual(['role-raw', 'role-cnc', 'role-asm']);
  });

  it('同时支持中文名与工位编码匹配', () => {
    const raw = ['\tWH-RAW\tCNC-01', 'WH-RAW\t0\t7'].join('\n');
    const result = parseFromToTsv(raw, roles);
    expect(result.errors).toHaveLength(0);
    expect(result.cells).toEqual([
      { fromRoleId: 'role-raw', toRoleId: 'role-cnc', tripCountPerPeriod: 7 },
    ]);
  });

  it('未知工位名逐行给出中文错误且不产生单元格', () => {
    const raw = ['\t原料库\t未知工位', '原料库\t0\t5', '神秘工位\t2\t3'].join('\n');
    const result = parseFromToTsv(raw, roles);
    expect(result.cells).toHaveLength(0);
    expect(result.errors).toHaveLength(3);
    expect(result.errors[0].row).toBe(1);
    expect(result.errors[0].column).toBe(3);
    expect(result.errors[0].message).toContain('未识别的终点工位名「未知工位」');
    // 表头无法匹配的列若仍带数值，逐行提示，避免静默丢数
    expect(result.errors[1].row).toBe(2);
    expect(result.errors[1].message).toContain('没有可匹配的终点工位表头');
    expect(result.errors[2].row).toBe(3);
    expect(result.errors[2].message).toContain('未识别的起点工位名「神秘工位」');
  });

  it('非数字与负数逐格报错', () => {
    const raw = ['\t原料库', 'CNC 铣削\t-3', '总装\tabc'].join('\n');
    const result = parseFromToTsv(raw, roles);
    expect(result.cells).toHaveLength(0);
    expect(result.errors).toHaveLength(2);
    expect(result.errors[0].message).toContain('不允许负数');
    expect(result.errors[1].message).toContain('不是有效数字');
  });

  it('缺少表头或首列时给出中文错误', () => {
    expect(parseFromToTsv('   \n\t\n', roles).errors[0].message).toContain('未找到表头行');
    const missingFrom = parseFromToTsv(['\t原料库', '\t5'].join('\n'), roles);
    expect(missingFrom.errors[0].message).toContain('缺少起点工位名');
  });

  it('重复工位对与重复表头列均被拦截', () => {
    const duplicated = parseFromToTsv(['\t原料库\t原料库', 'CNC 铣削\t2\t3'].join('\n'), roles);
    expect(duplicated.errors.some((item) => item.message.includes('表头重复出现'))).toBe(true);

    const duplicatePair = parseFromToTsv(
      ['\t原料库\tCNC 铣削', 'CNC 铣削\t1\t0', 'CNC 铣削\t2\t0'].join('\n'),
      roles,
    );
    expect(duplicatePair.errors.some((item) => item.message.includes('重复出现'))).toBe(true);
  });

  it('空白单元格可按跳过或置零处理', () => {
    const raw = ['\t原料库', 'CNC 铣削\t'].join('\n');
    const skipped = parseFromToTsv(raw, roles);
    expect(skipped.cells).toHaveLength(0);
    expect(skipped.ignoredEmptyCells).toBe(1);
    const zeroed = parseFromToTsv(raw, roles, { emptyPolicy: 'zero' });
    expect(zeroed.cells).toEqual([
      { fromRoleId: 'role-cnc', toRoleId: 'role-raw', tripCountPerPeriod: 0 },
    ]);
  });

  it('千分位与空格被容错解析，CRLF 换行不产生脏列', () => {
    const raw = ['\t原料库', 'CNC 铣削\t 1,234 '].join('\r\n');
    const result = parseFromToTsv(raw, roles);
    expect(result.errors).toHaveLength(0);
    expect(result.cells[0].tripCountPerPeriod).toBe(1234);
  });
});

// ---------------------------------------------------------------------------
// 五、#43 文案脱敏
// ---------------------------------------------------------------------------

describe('#43 预检与落盘文案', () => {
  it('业务视角把内部编号替换为中文名，未登记对象给出中文兜底', () => {
    const ctx = { roleNames: { 'role-cnc-01': 'CNC 铣削' }, equipmentNames: {} };
    expect(sanitizeInternalIds('起点工位不存在：role-cnc-01', ctx)).toBe('起点工位不存在：CNC 铣削');
    expect(sanitizeInternalIds('起点工位不存在：role-ghost', ctx)).toBe('起点工位不存在：未登记工位');
    expect(sanitizeInternalIds('搬运设备不存在：eqp-x', ctx)).toBe('搬运设备不存在：未登记设备');
  });

  it('问题项标题与严重度为中文，工程视角保留原始码与路径', () => {
    const issue = {
      code: 'AMBIGUOUS_EXISTING_FLOW',
      severity: 'error',
      path: 'cells/0',
      message: 'role-a→role-b 存在多条匹配记录，请明确搬运设备或核对重复记录。',
    };
    expect(matrixIssueTitle(issue)).toBe('存在多条匹配记录');
    expect(matrixIssueSeverityLabel('error')).toBe('阻断');
    expect(matrixIssueSeverityLabel('warning')).toBe('告警');
    expect(matrixIssueBusinessText(issue, { roleNames: { 'role-a': '原料库', 'role-b': '总装' } })).toBe(
      '原料库→总装 存在多条匹配记录，请明确搬运设备或核对重复记录。',
    );
    expect(matrixIssueEngineeringText(issue)).toContain('AMBIGUOUS_EXISTING_FLOW');
    expect(matrixIssueEngineeringText(issue)).toContain('cells/0');
  });

  it('变更统计与零值策略给出中文摘要', () => {
    expect(matrixSummaryText({ created: 2, updated: 1, zeroed: 0, deleted: 1, unchanged: 3 })).toBe(
      '新增 2 条 · 更新 1 条 · 清零 0 条 · 删除 1 条 · 未变 3 条',
    );
    expect(matrixSummaryText(null)).toBe('新增 0 条 · 更新 0 条 · 清零 0 条 · 删除 0 条 · 未变 0 条');
    expect(zeroPolicyLabel('set_zero')).toContain('置为 0');
    expect(zeroPolicyLabel('delete_draft')).toContain('删除草稿记录');
  });
});
