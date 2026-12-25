import type { ReactNode } from 'react';

import { useWorkbench } from '../store/useWorkbench';

interface PageShellProps {
  title: string;
  lead: string;
  actions?: ReactNode;
  children: ReactNode;
}

/** 模块页统一外壳：标题 + 导语 + 返回画布，五个模块页共用 */
export function PageShell({ title, lead, actions, children }: PageShellProps) {
  const setNav = useWorkbench((s) => s.setNav);
  const scenarioName = useWorkbench((s) => s.scenario?.scenarioMeta.scenarioName);

  return (
    <div className="page-scroll">
      <div className="page-inner">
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
