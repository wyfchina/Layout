import type { ReactNode } from 'react';

import { useWorkbench } from '../store/useWorkbench';

interface PageShellProps {
  title: string;
  lead: string;
  actions?: ReactNode;
  children: ReactNode;
  /**
   * 页面宽幅：standard（默认，1560px 封顶，适合以卡片与表单为主的页面）、
   * wide（1760px 封顶，适合左右分栏与宽表的页面）。两者都保留两侧呼吸边距，不顶满贴边。
   */
  width?: 'standard' | 'wide';
}

/** 模块页统一外壳：标题 + 导语 + 返回画布，五个模块页共用 */
export function PageShell({ title, lead, actions, children, width = 'standard' }: PageShellProps) {
  const setNav = useWorkbench((s) => s.setNav);
  const scenarioName = useWorkbench((s) => s.scenario?.scenarioMeta.scenarioName);

  return (
    <div className="page-scroll">
      <div className={`page-inner${width === 'wide' ? ' wide' : ''}`}>
        <div className="page-header">
          <div>
            <h2>{title}</h2>
            <p>{scenarioName ? `${lead}（当前情景：${scenarioName}）` : lead}</p>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {actions}
            <button type="button" className="btn btn-primary" onClick={() => setNav('canvas')}>
              返回画布
            </button>
          </div>
        </div>
        {children}
      </div>
    </div>
  );
}
