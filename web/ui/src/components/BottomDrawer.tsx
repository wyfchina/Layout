import { useWorkbench } from '../store/useWorkbench';
import {
  authorityLabel,
  categoryLabel,
  fmt,
  fmtSignedPct,
  modeLabel,
  scenarioTypeLabel,
} from '../utils/labels';

export function BottomDrawer() {
  const drawerOpen = useWorkbench((s) => s.drawerOpen);
  const drawerTab = useWorkbench((s) => s.drawerTab);
  const setDrawerOpen = useWorkbench((s) => s.setDrawerOpen);
  const setDrawerTab = useWorkbench((s) => s.setDrawerTab);
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const layout = useWorkbench((s) => s.layout);
  const selection = useWorkbench((s) => s.selection);
  const select = useWorkbench((s) => s.select);
  const setHoverFlowId = useWorkbench((s) => s.setHoverFlowId);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const isPreview = useWorkbench((s) => s.isPreview);

  const flows = evaluation?.flows ?? [];
  const unreachableCount = evaluation?.receipt.unreachableFlows.length ?? 0;
  const currentRow = comparison?.scenarios.find((row) => row.scenarioId === scenarioId);
  const prDeltaPct = currentRow?.deltaVsBaseline?.tvdActualPrPct ?? null;

  return (
    <div className="bottom-drawer">
      <div className="drawer-bar" onClick={() => setDrawerOpen(!drawerOpen)}>
        <div className="drawer-summary">
          <span>{`流线 ${flows.length} 条`}</span>
          <span>{`不可达 ${unreachableCount} 条`}</span>
          <span>{`走廊 ${layout?.aisleGraph.edges.length ?? 0} 条`}</span>
          <span>{`障碍 ${layout?.obstacles.length ?? 0} 处`}</span>
          <span>
            {`较基线 PR 总距 ${fmtSignedPct(prDeltaPct, 2)}${isPreview ? '（保存后更新）' : ''}`}
          </span>
          {comparison ? <span>{`对比情景 ${comparison.scenarios.length} 个`}</span> : null}
        </div>
        <span style={{ color: 'var(--color-text-muted)' }}>{drawerOpen ? '收起 ▾' : '展开 ▴'}</span>
      </div>

      {drawerOpen ? (
        <div className="drawer-body">
          <div className="drawer-tabs">
            <div style={{ display: 'flex', gap: 2 }}>
              <button
                type="button"
                className={`insp-tab${drawerTab === 'flows' ? ' active' : ''}`}
                onClick={() => setDrawerTab('flows')}
              >
                流线清单
              </button>
              <button
                type="button"
                className={`insp-tab${drawerTab === 'compare' ? ' active' : ''}`}
                onClick={() => setDrawerTab('compare')}
              >
                多方案对比
              </button>
            </div>
            <span style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
              全部数值来自后端计算回执，前端不做二次计算
            </span>
          </div>

          <div className="drawer-table-wrap">
            {drawerTab === 'flows' ? (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>流线</th>
                    <th>起点 → 终点</th>
                    <th>类别</th>
                    <th>方式</th>
                    <th className="r">强度</th>
                    <th className="r">直线 m</th>
                    <th className="r">实际 m</th>
                    <th className="r">单趟 秒</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {flows.map((flow) => (
                    <tr
                      key={flow.flowId}
                      className={selection?.type === 'flow' && selection.id === flow.flowId ? 'selected-row' : undefined}
                      onMouseEnter={() => setHoverFlowId(flow.flowId)}
                      onMouseLeave={() => setHoverFlowId(null)}
                      onClick={() => select({ type: 'flow', id: flow.flowId })}
                    >
                      <td>{flow.displayName}</td>
                      <td>{`${flow.fromRoleName} → ${flow.toRoleName}`}</td>
                      <td>{categoryLabel(flow.category)}</td>
                      <td>{modeLabel(flow.transportMode)}</td>
                      <td className="r num">{fmt(flow.intensity, 1)}</td>
                      <td className="r num">{fmt(flow.euclidDistanceM, 2)}</td>
                      <td className="r num">{flow.reachable ? fmt(flow.actualDistanceM, 2) : '—'}</td>
                      <td className="r num">{flow.reachable ? fmt(flow.tripTimeSec, 1) : '—'}</td>
                      <td>
                        <span className={`mini-pill ${flow.reachable ? 'pill-ok' : 'pill-bad'}`}>
                          {flow.reachable ? '可达' : '断路'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>情景</th>
                    <th>类型</th>
                    <th>权威状态</th>
                    <th className="r">实际总距 m/日</th>
                    <th className="r">通道效率</th>
                    <th className="r">年化成本 元</th>
                    <th className="r">排名得分</th>
                    <th className="r">回收期 年</th>
                    <th className="r">硬约束</th>
                    <th className="r">预警</th>
                    <th className="r">断路</th>
                    <th className="r">较基线总距</th>
                    <th className="r">较基线成本</th>
                  </tr>
                </thead>
                <tbody>
                  {(comparison?.scenarios ?? []).map((row) => (
                    <tr
                      key={row.scenarioId}
                      className={row.scenarioId === scenarioId ? 'selected-row' : undefined}
                      onClick={() => void selectScenario(row.scenarioId)}
                    >
                      <td>{row.scenarioName}</td>
                      <td>{scenarioTypeLabel(row.scenarioType)}</td>
                      <td>{authorityLabel(row.authorityStatus)}</td>
                      <td className="r num">{fmt(row.metrics.tvdActualPr, 1)}</td>
                      <td className="r num">{`${fmt(row.metrics.aisleEffectivenessPrPct, 2)}%`}</td>
                      <td className="r num">{fmt(row.metrics.annualOpex, 2)}</td>
                      <td className="r num">
                        {row.compareRankPrPct === null ? '不参与排名' : `${fmt(row.compareRankPrPct, 2)}%`}
                      </td>
                      <td className="r num">
                        {row.paybackYears === null ? '—' : fmt(row.paybackYears, 2)}
                      </td>
                      <td className="r num">{row.kpiCounts.hardGateViolations}</td>
                      <td className="r num">{row.kpiCounts.warningViolations}</td>
                      <td className="r num">{row.kpiCounts.unreachableFlows}</td>
                      <td className="r num">
                        {fmtSignedPct(row.deltaVsBaseline?.tvdActualPrPct ?? null, 2)}
                      </td>
                      <td className="r num">
                        {fmtSignedPct(row.deltaVsBaseline?.annualOpexDeltaPct ?? null, 2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
