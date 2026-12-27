import { useEffect, useMemo, useState } from 'react';

import { api, ApiError } from '../api/client';
import type {
  CaseDetail,
  ContractIssue,
  JobView,
  Layout2D,
  MipBackend,
  OptimizationCandidate,
  ParetoMetric,
  ParetoOptimizeRequest,
  ParetoSubmitResponse,
  SolverOptView,
} from '../api/types';
import { barPercent, fmt, jobStatusLabel } from '../utils/labels';
import {
  MAX_BUDGET_LEVELS,
  MAX_OPEN_CORRIDORS_OPTIONS,
  PARETO_METRIC_OPTIONS,
  axisTicks,
  bestPointWithinBudget,
  budgetSliderMax,
  budgetSummaryText,
  buildParetoScale,
  corridorDraftToInput,
  investmentBadgeText,
  investmentText,
  maxOpenCorridorsText,
  metricValueText,
  namesText,
  openedCorridorNames,
  opexSavingText,
  paretoAxisLabel,
  paretoMetricLabel,
  paretoRankText,
  paretoRoleText,
  paretoScreenPoints,
  paretoStepPath,
  paretoX,
  paretoY,
  parseBudgetLevels,
  parseOptionalCount,
  paybackText,
  relocatedRoleNames,
  validateCorridorDraft,
  type CorridorDraft,
} from '../utils/stage5b';
import { CorridorConfigEditor } from './CorridorConfigEditor';

const TERMINAL_STATUS = ['completed', 'failed', 'cancelled'];
const CHART_W = 640;
const CHART_H = 300;
/** 绘图区四周边距：较 5B-2 首版（44）加大，为右端标签与顶部标签留出安全边距 */
const CHART_PAD = 56;
/** X 轴刻度文字基线相对绘图区底边的下移量，给底部圆点的「走廊」徽标留出净空 */
const CHART_TICK_DY = 18;
const PLOT_LEFT = CHART_PAD;
const PLOT_RIGHT = CHART_W - CHART_PAD;
const PLOT_BOTTOM = CHART_H - CHART_PAD;
/** 圆点距绘图区左右边界 ≤ 该值即视为「贴左 / 贴右」，标签改用 start / end 锚点 */
const LABEL_EDGE_SLACK = 12;
const LABEL_FONT_PX = 11;
const LABEL_DY = 14;
const LABEL_INSET = 4;
const BADGE_W = 30;
const BADGE_H = 14;
const BADGE_GAP = 12;
const BADGE_DY = 9;

export interface ParetoPanelProps {
  caseId: string | null;
  scenarioId: string | null;
  caseDetail: CaseDetail | null;
  layout: Layout2D | null;
  /** 当前任务（仅 jobKind === 'pareto' 时渲染结果；轮询与取消由父组件复用 #19 / #20） */
  job: JobView | null;
  isRunning: boolean;
  canRun: boolean;
  mipBackend: MipBackend;
  gurobiThreads: number;
  /** 自动候选槽位装配出的本次运行内存覆写（仅本次运行生效，不写入情景） */
  overrideView: SolverOptView | null;
  /** 沿用单次寻优页求解设置的说明文案（父组件拼接，避免重复渲染控件） */
  settingsNote: string;
  isEngineering: boolean;
  adoptBusy: boolean;
  onJobCreated: (created: ParetoSubmitResponse) => void;
  onCancel: () => void;
  onAdopt: (point: OptimizationCandidate) => void;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : String(error);
}

/** 估算 SVG 文本宽度（viewBox 单位）：CJK / 全角按字号计，其余按 0.56 字号计 */
function estimateLabelWidth(text: string, fontSize: number): number {
  let width = 0;
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0;
    width += code > 0x2e80 ? fontSize : fontSize * 0.56;
  }
  return width;
}

/**
 * 圆点标签锚点：贴绘图区左边界用 start、贴右边界用 end、其余用 middle；
 * 先兜底「整段标签会溢出 SVG 视口」的极端情况，确保最右端长标签零截断。
 */
function labelAnchor(sx: number, halfWidth: number): 'start' | 'middle' | 'end' {
  if (sx - halfWidth < 0) return 'start';
  if (sx + halfWidth > CHART_W) return 'end';
  if (sx - PLOT_LEFT <= LABEL_EDGE_SLACK) return 'start';
  if (PLOT_RIGHT - sx <= LABEL_EDGE_SLACK) return 'end';
  return 'middle';
}

