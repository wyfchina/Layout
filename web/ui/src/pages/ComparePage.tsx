import type { ComparisonRow } from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import {
  authorityLabel,
  fmt,
  fmtSignedPct,
  scenarioTypeLabel,
} from '../utils/labels';
import {
  leadTimeText,
  maxVehicleWaitPct,
  pctText,
  simioStatusText,
  simioStatusTone,
  throughputText,
  wipText,
} from '../utils/stage6a';
import { PageShell } from './PageShell';

function ineligibleReason(row: ComparisonRow): string {
  const parts: string[] = [];
  if (row.kpiCounts.unreachableFlows > 0) {
    parts.push(`存在 ${row.kpiCounts.unreachableFlows} 条不可达流线`);
  }
  if (row.kpiCounts.hardGateViolations > 0) {
    parts.push(`存在 ${row.kpiCounts.hardGateViolations} 条硬约束阻断`);
  }
  return parts.length > 0 ? parts.join('、') : '不满足排名资格';
}

/** 评估周期的业务视角中文标签 */
const PERIOD_LABEL: Record<string, string> = {
  per_day: '每日',
};

/** 业务视角隐藏排名口径里的字段名说明（工程视角保留原文） */
const RANKING_RULE_FIELD = /[（(]\s*isEligibleForRanking\s*=\s*true\s*[)）]/g;

