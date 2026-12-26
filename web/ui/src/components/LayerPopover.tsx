import { useEffect, useState } from 'react';

import { useWorkbench, type Layers } from '../store/useWorkbench';

const LAYER_ROWS: Array<{ key: keyof Layers; label: string }> = [
  { key: 'floor', label: '厂房边界与米制网格' },
  { key: 'obstacles', label: '建筑障碍与隔墙' },
  { key: 'aisles', label: '通道骨架网' },
  { key: 'stations', label: '工位轮廓与端口' },
  { key: 'flows', label: '搬运路线' },
  { key: 'heatmap', label: '工位搬运热力圆点' },
  { key: 'violations', label: '净距违约与重叠标注' },
];

export function LayerPopover() {
  const open = useWorkbench((s) => s.layerPopoverOpen);
  const layers = useWorkbench((s) => s.layers);
  const toggleLayer = useWorkbench((s) => s.toggleLayer);
  const setHeatmapMode = useWorkbench((s) => s.setHeatmapMode);
  const background = useWorkbench((s) => s.layout?.backgroundLayer ?? null);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const setBackgroundOpacity = useWorkbench((s) => s.setBackgroundOpacity);
  const setFloorplanOpen = useWorkbench((s) => s.setFloorplanOpen);
  const setDxfImportOpen = useWorkbench((s) => s.setDxfImportOpen);

  // 透明度滑块：拖动过程只改本地显示，松手 / 键盘 / 失焦才落一次撤回栈，避免历史被滑块灌满
  const [opacityPct, setOpacityPct] = useState(() => Math.round((background?.opacity ?? 0.35) * 100));

  useEffect(() => {
    setOpacityPct(Math.round((background?.opacity ?? 0.35) * 100));
  }, [background?.opacity]);

  if (!open) return null;

  const hasBackground = Boolean(background);

  return (
    <div
      className="layer-popover"
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
    >
      <h4>画布图层显示控制</h4>

      <label className="layer-row">
        <span>底图垫图（最底层）</span>
        <input
          type="checkbox"
          checked={layers.background}
          onChange={() => toggleLayer('background')}
        />
      </label>
      <label className="layer-row">
        <span>{`底图透明度 ${opacityPct}%`}</span>
        <input
          type="range"
          min={0}
          max={100}
          step={5}
          value={opacityPct}
          disabled={!hasBackground || isReadOnly}
          aria-label="底图透明度"
          onChange={(event) => setOpacityPct(Number(event.target.value))}
          onPointerUp={(event) => setBackgroundOpacity(Number(event.currentTarget.value) / 100)}
          onKeyUp={(event) => setBackgroundOpacity(Number(event.currentTarget.value) / 100)}
          onBlur={(event) => setBackgroundOpacity(Number(event.currentTarget.value) / 100)}
        />
      </label>
      <div className="layer-sub">
        <button
          type="button"
          className="chip"
          style={{ height: 22, fontSize: 11 }}
          disabled={isReadOnly}
          title={
            isReadOnly
              ? '只读基准不可上传底图，请先克隆为草稿或新建案例'
              : '上传车间平面图并用两点校准比例尺'
          }
          onClick={() => setFloorplanOpen(true)}
        >
          {hasBackground ? '重新上传 / 校准底图' : '上传 / 校准底图'}
        </button>
        {isReadOnly ? (
          <span style={{ fontSize: 11, color: 'var(--color-text-muted)' }}>
            只读基准不可上传
          </span>
        ) : null}
      </div>
      <div className="layer-sub">
        <button
          type="button"
          className="chip"
          style={{ height: 22, fontSize: 11 }}
          title="导入车间 CAD（DXF）矢量图：四步向导，产出仅落工作区未批准草稿"
          onClick={() => setDxfImportOpen(true)}
        >
          导入 CAD（DXF）
        </button>
        {isReadOnly ? (
          <span style={{ fontSize: 11, color: 'var(--color-text-muted)' }}>
            只读基准亦可导入，产出为未批准草稿
          </span>
        ) : null}
      </div>

      {LAYER_ROWS.slice(0, 3).map((row) => (
        <label className="layer-row" key={row.key}>
          <span>{row.label}</span>
          <input
            type="checkbox"
            checked={layers[row.key] as boolean}
            onChange={() => toggleLayer(row.key)}
          />
        </label>
      ))}
      <div className="layer-sub">
        <button
          type="button"
          className={`chip${layers.aisleLoad ? ' active' : ''}`}
          style={{ height: 22, fontSize: 11 }}
          onClick={() => toggleLayer('aisleLoad')}
        >
          叠加通道负荷着色
        </button>
      </div>
      {LAYER_ROWS.slice(3, 6).map((row) => (
        <label className="layer-row" key={row.key}>
          <span>{row.label}</span>
          <input
            type="checkbox"
            checked={layers[row.key] as boolean}
            onChange={() => toggleLayer(row.key)}
          />
        </label>
      ))}
      <div className="layer-sub">
        <button
          type="button"
          className={`chip${layers.heatmapMode === 'abs' ? ' active' : ''}`}
          style={{ height: 22, fontSize: 11 }}
          onClick={() => setHeatmapMode('abs')}
        >
          总强度
        </button>
        <button
          type="button"
          className={`chip${layers.heatmapMode === 'delta' ? ' active' : ''}`}
          style={{ height: 22, fontSize: 11 }}
          onClick={() => setHeatmapMode('delta')}
        >
          较现状增减
        </button>
      </div>
      {LAYER_ROWS.slice(6).map((row) => (
        <label className="layer-row" key={row.key}>
          <span>{row.label}</span>
          <input
            type="checkbox"
            checked={layers[row.key] as boolean}
            onChange={() => toggleLayer(row.key)}
          />
        </label>
      ))}
    </div>
  );
}
