/**
 * 阶段 6A-2 任务二：真实搬运双口径核算面板（#47，纯内存零写盘零入库）。
 *
 * - 参数区：装载率 / 空车回程比例 / 空驶速度倍率 + 快捷预设 + 两个口径开关 + 可折叠「按设备精细覆写」；
 * - 「开始双口径核算」调 #47；切换情景自动清空旧结果并取消过期请求；
 * - 结果区：双口径对比摘要卡（总距与工时拆重车 + 空驶、需求台数跳变高亮、年化成本增量与不可比提示）、
 *   分设备台数与负荷表、流线明细表（原趟次 → 有效重车趟次 → 空车趟次、空车不可达红标）、通道段车次增量表；
 * - 点击流线行 / 通道段行 → 右侧预览聚光灯（flow / edge），不跳离本页；
 * - 严格零前端估算：全部数值取后端回执，前端只做表单校验与展示格式化。
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { api, ApiError, isAbortError } from '../api/client';
import type { RealisticLogisticsPayload } from '../api/types';
import type { Selection } from '../store/useWorkbench';
import { useWorkbench } from '../store/useWorkbench';
import { edgeDisplayName, fmt, fmtSignedPct, gradeTone, modeLabel } from '../utils/labels';
import {
  EMPTY_RETURN_PRESETS,
  HYPOTHETICAL_BADGE_TEXT,
  LOAD_FACTOR_PRESETS,
  REALISTIC_LIMITS,
  annualOpexDeltaText,
  buildRealisticRequest,
  defaultRealisticParams,
  distanceText,
  fleetDeltaText,
  fleetDeltaTone,
  hoursText,
  opexComparableText,
  opexText,
  parseRatioOverrides,
  pctText,
  ratioText,
  stage6aBusinessText,
  tripsText,
  validateRealisticParams,
  type RealisticParams,
  type Stage6aMaskContext,
} from '../utils/stage6a';

interface RealisticLogisticsPanelProps {
  /** 同屏联动：点击行只在右侧预览聚光灯高亮，不跳页 */
  onFocus: (next: Selection) => void;
  isFocused: (type: Selection['type'], id: string) => boolean;
}

/** #47 失败原因的中文说明（业务视角不露英文错误码） */
function realisticErrorText(error: ApiError): string {
  if (error.errorCode === 'INVALID_PARAMETER') {
    return '参数超出允许区间，请核对装载率、空车回程比例与空驶速度倍率后重试。';
  }
  if (error.errorCode === 'CONTRACT_VIOLATION') {
    return '请求字段不符合接口契约，请刷新页面后重试。';
  }
  if (error.status === 404) {
    return '当前案例或情景不存在，请重新选择情景后重试。';
  }
  return error.message || '双口径核算失败';
}

