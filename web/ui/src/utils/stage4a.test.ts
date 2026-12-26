/**
 * 阶段 4A-2 前端纯函数单测：走廊骨架编辑、业务视角槽位标签，
 * 以及收尾补丁的 CDM_UNS 预检汇总计数回退与覆盖率集合名中文化。
 * 覆盖：删节点连带清边（0 悬空引用）、通行方式至少保留 1 项、slot-* 业务视角中文标签、
 * CDM_UNS summary 缺计数时回退 coverage.mappedCounts、集合名中文映射。
 */

import { describe, expect, it } from 'vitest';

import type { AisleEdge, CoverageReport, Layout2D } from '../api/types';
import {
  countConnectedEdges,
  countDanglingEdges,
  flipEdgeDirection,
  recomputeConnectedEdgeLengths,
  removeAisleEdge,
  removeAisleNode,
  toggleEdgeMode,
} from './aisleEditing';
import {
  cdmCollectionText,
  cdmFieldText,
  coverageCollectionText,
  importPreviewCounts,
  slotBusinessLabel,
} from './labels';

function makeLayout(): Layout2D {
  return {
    viewDomain: 'layout_2d',
    schemaVersion: '1.0.0',
    coordinateSystem: {
      unit: 'm',
      handedness: 'right',
      rotationPositive: 'ccw',
      originLabel: '厂房左下角',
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
        { nodeId: 'n1', label: '西门', x: 2, y: 12, nodeType: 'door' },
        { nodeId: 'n2', label: '中段交叉口', x: 20, y: 12, nodeType: 'intersection' },
        { nodeId: 'n3', label: '东门', x: 38, y: 12, nodeType: 'door' },
      ],
      edges: [
        {
          edgeId: 'e1',
          label: '西段主通道',
          fromNodeId: 'n1',
          toNodeId: 'n2',
          lengthM: 18,
          widthM: 3,
          allowedModes: ['forklift', 'manual_cart'],
          oneWay: false,
          costMultiplier: 1,
        },
        {
          edgeId: 'e2',
          label: '东段主通道',
          fromNodeId: 'n2',
          toNodeId: 'n3',
          lengthM: 18,
          widthM: 3,
          allowedModes: ['forklift'],
          oneWay: true,
          costMultiplier: 1,
        },
      ],
    },
  };
}

describe('走廊节点删除（连带清理关联边）', () => {
  it('删除中间节点后同步移除相连走廊，且不留悬空引用', () => {
    const layout = makeLayout();
    expect(countConnectedEdges(layout, 'n2')).toBe(2);

    const { layout: next, removedEdgeCount } = removeAisleNode(layout, 'n2');

    expect(removedEdgeCount).toBe(2);
    expect(next.aisleGraph.nodes.map((node) => node.nodeId)).toEqual(['n1', 'n3']);
    expect(next.aisleGraph.edges).toHaveLength(0);
    expect(countDanglingEdges(next)).toBe(0);
  });

  it('删除端点节点只移除其相连的一条走廊，其余走廊保持不变', () => {
    const layout = makeLayout();
    const { layout: next, removedEdgeCount } = removeAisleNode(layout, 'n1');

    expect(removedEdgeCount).toBe(1);
    expect(next.aisleGraph.nodes.map((node) => node.nodeId)).toEqual(['n2', 'n3']);
    expect(next.aisleGraph.edges.map((edge) => edge.edgeId)).toEqual(['e2']);
    expect(countDanglingEdges(next)).toBe(0);
  });

  it('纯函数不修改入参（撤回栈可安全比对）', () => {
    const layout = makeLayout();
    const snapshot = JSON.stringify(layout);
    removeAisleNode(layout, 'n2');
    removeAisleEdge(layout, 'e1');
    recomputeConnectedEdgeLengths(layout, 'n2');
    expect(JSON.stringify(layout)).toBe(snapshot);
  });

  it('删除单条走廊不影响节点与其他走廊', () => {
    const layout = makeLayout();
    const next = removeAisleEdge(layout, 'e1');
    expect(next.aisleGraph.edges.map((edge) => edge.edgeId)).toEqual(['e2']);
    expect(next.aisleGraph.nodes).toHaveLength(3);
    expect(countDanglingEdges(next)).toBe(0);
  });
});

