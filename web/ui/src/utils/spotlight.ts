/**
 * 画布聚光灯强高亮纯函数（前端体验补丁：流线与热力分析同屏联动）。
 *
 * 全部为无副作用纯函数，便于 vitest 直接覆盖；组件只负责把判定结果落到 SVG 上。
 * 压暗与描边一律返回 tokens.css 中的语义令牌字符串，组件与 SVG 内禁止硬编码色值。
 */

import type { HeatmapEntry } from '../api/types';
import { fmt } from './labels';

/** 参与聚光灯的三类选中对象（其余选中类型不触发聚光灯） */
export type SpotlightKind = 'role' | 'edge' | 'flow';

export interface SpotlightTarget {
  type: SpotlightKind;
  id: string;
}

/** 判定所需的最小流线字段（真实入参为后端 FlowEvaluation） */
export interface SpotlightFlow {
  flowId: string;
  fromRoleId: string;
  toRoleId: string;
  edgePath?: string[] | null;
}

/** 非目标对象压暗透明度（工位 / 障碍等实体） */
export const DIM_OPACITY = 'var(--focus-dim-opacity)';
/** 无关流线压暗透明度 */
export const FLOW_DIM_OPACITY = 'var(--focus-flow-dim-opacity)';

export function isSpotlightTarget(
  selection: { type: string; id: string } | null | undefined,
): selection is SpotlightTarget {
  if (!selection) return false;
  return selection.type === 'role' || selection.type === 'edge' || selection.type === 'flow';
}

/** 流线是否被当前聚光灯点亮：工位看起止、通道段看实际路径、流线看自身 */
export function isFlowLit(
  flow: SpotlightFlow,
  selection: { type: string; id: string } | null | undefined,
): boolean {
  if (!isSpotlightTarget(selection)) return false;
  if (selection.type === 'flow') return flow.flowId === selection.id;
  if (selection.type === 'role') {
    return flow.fromRoleId === selection.id || flow.toRoleId === selection.id;
  }
  return (flow.edgePath ?? []).includes(selection.id);
}

/** 无关流线是否压暗：存在聚光灯选中且本流线未被点亮 */
export function isFlowDimmed(
  flow: SpotlightFlow,
  selection: { type: string; id: string } | null | undefined,
): boolean {
  return isSpotlightTarget(selection) && !isFlowLit(flow, selection);
}

export type StationSpotlight = 'target' | 'endpoint' | 'dim' | 'none';

/**
 * 工位聚光灯状态：
 * - 选中工位：目标工位为 target，其余一律 dim；
 * - 选中流线：起止工位为 endpoint（贴「起」「终」角标），非端点工位 dim；
 * - 选中通道段或无选中：none（不压暗工位）。
 */
export function stationSpotlight(
  roleId: string,
  selection: { type: string; id: string } | null | undefined,
  focusFlow?: SpotlightFlow | null,
): StationSpotlight {
  if (!isSpotlightTarget(selection)) return 'none';
  if (selection.type === 'role') return selection.id === roleId ? 'target' : 'dim';
  if (selection.type === 'flow') {
    if (!focusFlow) return 'none';
    if (focusFlow.fromRoleId === roleId || focusFlow.toRoleId === roleId) return 'endpoint';
    return 'dim';
  }
  return 'none';
}

/** 通道段是否为当前聚光灯目标 */
export function isEdgeTarget(
  edgeId: string,
  selection: { type: string; id: string } | null | undefined,
): boolean {
  return isSpotlightTarget(selection) && selection.type === 'edge' && selection.id === edgeId;
}

/** 工位数据牌文案：合计 X · 出 Y / 入 Z（数值取自后端 evaluation.heatmapSummary） */
export function stationBadgeText(entry: HeatmapEntry | null | undefined): string | null {
  if (!entry) return null;
  return `合计 ${fmt(entry.totalIntensity, 2)} · 出 ${fmt(entry.outboundIntensity, 2)} / 入 ${fmt(entry.inboundIntensity, 2)}`;
}

/** 通道段车次牌文案 */
export function tripsBadgeText(trips: number | null | undefined): string {
  return `车次 ${fmt(trips ?? 0, 0)}`;
}

/** 流线数值牌文案：强度 X · 实际 Y m（不可达时显示「断路」） */
export interface SpotlightFlowMetric {
  intensity: number;
  reachable: boolean;
  actualDistanceM: number;
}

export function flowBadgeText(flow: SpotlightFlowMetric | null | undefined): string {
  if (!flow) return '';
  const distance = flow.reachable ? `实际 ${fmt(flow.actualDistanceM, 1)} m` : '断路';
  return `强度 ${fmt(flow.intensity, 1)} · ${distance}`;
}

/** 折线中点（按弧长取一半；点数不足 2 时返回唯一点或 null） */
export function polylineMidpoint(
  points: ReadonlyArray<{ x: number; y: number }>,
): { x: number; y: number } | null {
  if (points.length === 0) return null;
  if (points.length === 1) return { x: points[0].x, y: points[0].y };
  const lengths: number[] = [];
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const dx = points[index].x - points[index - 1].x;
    const dy = points[index].y - points[index - 1].y;
    const length = Math.hypot(dx, dy);
    lengths.push(length);
    total += length;
  }
  if (total <= 0) return { x: points[0].x, y: points[0].y };
  let remain = total / 2;
  for (let index = 0; index < lengths.length; index += 1) {
    if (remain <= lengths[index]) {
      const ratio = lengths[index] > 0 ? remain / lengths[index] : 0;
      return {
        x: points[index].x + (points[index + 1].x - points[index].x) * ratio,
        y: points[index].y + (points[index + 1].y - points[index].y) * ratio,
      };
    }
    remain -= lengths[index];
  }
  const last = points[points.length - 1];
  return { x: last.x, y: last.y };
}

/** 流线端点角标：起点为「起」，终点为「终」，其余为 null */
export function endpointTag(
  roleId: string,
  focusFlow: SpotlightFlow | null | undefined,
): '起' | '终' | null {
  if (!focusFlow) return null;
  if (focusFlow.fromRoleId === roleId) return '起';
  if (focusFlow.toRoleId === roleId) return '终';
  return null;
}
