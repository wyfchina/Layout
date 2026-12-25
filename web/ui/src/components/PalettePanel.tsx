import { useMemo, useState } from 'react';

import { useWorkbench, type PlaceKind } from '../store/useWorkbench';

interface PaletteItem {
  key: PlaceKind | 'corridor';
  name: string;
  hint: string;
  swatchStyle: { background: string; borderColor?: string };
}

const ITEMS: PaletteItem[] = [
  {
    key: 'station',
    name: '工位',
    hint: '新增草稿工位并放置到画布',
    swatchStyle: {
      background: 'var(--space-machining-fill)',
      borderColor: 'var(--space-machining-stroke)',
    },
  },
  {
    key: 'wall',
    name: '隔墙',
    hint: '阻断搬运路径的墙体',
    swatchStyle: {
      background: 'var(--canvas-wall-hatch-bg)',
      borderColor: 'var(--canvas-wall-hatch-line)',
    },
  },
  {
    key: 'no_go_zone',
    name: '禁行区',
    hint: '不可通行但可跨越的区域',
    swatchStyle: {
      background: 'var(--obstacle-nogo-fill)',
      borderColor: 'var(--obstacle-nogo-stroke)',
    },
  },
  {
    key: 'node',
    name: '通道节点',
    hint: '走廊交叉口或接入点',
    swatchStyle: {
      background: 'var(--color-surface)',
      borderColor: 'var(--aisle-center)',
    },
  },
  {
    key: 'corridor',
    name: '走廊',
    hint: '依次点击两个通道节点连接',
    swatchStyle: {
      background: 'var(--aisle-band)',
      borderColor: 'var(--aisle-center)',
    },
  },
  {
    key: 'flow',
    name: '流线',
    hint: '新增草稿搬运流线',
    swatchStyle: {
      background: 'var(--flow-cart)',
      borderColor: 'var(--flow-cart)',
    },
  },
];

export function PalettePanel() {
  const open = useWorkbench((s) => s.paletteOpen);
  const pendingPlace = useWorkbench((s) => s.pendingPlace);
  const tool = useWorkbench((s) => s.tool);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const setPaletteOpen = useWorkbench((s) => s.setPaletteOpen);
  const setPendingPlace = useWorkbench((s) => s.setPendingPlace);
  const setTool = useWorkbench((s) => s.setTool);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);
  const pushToast = useWorkbench((s) => s.pushToast);
  const [keyword, setKeyword] = useState('');

  const items = useMemo(() => {
    const text = keyword.trim();
    if (!text) return ITEMS;
    return ITEMS.filter((item) => item.name.includes(text) || item.hint.includes(text));
  }, [keyword]);

  if (!open) return null;

  const handleSelect = (item: PaletteItem) => {
    if (isReadOnly) {
      pushToast('只读基准不可新增元素，请先克隆为草稿', 'warn');
      setCloneOpen(true);
      return;
    }
    if (item.key === 'corridor') {
      setTool('corridor');
      pushToast('连走廊模式：依次点击两个通道节点', 'info');
      return;
    }
    setPendingPlace(item.key);
    pushToast(`放置模式：点击画布放置「${item.name}」`, 'info');
  };

  return (
    <div
      className="palette-panel"
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
    >
      <div className="palette-head">
        <div className="palette-head-row">
          <h4>新增元素库</h4>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            style={{ height: 22, padding: '0 5px' }}
            onClick={() => setPaletteOpen(false)}
          >
            关闭
          </button>
        </div>
        <input
          type="text"
          className="palette-search"
          placeholder="搜索工位、障碍、走廊..."
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
        />
      </div>
      <div className="palette-body">
        {items.map((item) => {
          const active =
            (item.key === 'corridor' && tool === 'corridor') ||
            (item.key !== 'corridor' && pendingPlace === item.key);
          return (
            <button
              key={item.key}
              type="button"
              className="palette-item"
              title={item.hint}
              style={active ? { borderColor: 'var(--color-primary)' } : undefined}
              onClick={() => handleSelect(item)}
            >
              <span className="swatch" style={item.swatchStyle} />
              <span className="name">{item.name}</span>
            </button>
          );
        })}
        {items.length === 0 ? (
          <div style={{ gridColumn: '1 / -1', fontSize: 11.5, color: 'var(--color-text-muted)' }}>
            没有匹配的元素类型
          </div>
        ) : null}
      </div>
      <div className="palette-foot">
        在画布空白处点<strong>右键</strong>也可直接在鼠标位置新建；只读基准会引导先克隆为草稿。
      </div>
    </div>
  );
}