describe('走廊边通行方式（Schema minItems: 1 保护）', () => {
  const singleModeEdge: AisleEdge = {
    edgeId: 'e2',
    fromNodeId: 'n2',
    toNodeId: 'n3',
    lengthM: 18,
    widthM: 3,
    allowedModes: ['forklift'],
    oneWay: true,
    costMultiplier: 1,
  };

  it('取消最后一种通行方式被拒绝且边保持不变', () => {
    const result = toggleEdgeMode(singleModeEdge, 'forklift');
    expect(result.rejected).toBe(true);
    expect(result.edge).toBe(singleModeEdge);
    expect(result.edge.allowedModes).toEqual(['forklift']);
  });

  it('多种通行方式时可取消其中一项', () => {
    const multi: AisleEdge = { ...singleModeEdge, allowedModes: ['forklift', 'manual_cart'] };
    const result = toggleEdgeMode(multi, 'forklift');
    expect(result.rejected).toBe(false);
    expect(result.edge.allowedModes).toEqual(['manual_cart']);
    expect(multi.allowedModes).toEqual(['forklift', 'manual_cart']);
  });

  it('新增通行方式追加到列表末尾', () => {
    const result = toggleEdgeMode(singleModeEdge, 'pedestrian');
    expect(result.rejected).toBe(false);
    expect(result.edge.allowedModes).toEqual(['forklift', 'pedestrian']);
  });
});

describe('走廊长度重算与方向翻转', () => {
  it('节点坐标变化后重算相连走廊长度', () => {
    const layout = makeLayout();
    const moved: Layout2D = {
      ...layout,
      aisleGraph: {
        ...layout.aisleGraph,
        nodes: layout.aisleGraph.nodes.map((node) =>
          node.nodeId === 'n2' ? { ...node, x: 20, y: 16 } : node,
        ),
      },
    };
    const next = recomputeConnectedEdgeLengths(moved, 'n2');
    const [e1, e2] = next.aisleGraph.edges;
    // n1(2,12) → n2(20,16)：√(18² + 4²) ≈ 18.439
    expect(e1.lengthM).toBeCloseTo(Math.hypot(18, 4), 3);
    // n2(20,16) → n3(38,12)：同样为 √(18² + 4²)
    expect(e2.lengthM).toBeCloseTo(Math.hypot(18, 4), 3);
  });

  it('翻转方向只对调起止节点，其余属性不变', () => {
    const layout = makeLayout();
    const edge = layout.aisleGraph.edges[1];
    const flipped = flipEdgeDirection(edge);
    expect(flipped.fromNodeId).toBe(edge.toNodeId);
    expect(flipped.toNodeId).toBe(edge.fromNodeId);
    expect(flipped.lengthM).toBe(edge.lengthM);
    expect(flipped.widthM).toBe(edge.widthM);
    expect(flipped.allowedModes).toEqual(edge.allowedModes);
    expect(flipped.oneWay).toBe(edge.oneWay);
  });
});

describe('寻优页候选槽位业务视角脱敏', () => {
  it('业务视角按序号给出中文标签，不裸露 slot-* 内部编号', () => {
    expect(slotBusinessLabel(0)).toBe('候选槽位 1');
    expect(slotBusinessLabel(1)).toBe('候选槽位 2');
    expect(slotBusinessLabel(9)).toBe('候选槽位 10');
    expect(slotBusinessLabel(0)).not.toContain('slot-');
  });
});

