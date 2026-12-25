import { useEffect, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { SolverOptView } from '../api/types';
import { findRole, useWorkbench } from '../store/useWorkbench';
import { capabilityLabel, fmt, objectiveWeightLabel, solverMethodLabel } from '../utils/labels';
import { PageShell } from './PageShell';

/** 当前情景没有求解视图时的回退情景（基准算例中仅该情景带 solver_opt.json） */
const FALLBACK_SCENARIO_ID = 's02_improved';

export function OptimizePage() {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenario = useWorkbench((s) => s.scenario);
  const viewMode = useWorkbench((s) => s.viewMode);

  const [fallbackView, setFallbackView] = useState<SolverOptView | null>(null);
  const [fallbackScenarioId, setFallbackScenarioId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const isEngineering = viewMode === 'engineering';
  const currentView = (scenario?.views?.solver_opt ?? null) as SolverOptView | null;

  useEffect(() => {
    let cancelled = false;
    if (currentView || !caseId) {
      setFallbackView(null);
      setFallbackScenarioId(null);
      setLoadError(null);
      return;
    }
    api
      .getScenario(caseId, FALLBACK_SCENARIO_ID)
      .then((payload) => {
        if (cancelled) return;
        const view = (payload.views?.solver_opt ?? null) as SolverOptView | null;
        setFallbackView(view);
        setFallbackScenarioId(view ? payload.scenarioId : null);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setFallbackView(null);
        setFallbackScenarioId(null);
        setLoadError(error instanceof ApiError ? error.message : '求解视图读取失败');
      });
    return () => {
      cancelled = true;
    };
  }, [caseId, currentView]);

  const view = currentView ?? fallbackView;
  const sourceName = currentView
    ? (scenario?.scenarioMeta.scenarioName ?? '当前情景')
    : (caseDetail?.scenarios.find((item) => item.scenarioId === fallbackScenarioId)?.scenarioName ??
      fallbackScenarioId);

  return (
    <PageShell
      title="自动排布预览"
      lead="只读预览求解视图：可移动工位、候选槽位、允许旋转角、目标权重与求解限时"
    >
      <div className="rule-card warning">
        <div className="rule-card-head">
          <span>阶段 3 接入求解器后启用执行</span>
          <span className="mini-pill pill-warn">当前仅预览</span>
        </div>
        <div className="tri-part">
          <div className="k">说明</div>
          <div className="v">
            本页只读展示情景的求解视图；自动排布执行需在阶段 3 接入显式求解器（QAP / CP-SAT）后开放。
          </div>
        </div>
      </div>

      {loadError ? <p className="page-note">{loadError}</p> : null}

      {!view ? (
        <div className="panel-card">
          <p className="panel-lead">当前案例没有可预览的求解视图。</p>
        </div>
      ) : (
        <>
          <div className="panel-card">
            <h3>求解设置</h3>
            <p className="panel-lead">
              {currentView
                ? `来源：当前情景「${sourceName}」`
                : `当前情景没有求解视图，以下内容取自「${sourceName}」`}
            </p>
            <div className="stat-mini-grid">
              <div className="stat-mini">
                <div className="l">求解方法</div>
                <div className="v" style={{ fontSize: 13 }}>
                  {solverMethodLabel(view.solverMethod)}
                </div>
              </div>
              <div className="stat-mini">
                <div className="l">求解限时</div>
                <div className="v num">{`${fmt(view.timeLimitSec, 0)} 秒`}</div>
              </div>
              <div className="stat-mini">
                <div className="l">输出方案数</div>
                <div className="v num">{`${fmt(view.topN, 0)} 个`}</div>
              </div>
              <div className="stat-mini">
                <div className="l">允许旋转角</div>
                <div className="v num">
                  {view.allowedRotationsDeg.map((deg) => `${deg}°`).join(' / ') || '—'}
                </div>
              </div>
            </div>
            {isEngineering ? (
              <div className="code-block">{`solverMethod: ${view.solverMethod}`}</div>
            ) : null}
          </div>

          <div className="panel-card">
            <h3>可移动工位</h3>
            <table className="data-table">
              <thead>
                <tr>
                  <th>工位</th>
                  <th className="r">搬迁惩罚</th>
                  {isEngineering ? <th>工位编号</th> : null}
                </tr>
              </thead>
              <tbody>
                {view.movableRoles.map((item) => (
                  <tr key={item.targetRef.id}>
                    <td>{findRole(caseDetail, item.targetRef.id)?.displayName ?? item.targetRef.id}</td>
                    <td className="r num">{fmt(item.relocationPenalty, 2)}</td>
                    {isEngineering ? <td className="mono">{item.targetRef.id}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="panel-card">
            <h3>候选槽位</h3>
            <table className="data-table">
              <thead>
                <tr>
                  <th>槽位</th>
                  <th className="r">中心 X m</th>
                  <th className="r">中心 Y m</th>
                  <th className="r">最大宽 m</th>
                  <th className="r">最大长 m</th>
                  <th>允许能力</th>
                </tr>
              </thead>
              <tbody>
                {view.candidateSlots.map((slot, index) => (
                  <tr key={slot.slotId}>
                    <td>
                      {isEngineering ? (
                        <span className="mono">{slot.slotId}</span>
                      ) : (
                        `候选槽位 ${index + 1}`
                      )}
                    </td>
                    <td className="r num">{fmt(slot.x, 2)}</td>
                    <td className="r num">{fmt(slot.y, 2)}</td>
                    <td className="r num">{fmt(slot.maxWidthM, 2)}</td>
                    <td className="r num">{fmt(slot.maxLengthM, 2)}</td>
                    <td>{slot.allowedCapabilities.map(capabilityLabel).join('、') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="panel-card">
            <h3>目标权重</h3>
            <table className="data-table">
              <thead>
                <tr>
                  <th>目标项</th>
                  <th className="r">权重</th>
                  {isEngineering ? <th>权重键名</th> : null}
                </tr>
              </thead>
              <tbody>
                {Object.entries(view.objectiveWeights).map(([key, weight]) => (
                  <tr key={key}>
                    <td>{objectiveWeightLabel(key)}</td>
                    <td className="r num">{fmt(weight, 2)}</td>
                    {isEngineering ? <td className="mono">{key}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </PageShell>
  );
}
