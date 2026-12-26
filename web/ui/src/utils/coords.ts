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

/* ---------------------------------------------------------------------------
   底图垫图两点校准（阶段 4A-2）
   相似变换：世界坐标 W = s · R(θ) · (px, -py) + t
   —— 像素 Y 轴向下、世界 Y 轴向上，故先做像素 Y 翻转；
   两点确定唯一比例尺 s（米/像素）、旋转角 θ 与平移量 t。
   --------------------------------------------------------------------------- */

export interface CalibrationPoint {
  pixelX: number;
  pixelY: number;
  worldX: number;
  worldY: number;
}

/** SVG matrix(a b c d e f)：屏幕坐标 = (a·x + c·y + e, b·x + d·y + f) */
export interface AffineMatrix {
  a: number;
  b: number;
  c: number;
  d: number;
  e: number;
  f: number;
}

export interface BackgroundTransform {
  /** 比例尺：1 像素对应多少米 */
  metersPerPixel: number;
  /** 旋转角（弧度，世界坐标系内逆时针为正） */
  rotationRad: number;
  /** 平移量（世界坐标，米） */
  translateX: number;
  translateY: number;
  /** 底图在世界中覆盖的尺寸（米，按比例尺与像素宽高） */
  worldWidthM: number;
  worldHeightM: number;
  /** 当前视口下渲染 <image> 所需的仿射矩阵（未传 viewport 时为世界坐标系矩阵） */
  matrix: AffineMatrix;
}

export type BackgroundTransformResult =
  | { ok: true; transform: BackgroundTransform }
  | { ok: false; error: string };

/** 像素距离下限：两点过近时比例尺不可靠，拒绝校准 */
const MIN_PIXEL_DISTANCE = 10;
/** 世界距离下限（米）：两点重合时方向不可定，拒绝校准 */
const MIN_WORLD_DISTANCE = 0.01;

function toMatrixString(m: AffineMatrix): string {
  return `matrix(${m.a} ${m.b} ${m.c} ${m.d} ${m.e} ${m.f})`;
}

/** 由两点标定求相似变换；pixel ↔ world 往返互逆 */
export function computeBackgroundTransform(
  points: [CalibrationPoint, CalibrationPoint] | CalibrationPoint[],
  imageWidthPx: number,
  imageHeightPx: number,
  vp?: Viewport,
): BackgroundTransformResult {
  if (!Array.isArray(points) || points.length !== 2) {
    return { ok: false, error: '需要恰好 2 个标定点' };
  }
  const [p1, p2] = points as [CalibrationPoint, CalibrationPoint];
  const pixelDistance = Math.hypot(p2.pixelX - p1.pixelX, p2.pixelY - p1.pixelY);
  if (!Number.isFinite(pixelDistance) || pixelDistance < MIN_PIXEL_DISTANCE) {
    return { ok: false, error: '两个标定点在图像上相距过近（需 ≥ 10 像素），请重新点选' };
  }
  const worldDistance = Math.hypot(p2.worldX - p1.worldX, p2.worldY - p1.worldY);
  if (!Number.isFinite(worldDistance) || worldDistance <= MIN_WORLD_DISTANCE) {
    return { ok: false, error: '两个标定点的真实距离过小（需 > 0.01 米），请检查世界坐标' };
  }
  if (!(imageWidthPx > 0) || !(imageHeightPx > 0)) {
    return { ok: false, error: '底图尺寸无效，无法计算比例尺' };
  }

  const metersPerPixel = worldDistance / pixelDistance;
  // 像素向量先做 Y 翻转，再与世界向量求夹角差
  const dPx = p2.pixelX - p1.pixelX;
  const dPy = -(p2.pixelY - p1.pixelY);
  const dWx = p2.worldX - p1.worldX;
  const dWy = p2.worldY - p1.worldY;
  const rotationRad = Math.atan2(dWy, dWx) - Math.atan2(dPy, dPx);
  const cos = Math.cos(rotationRad);
  const sin = Math.sin(rotationRad);

  // W = s·R·p̃ + t，其中 p̃ = (px, -py)
  const translateX = p1.worldX - metersPerPixel * (cos * p1.pixelX + sin * p1.pixelY);
  const translateY = p1.worldY - metersPerPixel * (sin * p1.pixelX - cos * p1.pixelY);

  // 世界 → 屏幕：screen = (originX + W.x·scale, originY − W.y·scale)
  const scale = vp ? vp.scale : 1;
  const originX = vp ? vp.originX : 0;
  const originY = vp ? vp.originY : 0;
  const matrix: AffineMatrix = {
    a: scale * metersPerPixel * cos,
    b: -scale * metersPerPixel * sin,
    c: scale * metersPerPixel * sin,
    d: scale * metersPerPixel * cos,
    e: originX + scale * translateX,
    f: originY - scale * translateY,
  };

  return {
    ok: true,
    transform: {
      metersPerPixel,
      rotationRad,
      translateX,
      translateY,
      worldWidthM: imageWidthPx * metersPerPixel,
      worldHeightM: imageHeightPx * metersPerPixel,
      matrix,
    },
  };
}

/** 像素坐标 → 世界坐标（与 computeBackgroundTransform 严格互逆） */
export function pixelToWorld(transform: BackgroundTransform, pixelX: number, pixelY: number): Point {
  const cos = Math.cos(transform.rotationRad);
  const sin = Math.sin(transform.rotationRad);
  return {
    x: transform.metersPerPixel * (cos * pixelX + sin * pixelY) + transform.translateX,
    y: transform.metersPerPixel * (sin * pixelX - cos * pixelY) + transform.translateY,
  };
}

/** 世界坐标 → 像素坐标（与 pixelToWorld 严格互逆） */
export function worldToPixel(transform: BackgroundTransform, worldX: number, worldY: number): Point {
  const cos = Math.cos(transform.rotationRad);
  const sin = Math.sin(transform.rotationRad);
  const dx = (worldX - transform.translateX) / transform.metersPerPixel;
  const dy = (worldY - transform.translateY) / transform.metersPerPixel;
  return { x: cos * dx + sin * dy, y: sin * dx - cos * dy };
}

/** 供 SVG transform 属性直接使用的 matrix(...) 字符串 */
export function backgroundMatrixAttr(transform: BackgroundTransform): string {
  return toMatrixString(transform.matrix);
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

/**
 * 厂房边界是否为轴对齐矩形（4 顶点，或首尾重合的 5 顶点）。
 * 用于画布标题行文案与渲染分支：矩形保持既有 <rect> 外观，非矩形按真实顶点绘制闭合 <path>。
 */
export function isAxisAlignedRect(points: Point[]): boolean {
  if (!Array.isArray(points) || points.length < 4) return false;
  const closed =
    points.length === 5 && distance(points[0], points[4]) <= 1e-9 ? points.slice(0, 4) : points;
  if (closed.length !== 4) return false;
  const bb = rectBBox(closed);
  const bboxArea = (bb.maxX - bb.minX) * (bb.maxY - bb.minY);
  if (!(bboxArea > 0)) return false;
  return Math.abs(Math.abs(signedArea(closed)) - bboxArea) <= bboxArea * 1e-9;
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