describe('CDM_UNS 预检汇总计数回退与覆盖率集合名中文化', () => {
  it('summary 缺 5 项计数时回退读 coverage.mappedCounts，集合名按中文业务名展示', () => {
    // 与真实 CDM_UNS 预检响应同形：summary 不含 roleCount 等 5 项，coverage 给出映射条数
    const coverage: CoverageReport = {
      sourceStandard: 'ISA-95 / CDM_UNS',
      mappedCounts: {
        manufacturingRoles: 3,
        physicalAssets: 1,
        bopRoutes: 1,
        operationDefinitions: 2,
        materialDefinitions: 1,
        handlingEquipmentProfiles: 1,
        materialFlowSpecs: 1,
        spatialConstraintRules: 1,
        zoneObservations: 0,
        evaluatorProfiles: 0,
        canonicalRelations: 0,
      },
      defaultedFields: ['bopRoutes.flowFactor'],
      skippedCollections: [],
      skippedItems: [],
      ignoredFields: ['equipment.extraVendorField'],
      stagedRoleIds: ['role-qa-final'],
    };

    expect(importPreviewCounts({ errorCount: 0, warningCount: 0 }, coverage)).toEqual({
      roleCount: 3,
      materialCount: 1,
      equipmentCount: 1,
      flowCount: 1,
      ruleCount: 1,
    });

    // Excel 台账导入仍以 summary 为准，不被 coverage 覆盖
    expect(
      importPreviewCounts(
        { roleCount: 3, materialCount: 1, equipmentCount: 2, flowCount: 2, ruleCount: 1 },
        null,
      ),
    ).toEqual({ roleCount: 3, materialCount: 1, equipmentCount: 2, flowCount: 2, ruleCount: 1 });

    // 两者皆缺时兜底 0
    expect(importPreviewCounts(null, null)).toEqual({
      roleCount: 0,
      materialCount: 0,
      equipmentCount: 0,
      flowCount: 0,
      ruleCount: 0,
    });

    // 集合名中文化：业务视角纯中文；工程视角附英文原名；未登记集合保持原样（绝不静默丢弃）
    expect(coverageCollectionText('manufacturingRoles')).toBe('工位与区域');
    expect(coverageCollectionText('materialFlowSpecs')).toBe('物料流线');
    expect(coverageCollectionText('spatialConstraintRules')).toBe('空间约束规则');
    expect(coverageCollectionText('manufacturingRoles', true)).toBe('工位与区域（manufacturingRoles）');
    expect(coverageCollectionText('toolSpecificExtension')).toBe('toolSpecificExtension');
  });
});

describe('第三方审计 P2-03：CDM_UNS 预检字段与集合中文化', () => {
  it('审计点名的字段路径给出中文业务表述', () => {
    expect(cdmFieldText('equipment.heightM')).toBe('设备高度');
    expect(cdmFieldText('equipment.hierarchyScope.enterprise')).toBe('设备层级（企业）');
    expect(cdmFieldText('equipment.hierarchyScope.site')).toBe('设备层级（厂区）');
    expect(cdmFieldText('equipment.hierarchyScope.area')).toBe('设备层级（区域）');
    expect(cdmFieldText('equipment.hierarchyScope.workCenter')).toBe('设备层级（工作中心）');
    expect(cdmFieldText('equipment.hierarchyScope.workUnit')).toBe('设备层级（工作单元）');
    expect(cdmFieldText('materialFlowSpecs.flowFactor')).toBe('流线流量系数');
    expect(cdmFieldText('materialFlows.flowFactor')).toBe('流线流量系数');
  });

  it('未知路径回退中文可读形式，业务视角绝不直出英文点分代码键', () => {
    for (const path of [
      'equipment.extraVendorField',
      'workUnits.mysteryKey.subKey',
      'safetyRules.legacyFlag',
      '',
    ]) {
      const text = cdmFieldText(path);
      expect(text).not.toMatch(/[A-Za-z]/);
      expect(text).toBe('未登记字段');
    }
  });

  it('已登记的多段路径按片段给出中文，不泄漏英文键', () => {
    expect(cdmFieldText('equipment.footprint.widthM')).toBe('设备 · 占地 · 宽度');
    expect(cdmFieldText('materialHandlingEquipment.transportMode')).toBe('搬运设备搬运方式');
    expect(cdmFieldText('constraints.minDistanceM')).toBe('约束规则最小净距');
  });

  it('工程视角附原始字段路径，便于与上游快照逐项核对', () => {
    expect(cdmFieldText('equipment.heightM', true)).toBe('设备高度（equipment.heightM）');
    expect(cdmFieldText('equipment.extraVendorField', true)).toBe(
      '未登记字段（equipment.extraVendorField）',
    );
  });

  it('集合名中文化：未识别集合回退中文统称，不直出英文键', () => {
    expect(cdmCollectionText('equipment')).toBe('设备');
    expect(cdmCollectionText('fromToTrips')).toBe('起止频次流线');
    expect(cdmCollectionText('vendorExtensions')).toBe('未识别集合');
    expect(cdmCollectionText('vendorExtensions', true)).toBe('未识别集合（vendorExtensions）');
  });
});
