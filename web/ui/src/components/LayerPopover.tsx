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

  if (!open) return null;

  return (
    <div
      className="layer-popover"
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
    >
      <h4>画布图层显示控制</h4>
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
