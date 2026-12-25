/**
 * 坐标系转换单一来源（世界坐标 ↔ 屏幕坐标、局部旋转、视口适配）。
 *
 * 世界坐标遵循契约：右手系 SI，原点在厂房左下角，+Y 向北，逆时针为正旋转角。
 * 屏幕坐标为 SVG 像素坐标，+Y 向下，因此 Y 轴必须翻转。
 * 组件内禁止再自行实现任何坐标换算。
 */

export interface Point {
  x: number;
  y: number;
}

export interface Viewport {
  originX: number;
  originY: number;
  scale: number;
}

export interface BBox {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

/** 世界坐标 → 屏幕坐标 */
export function worldToScreen(vp: Viewport, wx: number, wy: number): Point {
  return { x: vp.originX + wx * vp.scale, y: vp.originY - wy * vp.scale };
}

/** 屏幕坐标 → 世界坐标 */
export function screenToWorld(vp: Viewport, sx: number, sy: number): Point {
  return { x: (sx - vp.originX) / vp.scale, y: (vp.originY - sy) / vp.scale };
}

/** 局部坐标绕原点逆时针旋转 rotationDeg 度（不产生镜像） */
export function rotateLocal(lx: number, ly: number, rotationDeg: number): Point {
  const rad = ((rotationDeg || 0) * Math.PI) / 180;
  const c = Math.cos(rad);
  const s = Math.sin(rad);
  return { x: lx * c - ly * s, y: lx * s + ly * c };
}

/** 工位外轮廓（局部多边形）→ 世界坐标多边形 */
export function worldPolygon(
  polygon: Point[],
  posX: number,
  posY: number,
  rotationDeg: number,
): Point[] {
  return polygon.map((vertex) => {
    const rotated = rotateLocal(vertex.x, vertex.y, rotationDeg);
    return { x: posX + rotated.x, y: posY + rotated.y };
  });
}

/** 工位端口（局部坐标）→ 世界坐标点 */
export function worldPortPoint(
  posX: number,
  posY: number,
  rotationDeg: number,
  localX: number,
  localY: number,
): Point {
  const rotated = rotateLocal(localX, localY, rotationDeg);
  return { x: posX + rotated.x, y: posY + rotated.y };
}

export function polygonCentroid(points: Point[]): Point {
  if (points.length === 0) return { x: 0, y: 0 };
  const sum = points.reduce((acc, p) => ({ x: acc.x + p.x, y: acc.y + p.y }), { x: 0, y: 0 });
  return { x: sum.x / points.length, y: sum.y / points.length };
}

export function rectBBox(points: Point[]): BBox {
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  return {
    minX: Math.min(...xs),
    maxX: Math.max(...xs),
    minY: Math.min(...ys),
    maxY: Math.max(...ys),
  };
}

/** 多边形有向面积（>0 表示逆时针），用于校验旋转未引入镜像 */
export function signedArea(points: Point[]): number {
  let area = 0;
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    area += a.x * b.y - b.x * a.y;
  }
  return area / 2;
}

/** 0.5m 网格吸附（按住 Alt 时由调用方跳过） */
export function snapToGrid(value: number, step = 0.5): number {
  return Math.round(value / step) * step;
}

export function distance(a: Point, b: Point): number {
  return Math.hypot(b.x - a.x, b.y - a.y);
}

/**
 * 视口适配：把世界包围盒等比放进舞台可用区域并居中。
 * pad 用于避让悬浮 KPI 卡、底部工具条与图例。
 */
export function fitViewport(
  bbox: BBox,
  stageWidth: number,
  stageHeight: number,
  pad: { left: number; right: number; top: number; bottom: number },
): Viewport {
  const availW = Math.max(200, stageWidth - pad.left - pad.right);
  const availH = Math.max(150, stageHeight - pad.top - pad.bottom);
  const worldW = Math.max(1e-6, bbox.maxX - bbox.minX);
  const worldH = Math.max(1e-6, bbox.maxY - bbox.minY);
  const scale = Math.min(availW / worldW, availH / worldH);
  const drawnW = worldW * scale;
  const drawnH = worldH * scale;
  return {
    scale,
    originX: pad.left + (availW - drawnW) / 2 - bbox.minX * scale,
    originY: pad.top + (availH + drawnH) / 2 + bbox.minY * scale,
  };
}

/** 以屏幕点为锚缩放（滚轮缩放用），保持光标下的世界坐标不变 */
export function zoomAt(vp: Viewport, sx: number, sy: number, factor: number): Viewport {
  const anchor = screenToWorld(vp, sx, sy);
  const scale = Math.min(220, Math.max(3, vp.scale * factor));
  return {
    scale,
    originX: sx - anchor.x * scale,
    originY: sy + anchor.y * scale,
  };
}
