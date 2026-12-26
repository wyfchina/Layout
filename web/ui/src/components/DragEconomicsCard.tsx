/**
 * 阶段 5A-2 任务3：画布拖拽即时算账卡片。
 * - 仅在草稿存在未保存改动（或预览态与参考快照有差异）时浮出于画布右下角；
 * - 全部数值来自「当前预览回执」与「参考回执（上次保存 / 现状基线）」的差值，零前端估距或估工时；
 * - 任一方存在断路流线时，年化成本差与静态回收期显示「—」并说明口径不完整；
 * - 估算搬迁投资仅存组件 state（绝不落盘），固定标注「基于未批准估算」；
 * - 底部「撤回本步」「保存落盘」与顶栏共用同一 canSave() 守卫。
 */

import { useEffect, useMemo, useState, type SyntheticEvent } from 'react';

import { api } from '../api/client';
import type { EvaluationPayload, Layout2D } from '../api/types';
import { canSave, useWorkbench } from '../store/useWorkbench';
import { fmt } from '../utils/labels';
import { computeDragEconomics, type DragEconomics } from '../utils/stage5a';

type ReferenceMode = 'saved' | 'baseline';

interface BaselineState {
  status: 'idle' | 'loading' | 'ready' | 'error';
  layout: Layout2D | null;
  evaluation: EvaluationPayload | null;
  name: string | null;
  message: string | null;
}

const IDLE_BASELINE: BaselineState = {
  status: 'idle',
  layout: null,
  evaluation: null,
  name: null,
  message: null,
};

