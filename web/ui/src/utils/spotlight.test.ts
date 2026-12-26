/**
 * 画布聚光灯强高亮纯函数单测（前端体验补丁：流线与热力分析同屏联动）。
 */

import { describe, expect, it } from 'vitest';

import type { HeatmapEntry } from '../api/types';
import {
  DIM_OPACITY,
  FLOW_DIM_OPACITY,
  endpointTag,
  flowBadgeText,
  isEdgeTarget,
  isFlowDimmed,
  isFlowLit,
  isSpotlightActive,
  isSpotlightPair,
  isSpotlightTarget,
  pairBadgeText,
  polylineMidpoint,
  spotlightEndpointTag,
  stationBadgeText,
  stationSpotlight,
  tripsBadgeText,
  type SpotlightFlow,
} from './spotlight';

const flowA: SpotlightFlow = {
  flowId: 'f-a',
  fromRoleId: 'r1',
  toRoleId: 'r2',
  edgePath: ['e1', 'e2'],
};
const flowB: SpotlightFlow = {
  flowId: 'f-b',
  fromRoleId: 'r3',
  toRoleId: 'r4',
  edgePath: ['e3'],
};

const heatEntry: HeatmapEntry = {
  roleId: 'r1',
  roleName: '机加 1',
  outboundIntensity: 120.5,
  inboundIntensity: 80.25,
  totalIntensity: 200.75,
  byCategory: {},
};

describe('聚光灯目标判定', () => {
  it('仅工位 / 通道段 / 流线三类选中参与聚光灯', () => {
    expect(isSpotlightTarget({ type: 'role', id: 'r1' })).toBe(true);
    expect(isSpotlightTarget({ type: 'edge', id: 'e1' })).toBe(true);
    expect(isSpotlightTarget({ type: 'flow', id: 'f-a' })).toBe(true);
    expect(isSpotlightTarget({ type: 'obstacle', id: 'o1' })).toBe(false);
    expect(isSpotlightTarget({ type: 'node', id: 'n1' })).toBe(false);
    expect(isSpotlightTarget(null)).toBe(false);
    expect(isSpotlightTarget(undefined)).toBe(false);
  });
});

describe('流线点亮与压暗', () => {
  it('选中工位：起止任一命中即点亮，其余压暗', () => {
    const selection = { type: 'role', id: 'r2' };
    expect(isFlowLit(flowA, selection)).toBe(true);
    expect(isFlowDimmed(flowA, selection)).toBe(false);
    expect(isFlowLit(flowB, selection)).toBe(false);
    expect(isFlowDimmed(flowB, selection)).toBe(true);
  });

  it('选中通道段：实际路径包含该段才点亮', () => {
    const selection = { type: 'edge', id: 'e2' };
    expect(isFlowLit(flowA, selection)).toBe(true);
    expect(isFlowLit(flowB, selection)).toBe(false);
    expect(isFlowDimmed(flowB, selection)).toBe(true);
  });

  it('选中流线：仅自身点亮', () => {
    const selection = { type: 'flow', id: 'f-b' };
    expect(isFlowLit(flowB, selection)).toBe(true);
    expect(isFlowLit(flowA, selection)).toBe(false);
    expect(isFlowDimmed(flowA, selection)).toBe(true);
  });

  it('无聚光灯选中时不点亮也不压暗（沿用悬停聚焦）', () => {
    expect(isFlowLit(flowA, null)).toBe(false);
    expect(isFlowDimmed(flowA, null)).toBe(false);
  });

  it('edgePath 缺失时选中通道段不点亮', () => {
    const noPath: SpotlightFlow = { flowId: 'f-c', fromRoleId: 'r1', toRoleId: 'r2', edgePath: null };
    expect(isFlowLit(noPath, { type: 'edge', id: 'e1' })).toBe(false);
    expect(isFlowDimmed(noPath, { type: 'edge', id: 'e1' })).toBe(true);
  });
});

describe('工位聚光灯状态', () => {
  it('选中工位：目标 target，其余 dim', () => {
    const selection = { type: 'role', id: 'r1' };
    expect(stationSpotlight('r1', selection)).toBe('target');
    expect(stationSpotlight('r2', selection)).toBe('dim');
  });

  it('选中流线：起止工位 endpoint，其余 dim', () => {
    const selection = { type: 'flow', id: 'f-a' };
    expect(stationSpotlight('r1', selection, flowA)).toBe('endpoint');
    expect(stationSpotlight('r2', selection, flowA)).toBe('endpoint');
    expect(stationSpotlight('r3', selection, flowA)).toBe('dim');
  });

  it('选中通道段或无选中：工位不压暗', () => {
    expect(stationSpotlight('r1', { type: 'edge', id: 'e1' })).toBe('none');
    expect(stationSpotlight('r1', null)).toBe('none');
  });

  it('选中流线但缺少流线数据时不压暗', () => {
    expect(stationSpotlight('r1', { type: 'flow', id: 'f-a' }, null)).toBe('none');
  });
});

describe('通道段与角标文案', () => {
  it('通道段目标判定', () => {
    expect(isEdgeTarget('e1', { type: 'edge', id: 'e1' })).toBe(true);
    expect(isEdgeTarget('e2', { type: 'edge', id: 'e1' })).toBe(false);
    expect(isEdgeTarget('e1', { type: 'role', id: 'r1' })).toBe(false);
    expect(isEdgeTarget('e1', null)).toBe(false);
  });

  it('工位数据牌：合计 X · 出 Y / 入 Z', () => {
    expect(stationBadgeText(heatEntry)).toBe('合计 200.75 · 出 120.50 / 入 80.25');
    expect(stationBadgeText(null)).toBeNull();
    expect(stationBadgeText(undefined)).toBeNull();
  });

  it('车次牌与起止角标', () => {
    expect(tripsBadgeText(12)).toBe('车次 12');
    expect(tripsBadgeText(null)).toBe('车次 0');
    expect(endpointTag('r1', flowA)).toBe('起');
    expect(endpointTag('r2', flowA)).toBe('终');
    expect(endpointTag('r3', flowA)).toBeNull();
    expect(endpointTag('r1', null)).toBeNull();
  });
});