/**
 * 阶段 5B-2：预算折中 Pareto 与备选走廊联合寻优面板（#46 + #19 + #21）。
 * 全部指标、可行性与经济性数值均取自后端回执；本组件只做配置、绘图与联动，不做任何前端估算。
 */
export function ParetoPanel({
  caseId,
  scenarioId,
  caseDetail,
  layout,
  job,
  isRunning,
  canRun,
  mipBackend,
  gurobiThreads,
  overrideView,
  settingsNote,
  isEngineering,
  adoptBusy,
  onJobCreated,
  onCancel,
  onAdopt,
}: ParetoPanelProps) {
  // ---- 预算与目标配置 ----
  const [budgetMode, setBudgetMode] = useState<'auto' | 'custom'>('auto');
  const [budgetText, setBudgetText] = useState('');
  const [maxRelocatedText, setMaxRelocatedText] = useState('');
  const [metric, setMetric] = useState<ParetoMetric>('tvdActualPr');
  const [maxOpenCorridors, setMaxOpenCorridors] = useState(1);
  const [drafts, setDrafts] = useState<CorridorDraft[]>([]);
  const [showValidation, setShowValidation] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [corridorIssues, setCorridorIssues] = useState<ContractIssue[]>([]);

  // ---- 结果联动 ----
  const [selectedRank, setSelectedRank] = useState<number | null>(null);
  const [budget, setBudget] = useState<number | null>(null);

  const paretoJob = job?.jobKind === 'pareto' ? job : null;
  const frontier = paretoJob?.paretoFrontier ?? [];
  const metricUsed = (paretoJob?.paretoMetric as ParetoMetric | undefined) ?? metric;
  const sliderMax = budgetSliderMax(frontier);
  const budgetValue = budget === null ? sliderMax : Math.min(Math.max(budget, 0), sliderMax);
  const best = bestPointWithinBudget(frontier, budgetValue);
  const bestRank = best ? (best.frontierRank ?? best.rank ?? null) : null;

  const scale = useMemo(() => buildParetoScale(frontier), [frontier]);
  const screen = useMemo(
    () => paretoScreenPoints(frontier, scale, CHART_W, CHART_H, CHART_PAD),
    [frontier, scale],
  );
  const xTicks = useMemo(() => axisTicks(scale.xMin, scale.xMax, 4), [scale]);
  const yTicks = useMemo(() => axisTicks(scale.yMin, scale.yMax, 4), [scale]);
  const sliderStep = Math.max(1, Math.round(sliderMax / 200));

  // 换任务即清空选中与预算筛选，避免跨任务误读
  useEffect(() => {
    setSelectedRank(null);
    setBudget(null);
  }, [paretoJob?.jobId]);

  const handleSubmit = async () => {
    if (!caseId || !scenarioId) return;
    setShowValidation(true);
    setSubmitError(null);
    setCorridorIssues([]);
    const levels =
      budgetMode === 'custom' ? parseBudgetLevels(budgetText) : { values: null, error: null };
    if (levels.error) {
      setSubmitError(levels.error);
      return;
    }
    const count = parseOptionalCount(maxRelocatedText, '最多搬迁工位数');
    if (count.error) {
      setSubmitError(count.error);
      return;
    }
    const draftIssues = drafts.flatMap((draft) => validateCorridorDraft(draft));
    if (draftIssues.length > 0) {
      setSubmitError('备选走廊表单尚未填写完整，请按各走廊下方的提示修正后再提交');
      return;
    }
    const body: ParetoOptimizeRequest = {
      mipBackend,
      gurobiThreads,
      paretoMetric: metric,
      maxOpenCorridors,
    };
    if (levels.values) body.budgetLevels = levels.values;
    if (count.value !== null) body.maxRelocatedCount = count.value;
    if (overrideView) body.solverOptOverride = overrideView;
    if (drafts.length > 0) body.candidateCorridors = drafts.map(corridorDraftToInput);
    setSubmitting(true);
    try {
      const created = await api.submitParetoOptimize(caseId, scenarioId, body);
      onJobCreated(created);
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 422 &&
        error.errorCode === 'CORRIDOR_VALIDATION_FAILED'
      ) {
        setCorridorIssues(error.issues);
        setSubmitError('备选走廊未通过后端校验，请按各走廊下方的提示修正后再提交');
      } else {
        setSubmitError(errorText(error));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const anchors = caseDetail?.anchors;
  const summaries = paretoJob?.corridorSummaries ?? [];
  const allPoints = paretoJob?.allBudgetPoints ?? [];

  return (
    <>
      <div className="panel-grid-2">
        {/* 左：预算档位、搬迁上限、优化目标与走廊开启数 */}
        <div className="panel-card">
          <h3>预算折中配置</h3>
          <p className="panel-lead">
            按预算档位扫描「投入—搬运距离」前沿：投入与指标全部取自后端回执，本页不做任何前端估算。
          </p>
          <p className="page-note">{settingsNote}</p>

          <div className="chip-row">
            <button
              type="button"
              className={`chip${budgetMode === 'auto' ? ' active' : ''}`}
              onClick={() => setBudgetMode('auto')}
            >
              自动 5 档（0%–100%）
            </button>
            <button
              type="button"
              className={`chip${budgetMode === 'custom' ? ' active' : ''}`}
              onClick={() => setBudgetMode('custom')}
            >
              自定义档位
            </button>
          </div>
          {budgetMode === 'custom' ? (
            <div className="field">
              <label htmlFor="pareto-budget-levels">
                {`预算档位（元，逗号分隔，最多 ${MAX_BUDGET_LEVELS} 档）`}
              </label>
              <input
                id="pareto-budget-levels"
                type="text"
                value={budgetText}
                placeholder="例如：0, 50000"
                onChange={(event) => setBudgetText(event.target.value)}
              />
              <p className="page-note">留空按自动 5 档处理；去重与升序由后端口径处理。</p>
            </div>
          ) : (
            <p className="page-note">按最大可投入金额自动生成 0% / 25% / 50% / 75% / 100% 五档。</p>
          )}

          <div className="form-row">
            <div className="field">
              <label htmlFor="pareto-max-relocated">最多搬迁工位数（可选）</label>
              <input
                id="pareto-max-relocated"
                type="number"
                min={0}
                step={1}
                value={maxRelocatedText}
                placeholder="留空表示不限"
                onChange={(event) => setMaxRelocatedText(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pareto-metric">优化目标</label>
              <select
                id="pareto-metric"
                value={metric}
                onChange={(event) => setMetric(event.target.value as ParetoMetric)}
              >
                {PARETO_METRIC_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="field">
            <label htmlFor="pareto-max-open">最多同时开启走廊数</label>
            <select
              id="pareto-max-open"
              value={maxOpenCorridors}
              onChange={(event) => setMaxOpenCorridors(Number(event.target.value))}
            >
              {MAX_OPEN_CORRIDORS_OPTIONS.map((count) => (
                <option key={count} value={count}>
                  {maxOpenCorridorsText(count)}
                </option>
              ))}
            </select>
          </div>

          <div className="finding-foot">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!canRun || submitting || isRunning}
              onClick={() => void handleSubmit()}
            >
              {submitting ? '提交中…' : isRunning ? '求解中…' : '开始预算折中寻优'}
            </button>
            {isRunning ? (
              <button type="button" className="btn btn-ghost" onClick={onCancel}>
                取消
              </button>
            ) : null}
            <span className="mini-pill pill-warn">基于未批准估算</span>
            {paretoJob ? (
              <span className="mini-pill pill-muted">
                {`${jobStatusLabel(paretoJob.status)} · 已用 ${fmt(paretoJob.elapsedSec, 2)} 秒`}
              </span>
            ) : null}
          </div>

          {submitError ? <div className="pareto-error">{submitError}</div> : null}
          {paretoJob && !TERMINAL_STATUS.includes(paretoJob.status) ? (
            <div className="progress-line">
              <div className="bar-track">
                <div
                  className="bar-fill"
                  style={{ width: `${barPercent(paretoJob.progress, 1)}%` }}
                />
              </div>
              <span className="num page-note">{`${fmt(paretoJob.progress * 100, 0)}%`}</span>
            </div>
          ) : null}
        </div>

        {/* 右：备选走廊编辑器（≤ 5 条） */}
        <div className="panel-card">
          <h3>备选走廊（可选）</h3>
          <p className="panel-lead">
            最多配置 5 条候选通道；几何与契约校验由后端同步裁决，校验未通过时逐条高亮并给出中文原因。
          </p>
          <CorridorConfigEditor
            layout={layout}
            drafts={drafts}
            onChange={setDrafts}
            issues={corridorIssues}
            showValidation={showValidation}
            isEngineering={isEngineering}
            disabled={isRunning}
          />
        </div>
      </div>

      {paretoJob?.status === 'failed' ? (
        <div className="rule-card">
          <div className="rule-card-head">
            <span>未找到可行前沿</span>
            <span className="mini-pill pill-bad">失败</span>
          </div>
          <div className="tri-part">
            <div className="k">原因</div>
            <div className="v">{paretoJob.error ?? '求解器未返回可行方案。'}</div>
          </div>
        </div>
      ) : null}

      {paretoJob?.status === 'completed' ? (
        frontier.length === 0 ? (
          <div className="panel-card">
            <p className="page-note">本次扫描没有返回前沿方案。</p>
          </div>
        ) : (
          <>
            {/* 扫描口径摘要 */}
            <div className="panel-card">
              <h3>扫描口径</h3>
              <div className="stat-mini-grid">
                <div className="stat-mini">
                  <div className="l">预算档位（元）</div>
                  <div className="v num">
                    {(paretoJob.budgetLevels ?? []).length > 0
                      ? (paretoJob.budgetLevels ?? []).map((level) => fmt(level, 0)).join(' / ')
                      : '—'}
                  </div>
                </div>
                <div className="stat-mini">
                  <div className="l">最多同时开启走廊</div>
                  <div className="v">
                    {paretoJob.maxOpenCorridors === undefined ||
                    paretoJob.maxOpenCorridors === null
                      ? '—'
                      : maxOpenCorridorsText(paretoJob.maxOpenCorridors)}
                  </div>
                </div>
                <div className="stat-mini">
                  <div className="l">最大可投入</div>
                  <div className="v num">{investmentText(paretoJob.maxInvestment ?? null)}</div>
                </div>
                <div className="stat-mini">
                  <div className="l">投入口径</div>
                  <div className="v">
                    {paretoJob.investmentIsUnapproved ? '基于未批准估算' : '—'}
                  </div>
                </div>
              </div>

              {/* 原生轻量 SVG Pareto 折中图（全令牌配色） */}
              <h3>Pareto 前沿</h3>
              <svg
                className="pareto-chart"
                viewBox={`0 0 ${CHART_W} ${CHART_H}`}
                role="img"
                aria-label="投入与指标的前沿折中图"
              >
                {yTicks.map((tick) => {
                  const y = paretoY(scale, tick, CHART_H, CHART_PAD);
                  return (
                    <g key={`y-${tick}`}>
                      <line
                        x1={CHART_PAD}
                        y1={y}
                        x2={CHART_W - CHART_PAD}
                        y2={y}
                        style={{ stroke: 'var(--pareto-grid)', strokeWidth: 1 }}
                      />
                      <text
                        x={CHART_PAD - 6}
                        y={y}
                        textAnchor="end"
                        dominantBaseline="central"
                        className="pareto-tick num"
                      >
                        {fmt(tick, 1)}
                      </text>
                    </g>
                  );
                })}
                {xTicks.map((tick) => {
                  const x = paretoX(scale, tick, CHART_W, CHART_PAD);
                  return (
                    <g key={`x-${tick}`}>
                      <line
                        x1={x}
                        y1={CHART_PAD}
                        x2={x}
                        y2={CHART_H - CHART_PAD}
                        style={{ stroke: 'var(--pareto-grid)', strokeWidth: 1 }}
                      />
                      <text
                        x={x}
                        y={PLOT_BOTTOM + CHART_TICK_DY}
                        textAnchor="middle"
                        className="pareto-tick num"
                      >
                        {fmt(tick, 0)}
                      </text>
                    </g>
                  );
                })}
                <text
                  x={CHART_W / 2}
                  y={CHART_H - 6}
                  textAnchor="middle"
                  className="pareto-axis-label"
                >
                  总投入（元）
                </text>
                <text x={10} y={16} textAnchor="start" className="pareto-axis-label">
                  {paretoAxisLabel(metricUsed)}
                </text>
                {screen.length > 1 ? (
                  <path
                    d={paretoStepPath(screen)}
                    style={{ fill: 'none', stroke: 'var(--pareto-line)', strokeWidth: 2 }}
                  />
                ) : null}
                {screen.map((item) => {
                  const point = item.point as OptimizationCandidate;
                  const rank = point.frontierRank ?? point.rank;
                  const isSelected = selectedRank === rank;
                  const isBest = bestRank !== null && bestRank === rank;
                  const hasCorridor = (point.openedCorridors ?? []).length > 0;
                  const label = paretoRoleText(point);
                  const halfWidth = estimateLabelWidth(label, LABEL_FONT_PX) / 2;
                  const anchor = labelAnchor(item.sx, halfWidth);
                  const labelX =
                    anchor === 'start'
                      ? item.sx + LABEL_INSET
                      : anchor === 'end'
                        ? item.sx - LABEL_INSET
                        : item.sx;
                  // 「走廊」徽标：贴圆点右侧并垂直居中略偏上，避开上方标签行与下方 X 轴刻度数字；右侧空间不足时改放左侧
                  const badgeOnLeft = item.sx + BADGE_GAP + BADGE_W > CHART_W;
                  const badgeX = badgeOnLeft
                    ? item.sx - BADGE_GAP - BADGE_W
                    : item.sx + BADGE_GAP;
                  const badgeY = item.sy - BADGE_DY;
                  return (
                    <g
                      key={`point-${rank}`}
                      data-pareto-rank={rank}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setSelectedRank(rank)}
                    >
                      {isBest ? (
                        <circle
                          cx={item.sx}
                          cy={item.sy}
                          r={11}
                          style={{
                            fill: 'none',
                            stroke: 'var(--pareto-point-active)',
                            strokeWidth: 1.6,
                            strokeDasharray: '4 3',
                          }}
                        />
                      ) : null}
                      <circle
                        cx={item.sx}
                        cy={item.sy}
                        r={isSelected ? 6.5 : 5}
                        style={{
                          fill: isSelected
                            ? 'var(--pareto-point-active)'
                            : 'var(--pareto-point)',
                          stroke: 'var(--color-surface)',
                          strokeWidth: 1.2,
                        }}
                      />
                      {hasCorridor ? (
                        <g>
                          <rect
                            x={badgeX}
                            y={badgeY}
                            width={BADGE_W}
                            height={BADGE_H}
                            rx={7}
                            style={{ fill: 'var(--pareto-corridor-badge)' }}
                          />
                          <text
                            x={badgeX + BADGE_W / 2}
                            y={badgeY + BADGE_H / 2}
                            textAnchor="middle"
                            dominantBaseline="central"
                            className="pareto-badge-text"
                          >
                            走廊
                          </text>
                        </g>
                      ) : null}
                      <text
                        x={labelX}
                        y={item.sy - LABEL_DY}
                        textAnchor={anchor}
                        className="pareto-point-label"
                      >
                        {label}
                      </text>
                    </g>
                  );
                })}
              </svg>
              {screen.length === 0 ? (
                <p className="page-note">前沿点缺少投入或指标数值，无法绘制折中图。</p>
              ) : null}

              {/* 预算筛选滑块 */}
              <div className="pareto-slider">
                <label htmlFor="pareto-budget-slider">
                  {`预算筛选：${fmt(budgetValue, 0)} 元`}
                </label>
                <input
                  id="pareto-budget-slider"
                  type="range"
                  min={0}
                  max={sliderMax}
                  step={sliderStep}
                  value={budgetValue}
                  onChange={(event) => setBudget(Number(event.target.value))}
                />
                <div className="page-note">{budgetSummaryText(best, metricUsed)}</div>
              </div>
            </div>

            {/* 前沿方案对比表 */}
            <div className="panel-card">
              <h3>前沿方案对比</h3>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>排名</th>
                      <th>方案角色</th>
                      <th className="r">总投入</th>
                      <th>移动工位</th>
                      <th>开启备选走廊</th>
                      <th className="r">{paretoMetricLabel(metricUsed)}</th>
                      <th className="r">年节约成本</th>
                      <th className="r">静态回收期</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {frontier.map((point) => {
                      const rank = point.frontierRank ?? point.rank;
                      const unapproved =
                        point.investmentIsUnapproved ?? paretoJob.investmentIsUnapproved ?? false;
                      const badge = investmentBadgeText(unapproved);
                      return (
                        <tr
                          key={`row-${rank}`}
                          data-pareto-rank={rank}
                          className={selectedRank === rank ? 'selected-row' : undefined}
                          onClick={() => setSelectedRank(rank)}
                        >
                          <td className="num">{paretoRankText(point)}</td>
                          <td>{paretoRoleText(point)}</td>
                          <td className="r num">
                            {investmentText(point.totalInvestment ?? null)}
                            {badge ? (
                              <span className="mini-pill pill-warn" style={{ marginLeft: 6 }}>
                                {badge}
                              </span>
                            ) : null}
                          </td>
                          <td>{namesText(relocatedRoleNames(point, anchors), '不移动工位')}</td>
                          <td>{namesText(openedCorridorNames(point), '未开启备选走廊')}</td>
                          <td className="r num">
                            {metricValueText(metricUsed, point.metricValue ?? null)}
                          </td>
                          <td className="r num">{opexSavingText(point.annualOpexSaving ?? null)}</td>
                          <td className="r num">
                            {paybackText(point.paybackYears ?? null, {
                              totalInvestment: point.totalInvestment ?? null,
                              annualOpexSaving: point.annualOpexSaving ?? null,
                            })}
                          </td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-sm"
                              disabled={
                                adoptBusy || isRunning || typeof point.frontierRank !== 'number'
                              }
                              onClick={(event) => {
                                event.stopPropagation();
                                onAdopt(point);
                              }}
                            >
                              采纳为草稿
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            {/* 备选走廊收益汇总 */}
            <div className="panel-card">
              <h3>备选走廊收益汇总</h3>
              {summaries.length === 0 ? (
                <p className="page-note">本次扫描未配置备选走廊，或没有走廊入选前沿。</p>
              ) : (
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>走廊</th>
                        <th className="r">建设费用</th>
                        <th className="r">前沿入选次数</th>
                        <th className="r">最低开启预算</th>
                        {isEngineering ? <th>走廊标识</th> : null}
                      </tr>
                    </thead>
                    <tbody>
                      {summaries.map((summary) => (
                        <tr key={summary.corridorId}>
                          <td>{summary.label}</td>
                          <td className="r num">{investmentText(summary.constructionCost)}</td>
                          <td className="r num">{summary.frontierCount}</td>
                          <td className="r num">
                            {summary.minOpenBudget === null || summary.minOpenBudget === undefined
                              ? '—（从未入选前沿）'
                              : investmentText(summary.minOpenBudget)}
                          </td>
                          {isEngineering ? (
                            <td className="mono">{summary.corridorId}</td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {isEngineering ? (
                <details className="tech-fold" open>
                  <summary>工程视角：全部预算档位点与原始求解统计</summary>
                {allPoints.length === 0 ? (
                  <p className="page-note">后端未返回全部预算档位点。</p>
                ) : (
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th className="r">预算档位</th>
                          <th className="r">总投入</th>
                          <th className="r">{paretoMetricLabel(metricUsed)}</th>
                          <th>角色</th>
                          <th>走廊标识</th>
                        </tr>
                      </thead>
                      <tbody>
                        {allPoints.map((point, index) => (
                          <tr key={`all-${index}`}>
                            <td className="r num">{fmt(point.budgetLevel ?? 0, 0)}</td>
                            <td className="r num">{investmentText(point.totalInvestment ?? null)}</td>
                            <td className="r num">
                              {metricValueText(metricUsed, point.metricValue ?? null)}
                            </td>
                            <td>{point.roleLabel ?? '—'}</td>
                            <td className="mono">
                              {(point.openedCorridors ?? [])
                                .map((corridor) => corridor.corridorId)
                                .join(', ') || '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                  <div className="code-block">{JSON.stringify(paretoJob.solverStats ?? {})}</div>
                </details>
              ) : null}
            </div>
          </>
        )
      ) : null}
    </>
  );
}