export function ComparePage() {
  const comparison = useWorkbench((s) => s.comparison);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const viewMode = useWorkbench((s) => s.viewMode);
  const exportHtml = useWorkbench((s) => s.exportHtml);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const isEngineering = viewMode === 'engineering';

  if (!comparison) {
    return (
      <PageShell title="多方案横向对比" width="wide" lead="多方案对比尚未加载完成">
        <div className="panel-card">
          <p className="panel-lead">请稍候或返回画布重新加载案例。</p>
        </div>
      </PageShell>
    );
  }

  const rows = comparison.scenarios;
  const eligible = rows.filter((row) => row.isEligibleForRanking);
  const ineligible = rows.filter((row) => !row.isEligibleForRanking);
  const best = [...eligible].sort((a, b) => a.metrics.tvdActualPr - b.metrics.tvdActualPr)[0];
  const baselineRow = rows.find((row) => row.scenarioId === comparison.baselineScenarioId);
  const capexUnapproved =
    comparison.capexAssumption !== null && comparison.capexAssumption.authorityStatus !== 'approved';

  // 副标题去英文：业务视角显示中文周期标签，并隐藏排名口径中的字段名
  const periodLabel = isEngineering
    ? comparison.evaluationPeriod
    : PERIOD_LABEL[comparison.evaluationPeriod] ?? comparison.evaluationPeriod;
  const rankingRuleText = isEngineering
    ? comparison.rankingRule
    : comparison.rankingRule.replace(RANKING_RULE_FIELD, '').trim();

  const conclusion = best
    ? `在 ${eligible.length} 个参与排名的方案中，「${best.scenarioName}」的实际总搬运距离最短（${fmt(
        best.metrics.tvdActualPr,
        1,
      )} m/日，较基线 ${fmtSignedPct(best.deltaVsBaseline?.tvdActualPrPct ?? null, 2)}）`
    : '当前没有可参与排名的方案';

  const intensityRows = rows
    .filter((row) => row.scenarioId !== comparison.baselineScenarioId)
    .flatMap((row) =>
      row.heatmapSummary
        .filter((entry) => Math.abs(entry.deltaTotalIntensity ?? 0) >= 0.01)
        .map((entry) => ({
          scenarioId: row.scenarioId,
          scenarioName: row.scenarioName,
          roleId: entry.roleId,
          roleName: entry.roleName,
          baseIntensity:
            baselineRow?.heatmapSummary.find((item) => item.roleId === entry.roleId)
              ?.totalIntensity ?? null,
          intensity: entry.totalIntensity,
          delta: entry.deltaTotalIntensity ?? 0,
        })),
    );

  // 阶段 6A-2：#10 对比返回的各情景 Simio 动态仿真绩效（无记录时为空对象，不影响既有排版）
  const simioByScenario = comparison.simioByScenario ?? {};
  const simioRows = rows
    .filter((row) => Boolean(simioByScenario[row.scenarioId]))
    .map((row) => ({ row, summary: simioByScenario[row.scenarioId] }));

  return (
    <PageShell
      title="多方案横向对比"
      width="wide"
      lead={`评估周期 ${periodLabel} · 排名口径：${rankingRuleText}`}
      actions={
        <button type="button" className="btn" onClick={exportHtml}>
          导出 HTML 报告
        </button>
      }
    >
      {/* 结论导读 + 强度变化：两栏并排（内容比例 0.85 / 1.15），主表独占整行 */}
      <div className="panel-grid-2 asym">
      <div className="panel-card">
        <h3>对比结论导读</h3>
        <p className="panel-lead">
          {`${conclusion}${
            ineligible.length > 0
              ? `；另有 ${ineligible.length} 个方案不参与排名（${ineligible
                  .map((row) => row.scenarioName)
                  .join('、')}）。`
              : '。'
          }`}
        </p>
        <p className="page-note">
          {capexUnapproved
            ? '回收期基于未批准规划假设（仅作参考测算）；存在不可达流线的方案，OPEX 口径不完整，节约额与回收期同口径置空。'
            : '存在不可达流线的方案，OPEX 口径不完整，节约额与回收期同口径置空。'}
        </p>
      </div>

      <div className="panel-card">
        <h3>工位搬运强度较现状变化</h3>
        {intensityRows.length === 0 ? (
          <p className="page-note">
            当前对比中各方案工位搬运强度与基线一致（差值均为 0）；搬运强度由主锚点流线与产量决定，与布局位置无关。
          </p>
        ) : (
          <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>情景</th>
                <th>工位</th>
                <th className="r">基线强度</th>
                <th className="r">方案强度</th>
                <th className="r">增减</th>
                {isEngineering ? <th>工位编号</th> : null}
              </tr>
            </thead>
            <tbody>
              {intensityRows.map((item) => (
                <tr key={`${item.scenarioId}-${item.roleId}`}>
                  <td>{item.scenarioName}</td>
                  <td>{item.roleName}</td>
                  <td className="r num">{fmt(item.baseIntensity, 2)}</td>
                  <td className="r num">{fmt(item.intensity, 2)}</td>
                  <td className="r num">{`${item.delta > 0 ? '+' : ''}${fmt(item.delta, 2)}`}</td>
                  {isEngineering ? <td className="mono">{item.roleId}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
      </div>

      <div className="panel-card">
        <h3>横向对比表</h3>
        <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>情景</th>
              <th>类型</th>
              <th>权威状态</th>
              <th className="r">实际总距 m/日</th>
              <th className="r">通道效率</th>
              <th className="r">年化成本 元</th>
              <th>排名资格</th>
              <th className="r">排名得分</th>
              <th className="r">回收期 年</th>
              <th className="r">硬约束</th>
              <th className="r">预警</th>
              <th className="r">断路</th>
              <th className="r">较基线总距</th>
              <th className="r">较基线成本</th>
              {isEngineering ? <th>情景编号</th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const opexIncomplete = row.kpiCounts.unreachableFlows > 0;
              const isBaseline = row.scenarioId === comparison.baselineScenarioId;
              return (
                <tr
                  key={row.scenarioId}
                  className={`clickable-row${row.scenarioId === scenarioId ? ' selected-row' : ''}`}
                  onClick={() => void selectScenario(row.scenarioId)}
                >
                  <td>{row.scenarioName}</td>
                  <td>{scenarioTypeLabel(row.scenarioType)}</td>
                  <td>{authorityLabel(row.authorityStatus)}</td>
                  <td className="r num">{fmt(row.metrics.tvdActualPr, 1)}</td>
                  <td className="r num">{`${fmt(row.metrics.aisleEffectivenessPrPct, 2)}%`}</td>
                  <td className="r num">{fmt(row.metrics.annualOpex, 2)}</td>
                  <td>
                    {row.isEligibleForRanking ? (
                      <span className="mini-pill pill-ok">参与排名</span>
                    ) : (
                      <>
                        <span className="mini-pill pill-muted">不参与排名</span>
                        <div className="page-note" style={{ margin: '4px 0 0' }}>
                          {ineligibleReason(row)}
                        </div>
                      </>
                    )}
                  </td>
                  <td className="r num">
                    {row.compareRankPrPct === null ? '—' : `${fmt(row.compareRankPrPct, 2)}%`}
                  </td>
                  <td className="r num">
                    {row.paybackYears === null ? (
                      <>
                        <span>—</span>
                        <div className="page-note" style={{ margin: '4px 0 0' }}>
                          {opexIncomplete
                            ? 'OPEX 口径不完整，回收期同口径置空'
                            : isBaseline
                              ? '基线方案不计算回收期'
                              : '无可用节约额'}
                        </div>
                      </>
                    ) : (
                      <>
                        <span>{fmt(row.paybackYears, 2)}</span>
                        {capexUnapproved ? (
                          <div className="page-note" style={{ margin: '4px 0 0' }}>
                            基于未批准假设
                          </div>
                        ) : null}
                      </>
                    )}
                  </td>
                  <td className="r num">{row.kpiCounts.hardGateViolations}</td>
                  <td className="r num">{row.kpiCounts.warningViolations}</td>
                  <td className="r num">{row.kpiCounts.unreachableFlows}</td>
                  <td className="r num">
                    {fmtSignedPct(row.deltaVsBaseline?.tvdActualPrPct ?? null, 2)}
                  </td>
                  <td className="r num">
                    {row.deltaVsBaseline?.annualOpexDeltaPct === null ||
                    row.deltaVsBaseline?.annualOpexDeltaPct === undefined ? (
                      <>
                        <span>—</span>
                        <div className="page-note" style={{ margin: '4px 0 0' }}>
                          {opexIncomplete ? 'OPEX 口径不完整' : '—'}
                        </div>
                      </>
                    ) : (
                      fmtSignedPct(row.deltaVsBaseline.annualOpexDeltaPct, 2)
                    )}
                  </td>
                  {isEngineering ? <td className="mono">{row.scenarioId}</td> : null}
                </tr>
              );
            })}
          </tbody>
        </table>
        </div>
        <p className="page-note">点击任意行切换到该情景；全部数值来自后端对比接口。</p>
      </div>

      {/* 阶段 6A-2：动态仿真绩效对比（Simio）；无记录时仅一行提示，不破坏既有排版 */}
      {simioRows.length > 0 ? (
        <div className="panel-card">
          <h3>动态仿真绩效对比（Simio）</h3>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>方案</th>
                  <th className="r">静态主力总距 m/日</th>
                  <th className="r">日吞吐量</th>
                  <th className="r">平均在制品</th>
                  <th className="r">平均交付周期</th>
                  <th className="r">车辆最高等待占比</th>
                  <th>校准状态</th>
                </tr>
              </thead>
              <tbody>
                {simioRows.map(({ row, summary }) => {
                  const metrics = summary.dynamicMetrics;
                  return (
                    <tr key={row.scenarioId}>
                      <td>{row.scenarioName}</td>
                      <td className="r num">{fmt(row.metrics.tvdActualPr, 1)}</td>
                      <td className="r num">{throughputText(metrics?.dailyThroughput)}</td>
                      <td className="r num">{wipText(metrics?.avgWip)}</td>
                      <td className="r num">{leadTimeText(metrics?.avgLeadTimeHr)}</td>
                      <td className="r num">{pctText(maxVehicleWaitPct(metrics), 1)}</td>
                      <td>
                        <span className={`mini-pill pill-${simioStatusTone(summary.isStale)}`}>
                          {simioStatusText(summary.isStale)}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="page-note">
            动态绩效取自各情景仿真台账中最近一次已写回的 Simio 运行；静态总距来自对比接口，两者口径不同，不做加减。
          </p>
          {isEngineering ? (
            <details className="tech-fold">
              <summary>工程视角：仿真运行标识与绑定哈希</summary>
              <div className="code-block">
                {simioRows.map(({ row, summary }) => (
                  <div key={row.scenarioId}>
                    {`${row.scenarioId} · runId=${summary.runId} · sourceRunId=${summary.sourceRunId} · modelVersion=${summary.modelVersion} · anchorSha256=${summary.boundHashes?.anchorSha256} · layout2dViewSha256=${summary.boundHashes?.layout2dViewSha256}`}
                  </div>
                ))}
              </div>
            </details>
          ) : null}
        </div>
      ) : (
        <p className="page-note">
          尚无 Simio 动态仿真结果；在「自动排布寻优 → 高峰拥堵与交叉冲突」页签导入 Simio 校准结果后，此处显示动态绩效对比。
        </p>
      )}
    </PageShell>
  );
}
