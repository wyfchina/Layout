import { describe, expect, it } from 'vitest';

import {
  distance,
  fitViewport,
  rectBBox,
  rotateLocal,
  screenToWorld,
  signedArea,
  snapToGrid,
  worldPolygon,
  worldPortPoint,
  worldToScreen,
  zoomAt,
  type Viewport,
} from './coords';

const VP: Viewport = { originX: 80, originY: 460, scale: 18 };

describe('世界坐标与屏幕坐标互换', () => {
  it('往返转换保持数值一致', () => {
    const screen = worldToScreen(VP, 12.5, 7.25);
    const world = screenToWorld(VP, screen.x, screen.y);
    expect(world.x).toBeCloseTo(12.5, 10);
    expect(world.y).toBeCloseTo(7.25, 10);
  });

  it('世界 +Y 向北对应屏幕向上（SVG +Y 向下）', () => {
    const lower = worldToScreen(VP, 0, 0);
    const higher = worldToScreen(VP, 0, 10);
    expect(higher.y).toBeLessThan(lower.y);
    expect(higher.x).toBeCloseTo(lower.x, 10);
  });

  it('缩放系数只影响距离不影响方向', () => {
    const a = worldToScreen({ ...VP, scale: 36 }, 2, 3);
    expect(a.x - VP.originX).toBeCloseTo(2 * 36, 10);
  });
});

describe('逆时针旋转（rotationDeg = 90°）', () => {
  it('局部 +X 轴旋转 90° 后指向世界 +Y', () => {
    const p = rotateLocal(1, 0, 90);
    expect(p.x).toBeCloseTo(0, 10);
    expect(p.y).toBeCloseTo(1, 10);
  });

  it('局部 +Y 轴旋转 90° 后指向世界 -X（纯旋转，无镜像翻转）', () => {
    const p = rotateLocal(0, 1, 90);
    expect(p.x).toBeCloseTo(-1, 10);
    expect(p.y).toBeCloseTo(0, 10);
  });

  it('旋转保持长度与手性（行列式为 +1）', () => {
    const ex = rotateLocal(1, 0, 90);
    const ey = rotateLocal(0, 1, 90);
    const determinant = ex.x * ey.y - ex.y * ey.x;
    expect(determinant).toBeCloseTo(1, 10);
    expect(distance({ x: 0, y: 0 }, ex)).toBeCloseTo(1, 10);
    expect(distance({ x: 0, y: 0 }, ey)).toBeCloseTo(1, 10);
  });

  it('外轮廓多边形旋转后不改变环绕方向与边长', () => {
    const local = [
      { x: 0, y: 0 },
      { x: 4, y: 0 },
      { x: 4, y: 2 },
      { x: 0, y: 2 },
    ];
    const world = worldPolygon(local, 10, 20, 90);
    expect(signedArea(world)).toBeCloseTo(signedArea(local), 10);
    expect(signedArea(world)).toBeGreaterThan(0);
    const localEdges = local.map((p, i) => distance(p, local[(i + 1) % local.length]));
    const worldEdges = world.map((p, i) => distance(p, world[(i + 1) % world.length]));
    worldEdges.forEach((edge, index) => {
      expect(edge).toBeCloseTo(localEdges[index], 10);
    });
    const bbox = rectBBox(world);
    expect(bbox.maxX - bbox.minX).toBeCloseTo(2, 10);
    expect(bbox.maxY - bbox.minY).toBeCloseTo(4, 10);
  });

  it('端口局部坐标随工位一起旋转', () => {
    const port = worldPortPoint(10, 20, 90, 0, 2);
    expect(port.x).toBeCloseTo(8, 10);
    expect(port.y).toBeCloseTo(20, 10);
  });

  it('rotationDeg = 0 时不产生任何位移', () => {
    const p = rotateLocal(3, -2, 0);
    expect(p.x).toBeCloseTo(3, 10);
    expect(p.y).toBeCloseTo(-2, 10);
  });
});

describe('视口适配与缩放', () => {
  const bbox = { minX: 0, maxX: 40, minY: 0, maxY: 20 };

  it('fitViewport 等比缩放并把包围盒居中到可用区域', () => {
    const vp = fitViewport(bbox, 1200, 700, { left: 44, right: 44, top: 92, bottom: 92 });
    const topLeft = worldToScreen(vp, bbox.minX, bbox.maxY);
    const bottomRight = worldToScreen(vp, bbox.maxX, bbox.minY);
    const availW = 1200 - 44 - 44;
    const availH = 700 - 92 - 92;
    expect((topLeft.x + bottomRight.x) / 2).toBeCloseTo(44 + availW / 2, 6);
    expect((topLeft.y + bottomRight.y) / 2).toBeCloseTo(92 + availH / 2, 6);
    expect(vp.scale).toBeCloseTo(Math.min(availW / 40, availH / 20), 10);
  });

  it('zoomAt 保持光标下的世界坐标不动', () => {
    const before = screenToWorld(VP, 300, 200);
    const zoomed = zoomAt(VP, 300, 200, 1.25);
    const after = screenToWorld(zoomed, 300, 200);
    expect(after.x).toBeCloseTo(before.x, 10);
    expect(after.y).toBeCloseTo(before.y, 10);
    expect(zoomed.scale).toBeCloseTo(VP.scale * 1.25, 10);
  });

  it('snapToGrid 按 0.5m 吸附', () => {
    expect(snapToGrid(12.24)).toBe(12);
    expect(snapToGrid(12.26)).toBe(12.5);
    expect(snapToGrid(-3.74)).toBe(-3.5);
  });
});
