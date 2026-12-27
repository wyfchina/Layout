import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';

import { ActualComparePanel } from '../components/ActualComparePanel';
import { FromToMatrixPanel } from '../components/FromToMatrixPanel';
import { LinkedPreviewCanvas } from '../components/LinkedPreviewCanvas';
import { RealisticLogisticsPanel } from '../components/RealisticLogisticsPanel';
import type { Selection } from '../store/useWorkbench';
import { useWorkbench } from '../store/useWorkbench';
import { categoryLabel, fmt, modeLabel } from '../utils/labels';
import { stationBadgeText, tripsBadgeText } from '../utils/spotlight';
import {
  SPLIT_DEFAULT_PCT,
  SPLIT_MAX_PCT,
  SPLIT_MIN_PCT,
  readSplitPercent,
  splitPercentFromClientX,
  splitPercentFromKey,
  writeSplitPercent,
  type SplitStorage,
} from '../utils/split';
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

/** 取浏览器本地存储；不可用（隐私模式 / 沙箱 / 非浏览器环境）时返回 null，由 split.ts 回落默认值 */
function splitStorage(): SplitStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function FlowsPage() {
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isPreview = useWorkbench((s) => s.isPreview);
  const selection = useWorkbench((s) => s.selection);
  const select = useWorkbench((s) => s.select);
  const setLayer = useWorkbench((s) => s.setLayer);
  const layers = useWorkbench((s) => s.layers);
  const toggleLayer = useWorkbench((s) => s.toggleLayer);
  const setRouteMode = useWorkbench((s) => s.setRouteMode);
  const setNav = useWorkbench((s) => s.setNav);

  const [category, setCategory] = useState('all');
  const [mode, setMode] = useState('all');
  const [leftTab, setLeftTab] = useState<'tables' | 'matrix' | 'realistic' | 'actual'>('tables');

  // 左右分栏可调：拖动分隔条 / 方向键 / 双击恢复默认，放大某一边时另一侧仍留最小可用宽度
  // 宽度写入 localStorage（键 layout.flows.leftPct），刷新页面后保持上次调节结果
  const [leftPct, setLeftPct] = useState(() => readSplitPercent(splitStorage()));
  const [splitDragging, setSplitDragging] = useState(false);
  const splitRef = useRef<HTMLDivElement>(null);
  const splitDragRef = useRef(false);

  useEffect(() => {
    writeSplitPercent(splitStorage(), leftPct);
  }, [leftPct]);

  const onSplitterDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    // preventDefault 会连带取消默认聚焦，这里显式聚焦，保证点过之后方向键立即可用
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    splitDragRef.current = true;
    setSplitDragging(true);
  };

  const onSplitterMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!splitDragRef.current) return;
    const host = splitRef.current;
    if (!host) return;
    const rect = host.getBoundingClientRect();
    setLeftPct(splitPercentFromClientX(rect.left, rect.width, event.clientX));
  };

  const onSplitterUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!splitDragRef.current) return;
    splitDragRef.current = false;
    setSplitDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const onSplitterKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const next = splitPercentFromKey(leftPct, event.key);
    if (next === null) return;
    event.preventDefault();
    setLeftPct(next);
  };

  const splitStyle = { '--flows-left': `${leftPct}%` } as CSSProperties;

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

  /**
   * 同屏联动：点击表格行只更新本页焦点与右侧预览图，**不再跳回画布**。
   * 同时按对象类型自动开启所需图层，让聚光灯高亮与关联流线可见。
   */
  const focus = (next: Selection) => {
    select(next);
    if (next.type === 'role') {
      setLayer('heatmap', true);
      setLayer('stations', true);
      setLayer('flows', true);
    } else if (next.type === 'edge') {
      setLayer('aisleLoad', true);
      setLayer('aisles', true);
      setLayer('flows', true);
    } else if (next.type === 'flow') {
      setRouteMode('actual');
      setLayer('flows', true);
      setLayer('stations', true);
    } else if (next.type === 'pair') {
      // 阶段 6A-2：计划实际对账的偏差行按起止工位对聚光灯，需点亮流线与工位图层
      setRouteMode('actual');
      setLayer('flows', true);
      setLayer('stations', true);
    }
  };

  const isFocused = (type: Selection['type'], id: string): boolean =>
    selection?.type === type && selection.id === id;

  const focusSummary = useMemo(() => {
    if (!selection) return '点击左侧任意行，在此聚光灯高亮对应对象';
    if (selection.type === 'role') {
      const entry = heatRows.find((row) => row.roleId === selection.id);
      if (!entry) return '当前焦点：工位';
      const badge = stationBadgeText(entry);
      return `当前焦点：工位「${entry.roleName}」${badge ? ` · ${badge}` : ''}`;
    }
    if (selection.type === 'edge') {
      const load = edgeLoads.find((row) => row.edgeId === selection.id);
      if (!load) return '当前焦点：通道段';
      return `当前焦点：通道段「${edgeName(load.edgeId)}」· ${tripsBadgeText(load.totalTrips)}`;
    }
    if (selection.type === 'flow') {
      const flow = flows.find((row) => row.flowId === selection.id);
      if (!flow) return '当前焦点：流线';
      return `当前焦点：流线「${flow.displayName}」（${flow.fromRoleName} → ${flow.toRoleName}）`;
    }
    if (selection.type === 'pair' && selection.fromRoleId && selection.toRoleId) {
      const fromName =
        heatRows.find((row) => row.roleId === selection.fromRoleId)?.roleName ?? '起点工位';
      const toName =
        heatRows.find((row) => row.roleId === selection.toRoleId)?.roleName ?? '终点工位';
      return `当前焦点：起止工位对「${fromName} → ${toName}」`;
    }
    return '点击左侧任意行，在此聚光灯高亮对应对象';
  }, [selection, heatRows, edgeLoads, flows, layout]);

  return (
    <PageShell
      title="流线与热力分析"
      width="wide"
      lead="通道段负荷、工位搬运强度与全量流线明细；点击任意行在本页右侧预览图聚光灯高亮，需要编辑时再点「去主画布编辑 ↗」"
    >
      <div
        ref={splitRef}
        className={`flows-split${splitDragging ? ' dragging' : ''}`}
        style={splitStyle}
      >
        <div className="flows-tables">
          <div className="flows-tabs" role="tablist" aria-label="左侧栏切换">
            <button
              type="button"
              role="tab"
              aria-selected={leftTab === 'tables'}
              className={`chip${leftTab === 'tables' ? ' active' : ''}`}
              onClick={() => setLeftTab('tables')}
            >
              流线与负荷表
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={leftTab === 'matrix'}
              className={`chip${leftTab === 'matrix' ? ' active' : ''}`}
              onClick={() => setLeftTab('matrix')}
            >
              From-To 矩阵
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={leftTab === 'realistic'}
              className={`chip${leftTab === 'realistic' ? ' active' : ''}`}
              onClick={() => setLeftTab('realistic')}
            >
              真实搬运核算
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={leftTab === 'actual'}
              className={`chip${leftTab === 'actual' ? ' active' : ''}`}
              onClick={() => setLeftTab('actual')}
            >
              计划实际对账
            </button>
          </div>

          {leftTab === 'realistic' ? (
            <RealisticLogisticsPanel onFocus={focus} isFocused={isFocused} />
          ) : null}

          {leftTab === 'actual' ? (
            <ActualComparePanel onFocus={focus} isFocused={isFocused} />
          ) : null}

          {leftTab === 'matrix' ? (
            <div className="table-scroll">
              <div className="panel-card">
                <h3>From-To 矩阵</h3>
                <p className="panel-lead">
                  行 = 起点工位，列 = 终点工位；点击单元格在本页右侧预览图聚光灯高亮该起止对，不跳页。
                </p>
                <FromToMatrixPanel />
              </div>
            </div>
          ) : null}

          {leftTab === 'tables' ? (
            <>
          <div className="panel-card">
            <h3>通道段负荷排行</h3>
            <p className="panel-lead">
              按当前评估周期车次倒序；车次、净宽与方式分布均取自后端评估回执。
            </p>
            {edgeLoads.length === 0 ? (
              <p className="page-note">当前情景没有通道负荷数据。</p>
            ) : (
              <div className="table-scroll">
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
                      className={`clickable-row${isFocused('edge', load.edgeId) ? ' row-focus' : ''}`}
                      onClick={() => focus({ type: 'edge', id: load.edgeId })}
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
              </div>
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
              <div className="table-scroll">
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
                      className={`clickable-row${isFocused('role', entry.roleId) ? ' row-focus' : ''}`}
                      onClick={() => focus({ type: 'role', id: entry.roleId })}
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
              </div>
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
            <div className="table-scroll">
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
                    className={`clickable-row${isFocused('flow', flow.flowId) ? ' row-focus' : ''}`}
                    onClick={() => focus({ type: 'flow', id: flow.flowId })}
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
          </div>
            </>
          ) : null}
        </div>

        <div
          className="flows-splitter"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整左右分栏宽度（方向键微调，双击恢复默认）"
          aria-valuemin={SPLIT_MIN_PCT}
          aria-valuemax={SPLIT_MAX_PCT}
          aria-valuenow={Math.round(leftPct)}
          tabIndex={0}
          onPointerDown={onSplitterDown}
          onPointerMove={onSplitterMove}
          onPointerUp={onSplitterUp}
          onPointerCancel={onSplitterUp}
          onKeyDown={onSplitterKeyDown}
          onDoubleClick={() => setLeftPct(SPLIT_DEFAULT_PCT)}
        />

        <div className="flows-preview">
          <LinkedPreviewCanvas
            subtitle={focusSummary}
            actions={
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                {/*
                  本页点击表格行会自动开启热力圆点（图层浮层只挂在主画布，本页没有图层入口），
                  这里给一个就地开关，保证「选中后能取消」。
                */}
                <button
                  type="button"
                  className={`chip${layers.heatmap ? ' active' : ''}`}
                  aria-pressed={layers.heatmap}
                  title="显示 / 隐藏工位搬运热力圆点；点击表格行会自动开启，可在此随时取消"
                  onClick={() => toggleLayer('heatmap')}
                >
                  热力圆点
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => setNav('canvas')}
                  title="跳回主画布继续编辑，保留当前选中对象"
                >
                  去主画布编辑 ↗
                </button>
              </div>
            }
          />
        </div>
      </div>
    </PageShell>
  );
}
