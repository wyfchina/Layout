import { useMemo, useState } from 'react';

import type { Selection } from '../store/useWorkbench';
import { useWorkbench } from '../store/useWorkbench';
import { categoryLabel, fmt, modeLabel } from '../utils/labels';
import { PageShell } from './PageShell';

const CATEGORY_OPTIONS = [
  { key: 'all', label: '全部类别' },
  { key: 'PR', label: '工艺路线' },
  { key: 'FT', label: '起止频次' },
  { key: 'SU', label: '主观关系' },
];

const MODE_OPTIONS = [
  { key: 'all', label: '全部方式' },
  { key: 'forklift', label: '叉车' },
  { key: 'manual_cart', label: '手推车' },
];

export function FlowsPage() {
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isPreview = useWorkbench((s) => s.isPreview);
  const select = useWorkbench((s) => s.select);
  const setNav = useWorkbench((s) => s.setNav);

  const [category, setCategory] = useState('all');
  const [mode, setMode] = useState('all');

  const flows = evaluation?.flows ?? [];
  const edgeLoads = useMemo(
    () => [...(evaluation?.edgeLoads ?? [])].sort((a, b) => b.totalTrips - a.totalTrips),
    [evaluation],
  );
  const heatRows = useMemo(
    () =>
      [...(evaluation?.heatmapSummary ?? [])].sort(
        (a, b) => b.totalIntensity - a.totalIntensity,
      ),
    [evaluation],
  );
  const filteredFlows = useMemo(
    () =>
      flows.filter(
        (flow) =>
          (category === 'all' || flow.category === category) &&
          (mode === 'all' || flow.transportMode === mode),
      ),
    [flows, category, mode],
  );

  const maxTrips = Math.max(1, ...edgeLoads.map((item) => item.totalTrips));
  const maxIntensity = Math.max(1, ...heatRows.map((item) => item.totalIntensity));
  const isEngineering = viewMode === 'engineering';

  const compareRow = comparison?.scenarios.find((row) => row.scenarioId === scenarioId);
  const deltaByRole = new Map(
    (compareRow?.heatmapSummary ?? []).map((entry) => [entry.roleId, entry.deltaTotalIntensity]),
  );

  const edgeName = (edgeId: string): string =>
    layout?.aisleGraph.edges.find((edge) => edge.edgeId === edgeId)?.label || '未命名走廊';

  const locate = (selection: Selection) => {
    select(selection);
    setNav('canvas');
  };

  return (
    <PageShell
      title="流线与热力分析"
      lead="通道段负荷、工位搬运强度与全量流线明细，点击任意行跳回画布并选中高亮"
    >
      <div className="panel-card">
        <h3>通道段负荷排行</h3>
        <p className="panel-lead">
          按当前评估周期车次倒序；车次、净宽与方式分布均取自后端评估回执。
        </p>
        {edgeLoads.length === 0 ? (
          <p className="page-note">当前情景没有通道负荷数据。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>通道段</th>
                <th className="r">净宽 m</th>
                <th className="r">总车次</th>
                <th>负荷占比</th>
                <th>按方式</th>
                <th className="r">涉及流线</th>
                {isEngineering ? <th>通道段编号</th> : null}
              </tr>
            </thead>
            <tbody>
              {edgeLoads.map((load) => (
                <tr
                  key={load.edgeId}
                  className="clickable-row"
                  onClick={() => locate({ type: 'edge', id: load.edgeId })}
                >
                  <td>{edgeName(load.edgeId)}</td>
                  <td className="r num">{fmt(load.widthM, 2)}</td>
                  <td className="r num">{fmt(load.totalTrips, 1)}</td>
                  <td className="bar-cell">
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{ width: `${(load.totalTrips / maxTrips) * 100}%` }}
                      />
                    </div>
                  </td>
                  <td>
                    {Object.entries(load.tripsByTransportMode)
                      .map(([key, trips]) => `${modeLabel(key)} ${fmt(trips, 1)}`)
                      .join(' · ') || '—'}
                  </td>
                  <td className="r num">{load.flowIds.length}</td>
                  {isEngineering ? <td className="mono">{load.edgeId}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="panel-card">
        <h3>工位搬运强度热力表</h3>
        <p className="panel-lead">
          强度 = 周期内进出该工位的搬运量合计（出站 + 入站），由主锚点流线与产量决定。
        </p>
        {heatRows.length === 0 ? (
          <p className="page-note">当前情景没有工位强度数据。</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>工位</th>
                <th className="r">出站</th>
                <th className="r">入站</th>
                <th className="r">合计</th>
                <th>强度占比</th>
                <th className="r">较基线增减</th>
                {isEngineering ? <th>工位编号</th> : null}
              </tr>
            </thead>
            <tbody>
              {heatRows.map((entry) => (
                <tr
                  key={entry.roleId}
                  className="clickable-row"
                  onClick={() => locate({ type: 'role', id: entry.roleId })}
                >
                  <td>{entry.roleName}</td>
                  <td className="r num">{fmt(entry.outboundIntensity, 2)}</td>
                  <td className="r num">{fmt(entry.inboundIntensity, 2)}</td>
                  <td className="r num">{fmt(entry.totalIntensity, 2)}</td>
                  <td className="bar-cell">
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{ width: `${(entry.totalIntensity / maxIntensity) * 100}%` }}
                      />
                    </div>
                  </td>
                  <td className="r num">
                    {isPreview
                      ? '保存后更新'
                      : fmt(deltaByRole.get(entry.roleId) ?? null, 2)}
                  </td>
                  {isEngineering ? <td className="mono">{entry.roleId}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="page-note">
          「较基线增减」取自多方案对比接口的当前情景行；草稿预览态保存后才会更新。
        </p>
      </div>

      <div className="panel-card">
        <h3>全量流线明细</h3>
        <div className="chip-row">
          {CATEGORY_OPTIONS.map((option) => (
            <button
              key={option.key}
              type="button"
              className={`chip${category === option.key ? ' active' : ''}`}
              onClick={() => setCategory(option.key)}
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className="chip-row">
          {MODE_OPTIONS.map((option) => (
            <button
              key={option.key}
              type="button"
              className={`chip${mode === option.key ? ' active' : ''}`}
              onClick={() => setMode(option.key)}
            >
              {option.label}
            </button>
          ))}
          <span className="page-note" style={{ margin: 0 }}>
            {`共 ${filteredFlows.length} / ${flows.length} 条`}
          </span>
        </div>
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
              {isEngineering ? <th>流线编号</th> : null}
            </tr>
          </thead>
          <tbody>
            {filteredFlows.map((flow) => (
              <tr
                key={flow.flowId}
                className="clickable-row"
                onClick={() => locate({ type: 'flow', id: flow.flowId })}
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
                {isEngineering ? <td className="mono">{flow.flowId}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </PageShell>
  );
}
