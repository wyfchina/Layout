/**
 * 阶段 6A-2 任务三：计划实际对账诊断面板（#48 上传诊断 / #49 模板下载，均零写盘）。
 *
 * - 模板下载：「下载中文台账模板（含示例）」与「下载空白模板」；
 * - 上传诊断：文件选择（.xlsx / .csv / .json）+ 偏差阈值（默认 25%，1%–200%）+「开始对账诊断」；
 * - 失败承接：413 / 400 / 422 全部转中文说明（业务视角脱敏）；
 * - 结果区：汇总指标卡、5 级可信度分布条、有向路线偏差表（仅看异常 / 疑似返工筛选）、
 *   高偏差通道排行表、未命中行与不可达工位对折叠提示区；
 * - 点击偏差行 → 右侧预览 pair 聚光灯；点击通道段行 → edge 聚光灯；均不跳页；
 * - 严格零前端估算：偏差分类、可信度占比、距离与车次全部取后端回执。
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type { ActualComparePayload } from '../api/types';
import type { Selection } from '../store/useWorkbench';
import { useWorkbench } from '../store/useWorkbench';
import { edgeDisplayName, fmt, fmtSignedPct, reasonLabel } from '../utils/labels';
import {
  ACTUAL_FILE_LIMITS,
  COVERED_DISTANCE_LABEL,
  DEVIATION_THRESHOLD_LIMITS,
  FULL_PLAN_DISTANCE_LABEL,
  PARTIAL_SAMPLE_BADGE_TEXT,
  coveredCompareText,
  deviationCategoryLabel,
  deviationTone,
  distanceDualView,
  filterDeviations,
  fullPlanDistanceText,
  parseDeviationThreshold,
  stage6aBusinessText,
  tripsText,
  trustLevelLabel,
  trustShareText,
  trustTone,
  trustTripsText,
  validateActualFile,
  type DeviationFilter,
  type Stage6aMaskContext,
} from '../utils/stage6a';

interface ActualComparePanelProps {
  /** 同屏联动：点击行只在右侧预览聚光灯高亮，不跳页 */
  onFocus: (next: Selection) => void;
  isFocused: (type: Selection['type'], id: string) => boolean;
}

const FILTER_OPTIONS: ReadonlyArray<{ key: DeviationFilter; label: string }> = [
  { key: 'all', label: '全部路线' },
  { key: 'abnormal', label: '仅看异常' },
  { key: 'rework', label: '疑似返工' },
];

/** 起止工位对在选中态里的稳定标识（与 From-To 矩阵保持同一口径） */
function pairId(fromRoleId: string, toRoleId: string): string {
  return `${fromRoleId}->${toRoleId}`;
}

function rawText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  return typeof value === 'number' ? fmt(value, 1) : String(value);
}