describe('压暗透明度只引用语义令牌', () => {
  it('组件与 SVG 内不得写死色值或透明度', () => {
    expect(DIM_OPACITY).toBe('var(--focus-dim-opacity)');
    expect(FLOW_DIM_OPACITY).toBe('var(--focus-flow-dim-opacity)');
    expect(DIM_OPACITY).not.toMatch(/#[0-9a-fA-F]/);
    expect(FLOW_DIM_OPACITY).not.toMatch(/#[0-9a-fA-F]/);
  });
});

describe('流线数值牌（第三方审计 P2-06）', () => {
  it('可达流线给出强度与实际距离', () => {
    expect(flowBadgeText({ intensity: 120.5, reachable: true, actualDistanceM: 86.34 })).toBe(
      '强度 120.5 · 实际 86.3 m',
    );
  });

  it('不可达流线显示「断路」，不展示距离', () => {
    expect(flowBadgeText({ intensity: 3, reachable: false, actualDistanceM: 0 })).toBe('强度 3.0 · 断路');
  });

  it('缺失流线返回空串', () => {
    expect(flowBadgeText(null)).toBe('');
    expect(flowBadgeText(undefined)).toBe('');
  });
});

describe('折线中点（数值牌定位）', () => {
  it('按弧长取中点', () => {
    expect(polylineMidpoint([{ x: 0, y: 0 }, { x: 10, y: 0 }])).toEqual({ x: 5, y: 0 });
    expect(polylineMidpoint([{ x: 0, y: 0 }, { x: 4, y: 0 }, { x: 4, y: 6 }])).toEqual({ x: 4, y: 1 });
  });

  it('空数组返回 null，单点原样返回', () => {
    expect(polylineMidpoint([])).toBeNull();
    expect(polylineMidpoint([{ x: 3, y: 4 }])).toEqual({ x: 3, y: 4 });
  });

  it('退化折线（总长为 0）回退首点', () => {
    expect(polylineMidpoint([{ x: 1, y: 1 }, { x: 1, y: 1 }])).toEqual({ x: 1, y: 1 });
  });
});

describe('起止工位对聚光灯（阶段 5A-2）', () => {
  const pairSelection = { type: 'pair', id: 'r1->r2', fromRoleId: 'r1', toRoleId: 'r2' };
  const pairFlows = [
    { flowId: 'f-a', fromRoleId: 'r1', toRoleId: 'r2', intensity: 12.5 },
    { flowId: 'f-a2', fromRoleId: 'r1', toRoleId: 'r2', intensity: 7.5 },
    { flowId: 'f-rev', fromRoleId: 'r2', toRoleId: 'r1', intensity: 100 },
    { flowId: 'f-b', fromRoleId: 'r3', toRoleId: 'r4', intensity: 1 },
  ];

  it('pair 选中参与聚光灯但不进入既有三类目标', () => {
    expect(isSpotlightPair(pairSelection)).toBe(true);
    expect(isSpotlightActive(pairSelection)).toBe(true);
    expect(isSpotlightTarget(pairSelection)).toBe(false);
  });

  it('缺起止字段时不视为 pair 且不触发聚光灯', () => {
    expect(isSpotlightPair({ type: 'pair', id: '' })).toBe(false);
    expect(isSpotlightActive({ type: 'pair', id: '' })).toBe(false);
    expect(isFlowDimmed(pairFlows[3], { type: 'pair', id: '' })).toBe(false);
  });

  it('仅点亮方向精确匹配的流线，反向与无关流线压暗', () => {
    expect(isFlowLit(pairFlows[0], pairSelection)).toBe(true);
    expect(isFlowLit(pairFlows[1], pairSelection)).toBe(true);
    expect(isFlowLit(pairFlows[2], pairSelection)).toBe(false);
    expect(isFlowDimmed(pairFlows[2], pairSelection)).toBe(true);
    expect(isFlowDimmed(pairFlows[3], pairSelection)).toBe(true);
  });

  it('起止工位为 endpoint，其余工位 dim', () => {
    expect(stationSpotlight('r1', pairSelection)).toBe('endpoint');
    expect(stationSpotlight('r2', pairSelection)).toBe('endpoint');
    expect(stationSpotlight('r3', pairSelection)).toBe('dim');
  });

  it('端点角标按起 / 终区分', () => {
    expect(spotlightEndpointTag('r1', pairSelection)).toBe('起');
    expect(spotlightEndpointTag('r2', pairSelection)).toBe('终');
    expect(spotlightEndpointTag('r3', pairSelection)).toBeNull();
  });

  it('聚合牌：共 N 条 · 总强度 X.X（反向流线不计入）', () => {
    expect(pairBadgeText(pairFlows, pairSelection)).toBe('共 2 条 · 总强度 20.0');
    expect(pairBadgeText([], pairSelection)).toBeNull();
    expect(pairBadgeText(pairFlows, { type: 'flow', id: 'f-a' })).toBeNull();
  });

  it('单条流线选中时端点角标沿用流线口径', () => {
    expect(spotlightEndpointTag('r1', { type: 'flow', id: 'f-a' }, flowA)).toBe('起');
    expect(spotlightEndpointTag('r2', { type: 'flow', id: 'f-a' }, flowA)).toBe('终');
  });
});