function signed(value: number | null, digits: number): string {
  if (value === null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${fmt(value, digits)}`;
}

/** lowerIsBetter=true：负值（下降）为改善 */
function deltaClass(value: number | null, lowerIsBetter: boolean): string {
  if (value === null || !Number.isFinite(value) || value === 0) return 'econ-muted';
  const improved = lowerIsBetter ? value < 0 : value > 0;
  return improved ? 'econ-good' : 'econ-bad';
}

function stopCanvasEvent(event: SyntheticEvent): void {
  event.stopPropagation();
}

export function DragEconomicsCard() {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const scenario = useWorkbench((s) => s.scenario);
  const layout = useWorkbench((s) => s.layout);
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const dirty = useWorkbench((s) => s.dirty);
  const isPreview = useWorkbench((s) => s.isPreview);
  const previewPending = useWorkbench((s) => s.previewPending);
  const savedLayoutSnapshot = useWorkbench((s) => s.savedLayoutSnapshot);
  const savedEvaluationSnapshot = useWorkbench((s) => s.savedEvaluationSnapshot);
  const viewMode = useWorkbench((s) => s.viewMode);
  const select = useWorkbench((s) => s.select);
  const setLayer = useWorkbench((s) => s.setLayer);
  const undo = useWorkbench((s) => s.undo);
  const save = useWorkbench((s) => s.save);
  const saveAllowed = useWorkbench(canSave);

  const [referenceMode, setReferenceMode] = useState<ReferenceMode>('saved');
  const [collapsed, setCollapsed] = useState(false);
  const [flowsOpen, setFlowsOpen] = useState(false);
  const [capexInput, setCapexInput] = useState<string | null>(null);
  const [baseline, setBaseline] = useState<BaselineState>(IDLE_BASELINE);

  const isEngineering = viewMode === 'engineering';
  const baselineScenarioId = comparison?.baselineScenarioId ?? null;
  const useBaselineScenario = referenceMode === 'baseline' && Boolean(baselineScenarioId) && baselineScenarioId !== scenarioId;

  // 「对比现状基线」需要基线情景的布局与权威回执（对比接口只给指标汇总）
  useEffect(() => {
    if (!useBaselineScenario || !caseId || !baselineScenarioId) {
      setBaseline(IDLE_BASELINE);
      return;
    }
    let cancelled = false;
    setBaseline({ ...IDLE_BASELINE, status: 'loading' });
    void api
      .getScenario(caseId, baselineScenarioId)
      .then((payload) => {
        if (cancelled) return;
        setBaseline({
          status: 'ready',
          layout: (payload.views.layout_2d ?? null) as Layout2D | null,
          evaluation: payload.evaluation,
          name: payload.scenarioMeta.scenarioName ?? baselineScenarioId,
          message: null,
        });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setBaseline({
          ...IDLE_BASELINE,
          status: 'error',
          message: error instanceof Error ? error.message : '基线情景加载失败',
        });
      });
    return () => {
      cancelled = true;
    };
  }, [useBaselineScenario, caseId, baselineScenarioId]);

  const defaultCapex = useMemo(() => {
    const item = caseDetail?.assumptions?.assumptions?.find(
      (assumption) => assumption.assumptionKey === 'conceptualRelocationCapex',
    );
    const value = item?.value;
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  }, [caseDetail]);

  const capexText = capexInput ?? (defaultCapex !== null ? String(defaultCapex) : '');
  const capexValue = useMemo(() => {
    const parsed = Number(capexText);
    return capexText.trim() !== '' && Number.isFinite(parsed) ? parsed : null;
  }, [capexText]);

  const roleNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const role of caseDetail?.anchors.manufacturingRoles ?? []) {
      if (role.id && role.displayName) map[role.id] = role.displayName;
    }
    return map;
  }, [caseDetail]);

  const equipments = useMemo(
    () =>
      (caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => ({
        id: item.id,
        transportMode: item.transportMode,
      })),
    [caseDetail],
  );

  const reference = useMemo(() => {
    if (useBaselineScenario) {
      if (baseline.status === 'ready') {
        return {
          layout: baseline.layout,
          evaluation: baseline.evaluation,
          label: `现状基线「${baseline.name ?? ''}」`,
        };
      }
      return null;
    }
    return {
      layout: savedLayoutSnapshot,
      evaluation: savedEvaluationSnapshot,
      label: '上次保存',
    };
  }, [useBaselineScenario, baseline, savedLayoutSnapshot, savedEvaluationSnapshot]);

  const economics: DragEconomics = useMemo(
    () =>
      computeDragEconomics(
        evaluation,
        reference?.evaluation ?? null,
        layout,
        reference?.layout ?? null,
        capexValue,
        { equipments, roleNames },
      ),
    [evaluation, reference, layout, capexValue, equipments, roleNames],
  );

  const isReadOnly = scenario?.isReadOnly ?? true;
  const visible = !isReadOnly && (dirty || (isPreview && economics.hasReference && economics.hasChange));
  if (!visible) return null;

  const costText = (() => {
    if (economics.costIncomplete) return '—';
    if (economics.annualOpexSaving === null) return '—';
    if (economics.annualOpexSaving > 0) return `年节约 ${fmt(economics.annualOpexSaving, 0)} 元/年`;
    if (economics.annualOpexSaving < 0) return `年增加 ${fmt(-economics.annualOpexSaving, 0)} 元/年`;
    return '持平';
  })();
  const costClass = economics.costIncomplete
    ? 'econ-muted'
    : economics.annualOpexSaving === null || economics.annualOpexSaving === 0
      ? 'econ-muted'
      : economics.annualOpexSaving > 0
        ? 'econ-good'
        : 'econ-bad';

  const summaryLine = [
    `总距 ${signed(economics.tvdDeltaM, 1)} m`,
    `工时 ${signed(economics.hoursDelta.total, 2)} h/日`,
    `成本 ${economics.costIncomplete ? '—' : costText}`,
  ].join(' · ');

  return (
    <div
      className={`econ-card${collapsed ? ' collapsed' : ''}${previewPending ? ' pending' : ''}`}
      onPointerDown={stopCanvasEvent}
      onPointerMove={stopCanvasEvent}
      onPointerUp={stopCanvasEvent}
      onClick={stopCanvasEvent}
      onContextMenu={stopCanvasEvent}
    >
      <div className="econ-head">
        <span className="econ-title">即时算账</span>
        {previewPending ? <span className="mini-pill pill-warn">重算中…</span> : null}
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          onClick={() => setCollapsed((prev) => !prev)}
        >
          {collapsed ? '展开' : '折叠'}
        </button>
      </div>

      {collapsed ? <div className="econ-summary">{summaryLine}</div> : null}

      {collapsed ? null : (
        <>
          <div className="econ-refs">
            <button
              type="button"
              className={`btn btn-sm${referenceMode === 'saved' ? ' btn-primary' : ' btn-ghost'}`}
              onClick={() => setReferenceMode('saved')}
            >
              对比上次保存
            </button>
            <button
              type="button"
              className={`btn btn-sm${referenceMode === 'baseline' ? ' btn-primary' : ' btn-ghost'}`}
              onClick={() => setReferenceMode('baseline')}
            >
              对比现状基线
            </button>
          </div>

          {useBaselineScenario && baseline.status === 'loading' ? (
            <p className="page-note">正在加载基线情景回执…</p>
          ) : null}
          {useBaselineScenario && baseline.status === 'error' ? (
            <p className="page-note" style={{ color: 'var(--econ-bad)' }}>
              {`基线情景加载失败：${baseline.message ?? '未知错误'}`}
            </p>
          ) : null}
          {!reference ? (
            <p className="page-note">暂无可用对照基准，拖动工位或等待基线回执加载后再看差值。</p>
          ) : (
            <p className="page-note">{`对照基准：${reference.label}`}</p>
          )}

          {/* 移动工位 */}
          <div className="econ-section">
            <div className="econ-section-title">移动工位（{economics.movedRoles.length}）</div>
            {economics.movedRoles.length === 0 ? (
              <p className="page-note">本次改动未移动或旋转任何工位。</p>
            ) : (
              <ul className="econ-list">
                {economics.movedRoles.map((item) => (
                  <li key={item.roleId}>
                    <span className="econ-name">{item.roleName}</span>
                    <span className="econ-muted">{item.directionText}</span>
                    {item.rotationText ? <span className="econ-muted">{item.rotationText}</span> : null}
                    {isEngineering ? <span className="econ-muted mono">{item.roleId}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* 指标差值 */}
          <div className="econ-section">
            <div className="econ-section-title">指标变化</div>
            <div className="econ-metric">
              <span>主力工艺总距</span>
              <span className={deltaClass(economics.tvdDeltaM, true)}>
                {`${signed(economics.tvdDeltaM, 1)} m/日`}
              </span>
              <span className="econ-muted">
                {economics.tvdDeltaPct === null ? '—' : `${signed(economics.tvdDeltaPct, 2)}%`}
              </span>
            </div>
            <div className="econ-metric">
              <span>日总搬运工时</span>
              <span className={deltaClass(economics.hoursDelta.total, true)}>
                {`${signed(economics.hoursDelta.total, 2)} h/日`}
              </span>
              <span className="econ-muted">
                {`叉车 ${signed(economics.hoursDelta.forklift, 2)} · 手推车 ${signed(economics.hoursDelta.manualCart, 2)}`}
              </span>
            </div>
            <div className="econ-metric">
              <span>年化物流成本</span>
              <span className={costClass}>{costText}</span>
              <span className="econ-muted">
                {economics.costIncomplete || economics.annualOpexDeltaPct === null
                  ? '—'
                  : `${signed(economics.annualOpexDeltaPct, 2)}%`}
              </span>
            </div>
            {economics.costIncomplete ? (
              <p className="page-note" style={{ color: 'var(--econ-bad)' }}>
                {economics.costIncompleteReason ?? '存在断路流线，成本口径不完整'}
              </p>
            ) : null}
            <div className="econ-metric">
              <span>硬约束 / 预警 / 断路</span>
              <span
                className={
                  economics.violationsDelta.hardGateViolations > 0 ||
                  economics.violationsDelta.unreachableFlows > 0
                    ? 'econ-bad'
                    : 'econ-muted'
                }
              >
                {`${signed(economics.violationsDelta.hardGateViolations, 0)} / ${signed(economics.violationsDelta.warningViolations, 0)} / ${signed(economics.violationsDelta.unreachableFlows, 0)}`}
              </span>
              <span className="econ-muted">
                {`现 ${economics.violationsCurrent.hardGateViolations}/${economics.violationsCurrent.warningViolations}/${economics.violationsCurrent.unreachableFlows}`}
              </span>
            </div>
          </div>

          {/* Top-5 受影响流线 */}
          <div className="econ-section">
            <button
              type="button"
              className="econ-section-title econ-toggle"
              onClick={() => setFlowsOpen((prev) => !prev)}
            >
              {`受影响流线 Top-5（${economics.affectedFlowTotal} 条）${flowsOpen ? '▾' : '▸'}`}
            </button>
            {flowsOpen ? (
              economics.affectedFlows.length === 0 ? (
                <p className="page-note">没有流线的实际搬运距离或可达性发生变化。</p>
              ) : (
                <ul className="econ-flows">
                  {economics.affectedFlows.map((item) => (
                    <li key={item.flowId}>
                      <button
                        type="button"
                        className="econ-flow-item"
                        onClick={() => {
                          setLayer('flows', true);
                          select({ type: 'flow', id: item.flowId });
                        }}
                      >
                        <span className="econ-name">{item.displayName}</span>
                        <span className={deltaClass(item.deltaDistanceM, true)}>
                          {item.deltaDistanceM === null
                            ? item.currentReachable
                              ? '恢复可达'
                              : '转为断路'
                            : `${signed(item.deltaDistanceM, 2)} m`}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )
            ) : null}
          </div>

          {/* 估算搬迁投资与静态回收期 */}
          <div className="econ-section">
            <div className="econ-section-title">
              估算搬迁投资
              <span className="econ-badge">基于未批准估算</span>
            </div>
            <div className="econ-capex">
              <input
                type="number"
                min={0}
                step={1000}
                className="mono"
                placeholder="输入试算金额（元）"
                value={capexText}
                onChange={(event) => setCapexInput(event.target.value)}
              />
              <span className="econ-muted">元</span>
            </div>
            <div className="econ-metric">
              <span>静态回收期</span>
              <span className={economics.paybackYears === null ? 'econ-muted' : 'econ-good'}>
                {economics.paybackYears === null ? '—' : `${fmt(economics.paybackYears, 2)} 年`}
              </span>
              <span className="econ-muted">{economics.paybackNote}</span>
            </div>
            <p className="page-note">试算金额仅保存在当前界面，不写回任何文件。</p>
          </div>

          <div className="econ-foot">
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => undo()}>
              撤回本步
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={!saveAllowed}
              onClick={() => {
                if (saveAllowed) void save();
              }}
            >
              保存落盘
            </button>
          </div>
        </>
      )}
    </div>
  );
}