export function RealisticLogisticsPanel({ onFocus, isFocused }: RealisticLogisticsPanelProps) {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);

  const [loadFactorText, setLoadFactorText] = useState(
    String(REALISTIC_LIMITS.loadFactor.default),
  );
  const [emptyRatioText, setEmptyRatioText] = useState(
    String(REALISTIC_LIMITS.emptyReturnRatio.default),
  );
  const [speedText, setSpeedText] = useState(
    String(REALISTIC_LIMITS.emptySpeedMultiplier.default),
  );
  const [ceilTrips, setCeilTrips] = useState(true);
  const [applyLoadFactorToFromTo, setApplyLoadFactorToFromTo] = useState(false);
  const [overrideDraft, setOverrideDraft] = useState<{
    loadFactorByEquipment: Record<string, string>;
    emptyReturnRatioByEquipment: Record<string, string>;
  }>({ loadFactorByEquipment: {}, emptyReturnRatioByEquipment: {} });

  const [result, setResult] = useState<RealisticLogisticsPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const isEngineering = viewMode === 'engineering';

  const equipments = useMemo(
    () =>
      (caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => ({
        id: item.id,
        name: item.displayName || item.id,
        mode: item.transportMode,
      })),
    [caseDetail],
  );

  const equipmentNameById = useMemo(
    () => Object.fromEntries(equipments.map((item) => [item.id, item.name])),
    [equipments],
  );

  /** 业务视角脱敏上下文：工位 / 设备 / 流线中文名 + 通道段走廊名 */
  const maskCtx = useMemo<Stage6aMaskContext>(
    () => ({
      layout,
      roleNameById: Object.fromEntries(
        (caseDetail?.anchors.manufacturingRoles ?? []).map((item) => [item.id, item.displayName]),
      ),
      equipmentNameById,
      flows: (caseDetail?.anchors.materialFlowSpecs ?? []).map((item) => ({
        flowId: item.id,
        displayName: item.displayName,
      })),
    }),
    [layout, caseDetail, equipmentNameById],
  );

  const etaOverride = useMemo(
    () =>
      parseRatioOverrides(
        overrideDraft.loadFactorByEquipment,
        '装载率',
        REALISTIC_LIMITS.loadFactor,
        equipmentNameById,
      ),
    [overrideDraft.loadFactorByEquipment, equipmentNameById],
  );

  const gammaOverride = useMemo(
    () =>
      parseRatioOverrides(
        overrideDraft.emptyReturnRatioByEquipment,
        '空车回程比例',
        REALISTIC_LIMITS.emptyReturnRatio,
        equipmentNameById,
      ),
    [overrideDraft.emptyReturnRatioByEquipment, equipmentNameById],
  );

  const params = useMemo<RealisticParams>(
    () => ({
      ...defaultRealisticParams(),
      loadFactor: Number(loadFactorText),
      emptyReturnRatio: Number(emptyRatioText),
      emptySpeedMultiplier: Number(speedText),
      ceilTrips,
      applyLoadFactorToFromTo,
      loadFactorByEquipment: etaOverride.values,
      emptyReturnRatioByEquipment: gammaOverride.values,
    }),
    [
      loadFactorText,
      emptyRatioText,
      speedText,
      ceilTrips,
      applyLoadFactorToFromTo,
      etaOverride.values,
      gammaOverride.values,
    ],
  );

  const validationError =
    etaOverride.error ??
    gammaOverride.error ??
    validateRealisticParams(params, equipmentNameById);

  // 切换情景：清空旧结果并取消过期请求，避免同名结果串台
  useEffect(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    seqRef.current += 1;
    setResult(null);
    setError(null);
    setBusy(false);
  }, [scenarioId]);

  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    [],
  );

  const run = async () => {
    if (!caseId || !scenarioId) return;
    if (validationError) {
      setError(validationError);
      return;
    }
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = (seqRef.current += 1);
    setBusy(true);
    setError(null);
    try {
      const payload = await api.evaluateRealisticLogistics(
        caseId,
        scenarioId,
        buildRealisticRequest(params),
        controller.signal,
      );
      if (seqRef.current !== seq) return;
      setResult(payload);
    } catch (caught) {
      if (isAbortError(caught) || seqRef.current !== seq) return;
      setError(
        caught instanceof ApiError
          ? realisticErrorText(caught)
          : caught instanceof Error
            ? caught.message
            : '双口径核算失败',
      );
    } finally {
      if (seqRef.current === seq) setBusy(false);
    }
  };

  const setOverride = (
    field: 'loadFactorByEquipment' | 'emptyReturnRatioByEquipment',
    equipmentId: string,
    value: string,
  ) => {
    setOverrideDraft((prev) => ({
      ...prev,
      [field]: { ...prev[field], [equipmentId]: value },
    }));
  };

  const assumptions = result?.assumptions;
  const realistic = result?.realistic;
  const delta = result?.delta;
  const notComparable = opexComparableText(delta);

  return (
    <div className="panel-card">
      <div className="rule-card-head">
        <h3>真实搬运核算</h3>
        <span className="mini-pill pill-warn">{HYPOTHETICAL_BADGE_TEXT}</span>
      </div>
      <p className="panel-lead">
        理论满载口径假设每趟都装满、且不产生空车回程；真实口径按装载率放大趟次，并按空车回程比例计入空驶距离与工时。
        全部数值由后端引擎核算，本页零写盘。
      </p>

      <div className="inline-form">
        <div className="field">
          <label htmlFor="realistic-load-factor">装载率（0%–100%）</label>
          <input
            id="realistic-load-factor"
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={loadFactorText}
            onChange={(event) => setLoadFactorText(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="realistic-empty-ratio">空车回程比例（0%–100%）</label>
          <input
            id="realistic-empty-ratio"
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={emptyRatioText}
            onChange={(event) => setEmptyRatioText(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="realistic-speed">空驶速度倍率（0.5–2.0）</label>
          <input
            id="realistic-speed"
            type="number"
            min={0.5}
            max={2}
            step={0.05}
            value={speedText}
            onChange={(event) => setSpeedText(event.target.value)}
          />
        </div>
      </div>

      <div className="chip-row">
        <span className="page-note" style={{ margin: 0 }}>
          装载率预设
        </span>
        {LOAD_FACTOR_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            className={`chip${Number(loadFactorText) === preset.value ? ' active' : ''}`}
            onClick={() => setLoadFactorText(String(preset.value))}
          >
            {preset.label}
          </button>
        ))}
      </div>

      <div className="chip-row">
        <span className="page-note" style={{ margin: 0 }}>
          空车回程预设
        </span>
        {EMPTY_RETURN_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            className={`chip${Number(emptyRatioText) === preset.value ? ' active' : ''}`}
            onClick={() => setEmptyRatioText(String(preset.value))}
          >
            {preset.label}
          </button>
        ))}
      </div>

      <div className="chip-row">
        <label className="rot-check">
          <input
            type="checkbox"
            checked={ceilTrips}
            onChange={(event) => setCeilTrips(event.target.checked)}
          />
          工艺趟次向上取整
        </label>
        <label className="rot-check">
          <input
            type="checkbox"
            checked={applyLoadFactorToFromTo}
            onChange={(event) => setApplyLoadFactorToFromTo(event.target.checked)}
          />
          起止频次也套用装载率
        </label>
      </div>

      <details className="tech-fold">
        <summary>按设备精细覆写（留空则沿用上面的统一口径）</summary>
        {equipments.length === 0 ? (
          <p className="page-note">当前案例没有登记搬运设备。</p>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>搬运设备</th>
                  <th>方式</th>
                  <th className="r">装载率覆写</th>
                  <th className="r">空车回程比例覆写</th>
                  {isEngineering ? <th>设备编号</th> : null}
                </tr>
              </thead>
              <tbody>
                {equipments.map((item) => (
                  <tr key={item.id}>
                    <td>{item.name}</td>
                    <td>{modeLabel(item.mode)}</td>
                    <td className="r">
                      <input
                        type="text"
                        className="cell-input"
                        inputMode="decimal"
                        placeholder="统一口径"
                        aria-label={`${item.name} 装载率覆写`}
                        value={overrideDraft.loadFactorByEquipment[item.id] ?? ''}
                        onChange={(event) =>
                          setOverride('loadFactorByEquipment', item.id, event.target.value)
                        }
                      />
                    </td>
                    <td className="r">
                      <input
                        type="text"
                        className="cell-input"
                        inputMode="decimal"
                        placeholder="统一口径"
                        aria-label={`${item.name} 空车回程比例覆写`}
                        value={overrideDraft.emptyReturnRatioByEquipment[item.id] ?? ''}
                        onChange={(event) =>
                          setOverride('emptyReturnRatioByEquipment', item.id, event.target.value)
                        }
                      />
                    </td>
                    {isEngineering ? <td className="mono">{item.id}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </details>

      <div className="chip-row" style={{ marginTop: 10 }}>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || !caseId || !scenarioId}
          onClick={() => void run()}
        >
          {busy ? '核算中…' : '开始双口径核算'}
        </button>
        {result ? (
          <button type="button" className="btn btn-ghost" onClick={() => setResult(null)}>
            清空结果
          </button>
        ) : null}
      </div>

      {validationError ? (
        <p className="page-note" style={{ color: 'var(--color-bad)' }}>
          {validationError}
        </p>
      ) : null}
      {error ? (
        <p className="page-note" style={{ color: 'var(--color-bad)' }}>
          {error}
        </p>
      ) : null}

      {!result ? (
        <p className="page-note">尚未核算。设置参数后点「开始双口径核算」。</p>
      ) : (
        <>
          {assumptions ? (
            <p className="page-note">
              {`本次生效口径：装载率 ${ratioText(assumptions.loadFactor)} · 空车回程 ${ratioText(
                assumptions.emptyReturnRatio,
              )} · 空驶速度 ×${fmt(assumptions.emptySpeedMultiplier, 2)} · 工艺趟次向上取整 ${
                assumptions.ceilTrips ? '开' : '关'
              } · 起止频次套用装载率 ${assumptions.applyLoadFactorToFromTo ? '开' : '关'}`}
            </p>
          ) : null}
          {assumptions?.note ? (
            <p className="page-note" style={{ color: 'var(--color-warn-text)' }}>
              {assumptions.note}
            </p>
          ) : null}

          {/* 双口径对比摘要卡 */}
          {realistic && delta ? (
            <div className="stat-mini-grid" style={{ marginTop: 10 }}>
              <div className="stat-mini">
                <div className="l">真实口径总搬运距离</div>
                <div className="v">{distanceText(realistic.tvdTotalM)}</div>
                <div className="l">
                  {`重车 ${distanceText(realistic.tvdLoadedM)} · 空驶 ${distanceText(realistic.tvdEmptyM)}`}
                </div>
                <div className="l">
                  {`较理论满载 ${distanceText(delta.tvdDeltaM)}（${fmtSignedPct(delta.tvdDeltaPct, 2)}）`}
                </div>
              </div>
              <div className="stat-mini">
                <div className="l">真实口径总搬运工时</div>
                <div className="v">{hoursText(realistic.totalHours)}</div>
                <div className="l">
                  {`重车 ${hoursText(realistic.loadedHours)} · 空驶 ${hoursText(realistic.emptyHours)}`}
                </div>
                <div className="l">
                  {`较理论满载 ${hoursText(delta.hoursDelta)}（${fmtSignedPct(delta.hoursDeltaPct, 2)}）`}
                </div>
              </div>
              <div className="stat-mini">
                <div className="l">需求台数跳变</div>
                <div className="v">
                  <span className={`mini-pill pill-${fleetDeltaTone(delta.requiredFleetDeltaTotal)}`}>
                    {fleetDeltaText(delta.requiredFleetDeltaTotal)}
                  </span>
                </div>
                <div className="l">真实口径下需要补充的搬运设备台数</div>
              </div>
              <div className="stat-mini">
                <div className="l">年化成本增量</div>
                <div className="v">{annualOpexDeltaText(delta)}</div>
                <div className="l">
                  {`真实口径年化成本 ${opexText(realistic.annualOpexTotal)} · 理论满载 ${opexText(
                    result.baseline.annualOpex,
                  )}`}
                </div>
              </div>
            </div>
          ) : null}

          {notComparable ? (
            <div className="rule-card warning">
              <div className="rule-card-head">
                <span>{notComparable}</span>
                <span className="mini-pill pill-warn">成本不可比</span>
              </div>
              <p className="page-note" style={{ margin: 0 }}>
                {`存在不可达路线：重车 ${realistic?.unreachableLoadedCount ?? 0} 条 · 空车回程 ${
                  realistic?.unreachableEmptyCount ?? 0
                } 条；相关距离与工时未计入，成本差值仅供量级参考。`}
              </p>
            </div>
          ) : null}

          {/* 分设备台数与负荷表 */}
          <h3>分设备台数与负荷</h3>
          {result.equipmentSummary.length === 0 ? (
            <p className="page-note">当前情景没有搬运设备核算结果。</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>搬运设备</th>
                    <th>方式</th>
                    <th className="r">重车工时</th>
                    <th className="r">空驶工时</th>
                    <th className="r">合计工时</th>
                    <th className="r">理论台数</th>
                    <th className="r">真实台数</th>
                    <th className="r">台数跳变</th>
                    <th className="r">可用台数</th>
                    <th className="r">利用率</th>
                    <th>负荷等级</th>
                    {isEngineering ? <th>设备编号</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {result.equipmentSummary.map((row) => (
                    <tr key={row.equipmentId}>
                      <td>{row.displayName}</td>
                      <td>{modeLabel(row.transportMode)}</td>
                      <td className="r num">{fmt(row.loadedHours, 2)}</td>
                      <td className="r num">{fmt(row.emptyHours, 2)}</td>
                      <td className="r num">{fmt(row.totalHours, 2)}</td>
                      <td className="r num">{fmt(row.baseRequiredFleet, 2)}</td>
                      <td className="r num">{fmt(row.realisticRequiredFleet, 2)}</td>
                      <td className="r num">
                        <span className={`mini-pill pill-${fleetDeltaTone(row.requiredFleetDelta)}`}>
                          {fleetDeltaText(row.requiredFleetDelta)}
                        </span>
                      </td>
                      <td className="r num">{fmt(row.fleetAvailableQty, 0)}</td>
                      <td className="r num">{pctText(row.utilizationPct, 2)}</td>
                      <td>
                        <span className={`mini-pill pill-${gradeTone(row.grade)}`}>
                          {row.gradeLabel}
                        </span>
                      </td>
                      {isEngineering ? <td className="mono">{row.equipmentId}</td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 流线明细表 */}
          <h3>流线明细（理论趟次 → 真实趟次）</h3>
          <p className="page-note">
            「重车总距 m」「空驶总距 m」均为<strong>周期累计口径</strong>（有效重车趟次 × 单趟重车距离、空车趟次 ×
            单趟回程距离），与顶部汇总卡的「重车 / 空驶」总额同口径，可直接相加核对。
          </p>
          {result.flows.length === 0 ? (
            <p className="page-note">当前情景没有流线核算结果。</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>流线</th>
                    <th>起点 → 终点</th>
                    <th className="r">原趟次</th>
                    <th className="r">有效重车趟次</th>
                    <th className="r">空车趟次</th>
                    <th className="r">重车总距 m</th>
                    <th className="r">空驶总距 m</th>
                    <th className="r">重车工时</th>
                    <th className="r">空驶工时</th>
                    <th>空车回程</th>
                    {isEngineering ? <th className="r">单趟重车距离 m</th> : null}
                    {isEngineering ? <th className="r">单趟回程距离 m</th> : null}
                    {isEngineering ? <th>流线编号</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {result.flows.map((row) => (
                    <tr
                      key={row.flowId}
                      className={`clickable-row${isFocused('flow', row.flowId) ? ' row-focus' : ''}`}
                      onClick={() => onFocus({ type: 'flow', id: row.flowId })}
                    >
                      <td>{row.displayName}</td>
                      <td>{`${row.fromRoleName} → ${row.toRoleName}`}</td>
                      <td className="r num">{tripsText(row.baseTrips, 1)}</td>
                      <td className="r num">{tripsText(row.effectiveTrips, 1)}</td>
                      <td className="r num">{tripsText(row.emptyTrips, 1)}</td>
                      <td className="r num">{fmt(row.loadedDistanceM, 1)}</td>
                      <td className="r num">{fmt(row.emptyDistanceM, 1)}</td>
                      <td className="r num">{fmt(row.loadedHours, 2)}</td>
                      <td className="r num">{fmt(row.emptyHours, 2)}</td>
                      <td>
                        {row.emptyReturnUnreachable ? (
                          <span
                            className="mini-pill pill-bad"
                            title={stage6aBusinessText(row.emptyReturnDetail, maskCtx)}
                          >
                            空车回程不可达
                          </span>
                        ) : (
                          <span className="mini-pill pill-ok">可回程</span>
                        )}
                      </td>
                      {isEngineering ? (
                        <td className="r num">{fmt(row.loadedLegDistanceM, 1)}</td>
                      ) : null}
                      {isEngineering ? (
                        <td className="r num">{fmt(row.emptyLegDistanceM, 1)}</td>
                      ) : null}
                      {isEngineering ? <td className="mono">{row.flowId}</td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 通道段车次增量表 */}
          <h3>通道段车次增量</h3>
          {result.edgeLoads.length === 0 ? (
            <p className="page-note">当前情景没有通道段车次数据。</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>通道段</th>
                    <th className="r">理论车次</th>
                    <th className="r">重车车次</th>
                    <th className="r">空车车次</th>
                    <th className="r">合计车次</th>
                    <th className="r">增量</th>
                    <th className="r">增幅</th>
                    {isEngineering ? <th>通道段编号</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {result.edgeLoads.map((row) => (
                    <tr
                      key={row.edgeId}
                      className={`clickable-row${isFocused('edge', row.edgeId) ? ' row-focus' : ''}`}
                      onClick={() => onFocus({ type: 'edge', id: row.edgeId })}
                    >
                      <td>{edgeDisplayName(layout, row.edgeId)}</td>
                      <td className="r num">{fmt(row.baseTrips, 1)}</td>
                      <td className="r num">{fmt(row.loadedTrips, 1)}</td>
                      <td className="r num">{fmt(row.emptyTrips, 1)}</td>
                      <td className="r num">{fmt(row.totalTrips, 1)}</td>
                      <td className="r num">{fmt(row.deltaTrips, 1)}</td>
                      <td className="r num">{fmtSignedPct(row.deltaPct, 2)}</td>
                      {isEngineering ? <td className="mono">{row.edgeId}</td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {result.warnings.length > 0 ? (
            <div className="rule-card warning" style={{ marginTop: 10 }}>
              <div className="rule-card-head">
                <span>{`核算提示（${result.warnings.length}）`}</span>
              </div>
              <ul className="matrix-issues">
                {result.warnings.map((warning, index) => (
                  <li key={`${index}-${warning}`}>
                    <span className="matrix-issue-text">
                      {isEngineering ? warning : stage6aBusinessText(warning, maskCtx)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