export function ActualComparePanel({ onFocus, isFocused }: ActualComparePanelProps) {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const pushToast = useWorkbench((s) => s.pushToast);

  const [file, setFile] = useState<File | null>(null);
  const [thresholdText, setThresholdText] = useState(String(DEVIATION_THRESHOLD_LIMITS.default));
  const [filter, setFilter] = useState<DeviationFilter>('all');
  const [result, setResult] = useState<ActualComparePayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const isEngineering = viewMode === 'engineering';

  const equipmentNameById = useMemo(
    () =>
      Object.fromEntries(
        (caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => [
          item.id,
          item.displayName || item.id,
        ]),
      ),
    [caseDetail],
  );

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

  // 切换情景：清空旧诊断结果，避免不同情景的结果串台
  useEffect(() => {
    setResult(null);
    setError(null);
    setFilter('all');
  }, [scenarioId]);

  const errorText = (caught: ApiError): string => {
    switch (caught.errorCode) {
      case 'FILE_TOO_LARGE':
        return '台账文件超过 5 MB 上限，请精简后重试。';
      case 'UNSUPPORTED_EXTENSION':
        return `仅支持 ${ACTUAL_FILE_LIMITS.extensions.join(' / ')} 格式的台账文件。`;
      case 'INVALID_ACTUAL_FILE':
        return `台账文件无法解析：${
          isEngineering ? caught.message : stage6aBusinessText(caught.message, maskCtx)
        }`;
      case 'INVALID_PARAMETER':
        return `偏差阈值须在 ${DEVIATION_THRESHOLD_LIMITS.min}%–${DEVIATION_THRESHOLD_LIMITS.max}% 之间，请调整后重试。`;
      case 'CONTRACT_VIOLATION':
        return '请求字段不符合接口契约，请刷新页面后重试。';
      default:
        if (caught.status === 404) return '当前案例或情景不存在，请重新选择情景后重试。';
        return caught.message || '对账诊断失败';
    }
  };

  const downloadTemplate = async (withSamples: boolean) => {
    if (!caseId) return;
    setError(null);
    try {
      const { filename } = await api.downloadActualLogisticsTemplate(caseId, withSamples);
      pushToast(`模板已开始下载：${filename}`, 'ok');
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? errorText(caught)
          : caught instanceof Error
            ? caught.message
            : '模板下载失败',
      );
    }
  };

  const runCompare = async () => {
    if (!caseId || !scenarioId) return;
    const fileError = validateActualFile(file);
    if (fileError || !file) {
      setError(fileError ?? '请先选择实际搬运台账文件');
      return;
    }
    const threshold = parseDeviationThreshold(thresholdText);
    if (threshold.error || threshold.value === null) {
      setError(threshold.error ?? '偏差阈值不合法');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const payload = await api.compareActualLogistics(caseId, scenarioId, file, {
        deviationThresholdPct: threshold.value,
      });
      setResult(payload);
      setFilter('all');
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? errorText(caught)
          : caught instanceof Error
            ? caught.message
            : '对账诊断失败',
      );
    } finally {
      setBusy(false);
    }
  };

  const deviations = useMemo(
    () => filterDeviations(result?.deviations, filter),
    [result?.deviations, filter],
  );

  const summary = result?.summary;
  const distance = result?.distance;
  const distanceView = useMemo(() => distanceDualView(distance), [distance]);
  const coveredText = distanceView ? coveredCompareText(distanceView) : null;

  return (
    <div className="panel-card">
      <div className="rule-card-head">
        <h3>计划实际对账</h3>
        <span className="mini-pill pill-muted">零写盘</span>
      </div>
      <p className="panel-lead">
        上传现场实际搬运台账（起点工位、终点工位、实际周期车次，可选搬运方式与数据来源），系统按当前情景的计划车次逐条对账，
        给出偏差分类、数据可信度与高偏差通道段。台账只在内存中解析，不写盘。
      </p>

      <div className="chip-row">
        <button
          type="button"
          className="btn btn-sm"
          disabled={!caseId}
          onClick={() => void downloadTemplate(true)}
        >
          下载中文台账模板（含示例）
        </button>
        <button
          type="button"
          className="btn btn-sm"
          disabled={!caseId}
          onClick={() => void downloadTemplate(false)}
        >
          下载空白模板
        </button>
      </div>

      <div className="inline-form">
        <div className="field">
          <FilePickerField
            label="实际搬运台账文件"
            id="actual-file"
            inputRef={fileInputRef}
            accept=".xlsx,.csv,.json"
            fileName={file?.name ?? null}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setError(null);
            }}
          />
        </div>
        <div className="field">
          <label htmlFor="actual-threshold">偏差阈值（1%–200%）</label>
          <input
            id="actual-threshold"
            type="number"
            min={DEVIATION_THRESHOLD_LIMITS.min}
            max={DEVIATION_THRESHOLD_LIMITS.max}
            step={1}
            value={thresholdText}
            onChange={(event) => setThresholdText(event.target.value)}
          />
        </div>
      </div>

      <div className="chip-row">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || !caseId || !scenarioId}
          onClick={() => void runCompare()}
        >
          {busy ? '诊断中…' : '开始对账诊断'}
        </button>
        {file ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => {
              setFile(null);
              if (fileInputRef.current) fileInputRef.current.value = '';
            }}
          >
            清除文件
          </button>
        ) : null}
        {result ? (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setResult(null)}>
            清空结果
          </button>
        ) : null}
      </div>

      {error ? (
        <p className="page-note" style={{ color: 'var(--color-bad)' }}>
          {error}
        </p>
      ) : null}

      {!result ? (
        <p className="page-note">尚未诊断。下载模板填写后上传，再点「开始对账诊断」。</p>
      ) : (
        <>
          <p className="page-note">
            {`台账「${result.fileName}」共 ${result.rowCount} 行，已匹配 ${result.matchedRowCount} 行 · 偏差阈值 ${fmt(
              result.deviationThresholdPct,
              0,
            )}%`}
          </p>

          {/* 汇总指标卡 */}
          {summary && distance ? (
            <div className="stat-mini-grid" style={{ marginTop: 10 }}>
              <div className="stat-mini">
                <div className="l">计划 / 实际周期车次</div>
                <div className="v">
                  {`${tripsText(summary.plannedTripsTotal, 1)} / ${tripsText(summary.actualTripsTotal, 1)}`}
                </div>
                <div className="l">
                  {`偏差 ${tripsText(summary.deltaTrips, 1)}（${fmtSignedPct(summary.deltaPct, 2)}）`}
                </div>
              </div>
              <div className="stat-mini">
                <div className="l">偏差分类计数</div>
                <div className="v">
                  {`${summary.unplannedRouteCount} / ${summary.surgeOverPlanCount} / ${summary.underPlanCount} / ${summary.matchedCount}`}
                </div>
                <div className="l">计划外 / 超计划 / 低于计划 / 基本一致</div>
              </div>
              <div className="stat-mini">
                <div className="l">
                  {FULL_PLAN_DISTANCE_LABEL}
                  {distanceView?.isPartialSample ? (
                    <span className="mini-pill pill-warn" style={{ marginLeft: 6 }}>
                      {PARTIAL_SAMPLE_BADGE_TEXT}
                    </span>
                  ) : null}
                </div>
                <div className="v">
                  {distanceView
                    ? fullPlanDistanceText(distanceView)
                    : `${fmt(distance.plannedTotalDistanceM, 1)} / ${fmt(distance.actualTotalDistanceM, 1)} m`}
                </div>
                <div className="l">
                  {`全量距离偏差 ${fmtSignedPct(distanceView?.fullDeltaPct ?? distance.distanceDeltaPct, 2)}`}
                </div>
              </div>
              {coveredText && distanceView ? (
                <div className="stat-mini">
                  <div className="l">
                    {COVERED_DISTANCE_LABEL}
                    <span className="mini-pill pill-warn" style={{ marginLeft: 6 }}>
                      {PARTIAL_SAMPLE_BADGE_TEXT}
                    </span>
                  </div>
                  <div className="v">{coveredText}</div>
                  <div className="l">
                    {`同范围距离偏差 ${fmtSignedPct(distanceView.coveredDeltaPct ?? 0, 2)} · 车次覆盖率 ${fmt(
                      distanceView.tripsCoveragePct ?? 0,
                      2,
                    )}%`}
                  </div>
                </div>
              ) : null}
              <div className="stat-mini">
                <div className="l">未命中行 / 不可达工位对</div>
                <div className="v">
                  {`${result.unmatchedRows.length} / ${result.unreachableActualPairs.length}`}
                </div>
                <div className="l">详见下方折叠区</div>
              </div>
            </div>
          ) : null}

          {/* 5 级可信度分布条 */}
          <h3>数据可信度分布</h3>
          {result.trustSummary.length === 0 ? (
            <p className="page-note">台账没有可用的数据来源标注。</p>
          ) : (
            <>
              <div style={{ display: 'flex', gap: 0, height: 10, marginBottom: 8 }}>
                {result.trustSummary.map((row) =>
                  row.tripSharePct > 0 ? (
                    <div
                      key={row.level}
                      className={`bar-fill ${trustTone(row.level)}`}
                      style={{ width: `${row.tripSharePct}%` }}
                      title={`${trustLevelLabel(row)} ${trustShareText(row)}`}
                    />
                  ) : null,
                )}
              </div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>数据来源</th>
                      <th className="r">行数</th>
                      <th className="r">车次</th>
                      <th className="r">车次占比</th>
                      <th>占比</th>
                      {isEngineering ? <th>来源代码</th> : null}
                    </tr>
                  </thead>
                  <tbody>
                    {result.trustSummary.map((row) => (
                      <tr key={row.level}>
                        <td>{trustLevelLabel(row)}</td>
                        <td className="r num">{fmt(row.rowCount, 0)}</td>
                        <td className="r num">{trustTripsText(row)}</td>
                        <td className="r num">{trustShareText(row)}</td>
                        <td className="bar-cell">
                          <div className="bar-track">
                            <div
                              className={`bar-fill ${trustTone(row.level)}`}
                              style={{ width: `${Math.min(100, Math.max(0, row.tripSharePct))}%` }}
                            />
                          </div>
                        </td>
                        {isEngineering ? <td className="mono">{row.level}</td> : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {/* 有向路线偏差表 */}
          <h3>有向路线偏差</h3>
          <div className="chip-row">
            {FILTER_OPTIONS.map((option) => (
              <button
                key={option.key}
                type="button"
                className={`chip${filter === option.key ? ' active' : ''}`}
                onClick={() => setFilter(option.key)}
              >
                {option.label}
              </button>
            ))}
            <span className="page-note" style={{ margin: 0 }}>
              {`共 ${deviations.length} / ${result.deviations.length} 条`}
            </span>
          </div>
          {deviations.length === 0 ? (
            <p className="page-note">当前筛选条件下没有偏差记录。</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>起点 → 终点</th>
                    <th className="r">计划车次</th>
                    <th className="r">实际车次</th>
                    <th className="r">偏差</th>
                    <th className="r">幅度</th>
                    <th>偏差分类</th>
                    <th>搬运设备</th>
                    <th>核查提示</th>
                    {isEngineering ? <th>起止编号</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {deviations.map((row) => {
                    const id = pairId(row.fromRoleId, row.toRoleId);
                    return (
                      <tr
                        key={id}
                        className={`clickable-row${isFocused('pair', id) ? ' row-focus' : ''}`}
                        onClick={() =>
                          onFocus({
                            type: 'pair',
                            id,
                            fromRoleId: row.fromRoleId,
                            toRoleId: row.toRoleId,
                          })
                        }
                      >
                        <td>{`${row.fromRoleName} → ${row.toRoleName}`}</td>
                        <td className="r num">{tripsText(row.plannedTrips, 1)}</td>
                        <td className="r num">{tripsText(row.actualTrips, 1)}</td>
                        <td className="r num">{fmt(row.deltaTrips, 1)}</td>
                        <td className="r num">{fmtSignedPct(row.deltaPct, 2)}</td>
                        <td>
                          <span className={`mini-pill pill-${deviationTone(row)}`}>
                            {deviationCategoryLabel(row)}
                          </span>
                        </td>
                        <td>
                          {row.equipmentId
                            ? isEngineering
                              ? row.equipmentId
                              : equipmentNameById[row.equipmentId] || '某设备'
                            : '—'}
                        </td>
                        <td>{row.checkHint || '—'}</td>
                        {isEngineering ? (
                          <td className="mono">{`${row.fromRoleId} → ${row.toRoleId}`}</td>
                        ) : null}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {/* 高偏差通道排行表 */}
          <h3>高偏差通道段</h3>
          {result.edgeDeviations.length === 0 ? (
            <p className="page-note">没有可归因到通道段的偏差。</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>通道段</th>
                    <th className="r">计划车次</th>
                    <th className="r">实际车次</th>
                    <th className="r">偏差</th>
                    <th className="r">幅度</th>
                    {isEngineering ? <th>通道段编号</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {result.edgeDeviations.map((row) => (
                    <tr
                      key={row.edgeId}
                      className={`clickable-row${isFocused('edge', row.edgeId) ? ' row-focus' : ''}`}
                      onClick={() => onFocus({ type: 'edge', id: row.edgeId })}
                    >
                      <td>{edgeDisplayName(layout, row.edgeId)}</td>
                      <td className="r num">{fmt(row.plannedTrips, 1)}</td>
                      <td className="r num">{fmt(row.actualTrips, 1)}</td>
                      <td className="r num">{fmt(row.deltaTrips, 1)}</td>
                      <td className="r num">{fmtSignedPct(row.deltaPct, 2)}</td>
                      {isEngineering ? <td className="mono">{row.edgeId}</td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 未命中行与不可达工位对折叠提示区 */}
          {result.unmatchedRows.length > 0 ? (
            <details className="tech-fold">
              <summary>{`未命中行（${result.unmatchedRows.length}）`}</summary>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th className="r">行号</th>
                      <th>起点原文</th>
                      <th>终点原文</th>
                      <th className="r">车次原文</th>
                      <th>未命中原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.unmatchedRows.map((row) => (
                      <tr key={`${row.rowNo}-${row.rawFrom}-${row.rawTo}`}>
                        <td className="r num">{fmt(row.rowNo, 0)}</td>
                        <td>{row.rawFrom || '—'}</td>
                        <td>{row.rawTo || '—'}</td>
                        <td className="r num">{rawText(row.rawTrips)}</td>
                        <td>{row.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}

          {result.unreachableActualPairs.length > 0 ? (
            <details className="tech-fold">
              <summary>{`不可达工位对（${result.unreachableActualPairs.length}）`}</summary>
              <ul className="matrix-issues">
                {result.unreachableActualPairs.map((pair) => (
                  <li key={`${pair.fromRoleId}-${pair.toRoleId}`}>
                    <span className="mini-pill pill-bad">{reasonLabel(pair.reasonCode)}</span>
                    <span className="matrix-issue-text">
                      {isEngineering ? pair.detail : stage6aBusinessText(pair.detail, maskCtx)}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}

          {result.warnings.length > 0 ? (
            <div className="rule-card warning" style={{ marginTop: 10 }}>
              <div className="rule-card-head">
                <span>{`诊断提示（${result.warnings.length}）`}</span>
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
