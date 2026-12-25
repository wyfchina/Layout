import * as Dialog from '@radix-ui/react-dialog';
import {
  Activity,
  BarChart,
  Database,
  HelpCircle,
  Map,
  Shield,
  Target,
  X,
} from 'lucide-react';
import type { ReactNode } from 'react';

import { useWorkbench, type NavKey } from '../store/useWorkbench';

interface NavItem {
  key: NavKey;
  label: string;
  icon: ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  { key: 'canvas', label: '平面布局画布', icon: <Map size={19} strokeWidth={1.8} /> },
  { key: 'flows', label: '流线与热力分析', icon: <Activity size={19} strokeWidth={1.8} /> },
  { key: 'ledger', label: '基础数据台账', icon: <Database size={19} strokeWidth={1.8} /> },
  { key: 'compare', label: '多方案对比', icon: <BarChart size={19} strokeWidth={1.8} /> },
  { key: 'governance', label: '合规与安全审查', icon: <Shield size={19} strokeWidth={1.8} /> },
  { key: 'optimize', label: '自动排布预览（下阶段）', icon: <Target size={19} strokeWidth={1.8} /> },
];

const SHORTCUTS: Array<{ keys: string; label: string }> = [
  { keys: 'V', label: '选择工具' },
  { keys: 'H', label: '平移画布' },
  { keys: 'M', label: '两点测距标尺' },
  { keys: 'A', label: '新增元素库' },
  { keys: 'L', label: '图层开关' },
  { keys: 'D', label: '诊断与合规抽屉' },
  { keys: 'T', label: '展开 / 收起底部抽屉' },
  { keys: 'Delete', label: '删除选中草稿元素（弹窗确认）' },
  { keys: 'Shift + 1', label: '适应画布' },
  { keys: 'Ctrl + Z / Ctrl + Y', label: '撤回 / 重做（草稿）' },
  { keys: 'Ctrl + S', label: '保存草稿并写入计算回执' },
  { keys: 'Alt（按住）', label: '拖动工位时取消 0.5m 吸附' },
  { keys: 'Esc', label: '取消选择 / 退出放置模式' },
  { keys: '?', label: '打开本快捷键说明' },
];

export function LeftRail() {
  const nav = useWorkbench((s) => s.nav);
  const setNav = useWorkbench((s) => s.setNav);
  const helpOpen = useWorkbench((s) => s.helpOpen);
  const setHelpOpen = useWorkbench((s) => s.setHelpOpen);

  return (
    <>
      <nav className="left-rail" aria-label="功能模块导航">
        <div className="brand-mark" title="Layout 布局规划工作台">
          <Map size={19} strokeWidth={2} />
        </div>
        {NAV_ITEMS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`rail-btn${nav === item.key ? ' active' : ''}`}
            data-nav={item.key}
            data-tooltip={item.label}
            aria-label={item.label}
            onClick={() => setNav(item.key)}
          >
            {item.icon}
          </button>
        ))}
        <div className="rail-spacer" />
        <button
          type="button"
          className="rail-btn"
          data-tooltip="快捷键说明（?）"
          aria-label="快捷键说明"
          onClick={() => setHelpOpen(true)}
        >
          <HelpCircle size={18} strokeWidth={1.8} />
        </button>
      </nav>

      <Dialog.Root open={helpOpen} onOpenChange={setHelpOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="modal-backdrop" />
          <Dialog.Content className="modal-card" aria-describedby={undefined}>
            <div className="modal-head">
              <Dialog.Title asChild>
                <h3>快捷键说明</h3>
              </Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="btn btn-sm btn-ghost" aria-label="关闭">
                  <X size={14} />
                </button>
              </Dialog.Close>
            </div>
            <div className="modal-body">
              <table className="data-table">
                <tbody>
                  {SHORTCUTS.map((item) => (
                    <tr key={item.keys}>
                      <td style={{ width: 150 }}>
                        <span className="kbd">{item.keys}</span>
                      </td>
                      <td>{item.label}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
