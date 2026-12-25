import type { AisleEdge, Layout2D } from '../api/types';

/**
 * 走廊骨架（aisleGraph）草稿编辑的纯函数集合（阶段 4A-2）。
 * 全部「不修改入参、返回新对象」，便于单测与撤回栈比对。
 * 约束对齐冻结 layout_2d.schema.json：边两端必须指向存在的节点，
 * allowedModes 至少保留 1 项（minItems: 1），widthM / costMultiplier 必须大于 0。
 */

function round3(value: number): number {
  return Math.round(value * 1000) / 1000;
}

/** 与指定节点相连的走廊（边）数量，用于删除节点前的二次确认提示 */
export function countConnectedEdges(layout: Layout2D, nodeId: string): number {
  return layout.aisleGraph.edges.filter(
    (edge) => edge.fromNodeId === nodeId || edge.toNodeId === nodeId,
  ).length;
}

/** 悬空边数量：两端指向不存在节点的边。删除节点后必须为 0。 */
export function countDanglingEdges(layout: Layout2D): number {
  const nodeIds = new Set(layout.aisleGraph.nodes.map((node) => node.nodeId));
  return layout.aisleGraph.edges.filter(
    (edge) => !nodeIds.has(edge.fromNodeId) || !nodeIds.has(edge.toNodeId),
  ).length;
}

/** 按两端节点当前坐标重算与该节点相连的走廊长度（节点拖动 / 改坐标后调用） */
export function recomputeConnectedEdgeLengths(layout: Layout2D, nodeId: string): Layout2D {
  const byId = new Map(layout.aisleGraph.nodes.map((node) => [node.nodeId, node]));
  if (!byId.has(nodeId)) return layout;
  return {
    ...layout,
    aisleGraph: {
      ...layout.aisleGraph,
      edges: layout.aisleGraph.edges.map((edge) => {
        if (edge.fromNodeId !== nodeId && edge.toNodeId !== nodeId) return edge;
        const from = byId.get(edge.fromNodeId);
        const to = byId.get(edge.toNodeId);
        if (!from || !to) return edge;
        return { ...edge, lengthM: round3(Math.hypot(to.x - from.x, to.y - from.y)) };
      }),
    },
  };
}

/** 删除节点并同步清理其相连走廊，返回新布局与被移除的走廊数量（不留悬空引用） */
export function removeAisleNode(
  layout: Layout2D,
  nodeId: string,
): { layout: Layout2D; removedEdgeCount: number } {
  const removedEdgeCount = countConnectedEdges(layout, nodeId);
  return {
    layout: {
      ...layout,
      aisleGraph: {
        nodes: layout.aisleGraph.nodes.filter((node) => node.nodeId !== nodeId),
        edges: layout.aisleGraph.edges.filter(
          (edge) => edge.fromNodeId !== nodeId && edge.toNodeId !== nodeId,
        ),
      },
    },
    removedEdgeCount,
  };
}

/** 删除单条走廊（边），节点保持不动 */
export function removeAisleEdge(layout: Layout2D, edgeId: string): Layout2D {
  return {
    ...layout,
    aisleGraph: {
      ...layout.aisleGraph,
      edges: layout.aisleGraph.edges.filter((edge) => edge.edgeId !== edgeId),
    },
  };
}

/**
 * 勾选 / 取消某通行方式。
 * 取消最后一项时返回 rejected=true 且原边不变，避免违反 Schema 的 minItems: 1。
 */
export function toggleEdgeMode(
  edge: AisleEdge,
  mode: string,
): { edge: AisleEdge; rejected: boolean } {
  const exists = edge.allowedModes.includes(mode);
  if (exists && edge.allowedModes.length <= 1) {
    return { edge, rejected: true };
  }
  return {
    edge: {
      ...edge,
      allowedModes: exists
        ? edge.allowedModes.filter((item) => item !== mode)
        : [...edge.allowedModes, mode],
    },
    rejected: false,
  };
}

/** 翻转走廊方向：对调起止节点（长度、净宽、通行方式等保持不变） */
export function flipEdgeDirection(edge: AisleEdge): AisleEdge {
  return { ...edge, fromNodeId: edge.toNodeId, toNodeId: edge.fromNodeId };
}
