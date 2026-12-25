/**
 * 画布矢量图（SVG）导出：把当前 7 层 SVG 序列化为可独立打开的文件。
 * 画布着色全部走 CSS 变量，因此导出时必须把 tokens.css 与 app.css 内联进 <style>，
 * 否则独立文件会丢失配色。序列化与下载都在本模块内完成，组件与 store 只负责触发。
 */

import appCss from '../styles/app.css?raw';
import tokensCss from '../styles/tokens.css?raw';

const SVG_NS = 'http://www.w3.org/2000/svg';

export interface SvgExportResult {
  ok: boolean;
  message?: string;
}

export function serializeCanvasSvg(svg: SVGSVGElement): string {
  const node = svg.cloneNode(true) as SVGSVGElement;
  const rect = svg.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));

  node.setAttribute('xmlns', SVG_NS);
  node.setAttribute('width', String(width));
  node.setAttribute('height', String(height));
  if (!node.getAttribute('viewBox')) {
    node.setAttribute('viewBox', `0 0 ${width} ${height}`);
  }

  const style = document.createElementNS(SVG_NS, 'style');
  style.textContent = `${tokensCss}\n${appCss}`;
  node.insertBefore(style, node.firstChild);

  return `<?xml version="1.0" encoding="UTF-8"?>\n${new XMLSerializer().serializeToString(node)}`;
}

export function exportCanvasSvgFile(fileName: string): SvgExportResult {
  const svg = document.querySelector('svg.layout-svg');
  if (!(svg instanceof SVGSVGElement)) {
    return { ok: false, message: '当前视图没有可导出的画布，请切回「布局画布」后再导出' };
  }

  const blob = new Blob([serializeCanvasSvg(svg)], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return { ok: true };
}
