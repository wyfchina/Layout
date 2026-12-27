/**
 * 阶段 6A-2 任务四：Simio 双向桥弹窗（#50 导出 / #51 回传，Radix Dialog，零原生弹窗）。
 *
 * 导出模式：选格式（6 页签中文 Excel 工作簿（推荐）/ 标准 JSON 数据包）+ 可选「附带真实搬运需求
 * （装载率与空驶）」→ 立即下载 + Toast。
 *
 * 导入模式（两阶段）：
 * 1. 「预检并预览拥堵变化」dryRun=true（零写盘零入库）：展示校验状态、拥堵校准前后对比卡、
 *    动态仿真绩效预览（日吞吐量 / 平均在制品 / 平均交付周期 / 设备等待占比 / 通道排队长度）；
 * 2. 「确认写回草稿」dryRun=false：仅在校验通过且当前情景可写草稿时启用；只读基准禁用并提示
 *    「只读基准禁止写入仿真校准，请先克隆为草稿」+ 一键克隆；落盘后 Toast 并回调父组件刷新
 *    #23 拥堵、情景视图与 #10 对比。
 *
 * 严格零前端估算：校验状态、拥堵预览与动态绩效全部取后端回执，前端只做展示与门禁。
 */

import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useRef, useState } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type { SimioExportFormat, SimioImportResponse } from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import {
  READONLY_COMMIT_HINT,
  canCommitSimio,
  congestionCompareRows,
  leadTimeText,
  maxQueueLength,
  maxVehicleWaitPct,
  pctText,
  simioIssueBusinessText,
  simioIssueTechText,
  simioValidationState,
  stage6aBusinessText,
  throughputText,
  validateSimioFile,
  wipText,
  type Stage6aMaskContext,
} from '../utils/stage6a';

export interface SimioBridgeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: 'export' | 'import';
  /** 导入写回成功后的回调：由页面统一刷新 #23 拥堵、情景视图与 #10 对比 */
  onCommitted?: () => void | Promise<void>;
}

const EXPORT_FORMATS: ReadonlyArray<{ key: SimioExportFormat; label: string; hint: string }> = [
  {
    key: 'xlsx',
    label: '6 页签中文 Excel 工作簿（推荐）',
    hint:
      '6 页签中文 Excel 工作簿包含工位清单、真实避障站间距离矩阵、搬运需求与设备参数，适合快速建模与人工复核；' +
      '如需完整通道节点/边拓扑与通道编号（用于精细重建路网及结果回传），请配套导出标准 JSON 数据包。',
  },
  {
    key: 'json',
    label: '标准 JSON 数据包',
    hint: '结构化数据包，含完整通道节点/边拓扑与通道编号，适合脚本化导入仿真工具与结果回传。',
  },
];

/** #50 / #51 失败原因的中文说明（业务视角不露英文错误码） */
function simioErrorText(error: ApiError, isEngineering: boolean): string {
  switch (error.errorCode) {
    case 'FILE_TOO_LARGE':
      return '回传文件超过 5 MB 上限，请精简后重试。';
    case 'INVALID_SIMIO_PAYLOAD':
      return '回传文件不是合法的 Simio 数据包，请确认导出的是标准 JSON 数据包。';
    case 'FORBIDDEN_READONLY_BENCHMARK':
      return READONLY_COMMIT_HINT;
    case 'SIMIO_VALIDATION_FAILED':
      return '回传内容未通过校验，已阻断写回；当前情景与仿真台账均未改动。';
    case 'INVALID_PARAMETER':
      return '装载率或空车回程比例超出允许区间，请调整后重试。';
    case 'CONTRACT_VIOLATION':
      return '请求字段不符合接口契约，请刷新页面后重试。';
    default:
      if (error.status === 404) return '当前案例或情景不存在，请重新选择情景后重试。';
      return isEngineering ? `${error.errorCode} · ${error.message}` : error.message || '操作失败';
  }
}

export function SimioBridgeDialog({ open, onOpenChange, mode, onCommitted }: SimioBridgeDialogProps) {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const scenario = useWorkbench((s) => s.scenario);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const pushToast = useWorkbench((s) => s.pushToast);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);

  const isEngineering = viewMode === 'engineering';
  const isReadOnly = scenario?.isReadOnly ?? true;

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<SimioImportResponse | null>(null);

  // ---- 导出参数 ----
  const [format, setFormat] = useState<SimioExportFormat>('xlsx');
  const [includeRealistic, setIncludeRealistic] = useState(false);
  const [loadFactorText, setLoadFactorText] = useState('0.75');
  const [emptyRatioText, setEmptyRatioText] = useState('0.5');

  const maskCtx = useMemo<Stage6aMaskContext>(
    () => ({
      layout,
      roleNameById: Object.fromEntries(
        (caseDetail?.anchors.manufacturingRoles ?? []).map((item) => [item.id, item.displayName]),
      ),
      equipmentNameById: Object.fromEntries(
        (caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => [
          item.id,
          item.displayName || item.id,
        ]),
      ),
      flows: (caseDetail?.anchors.materialFlowSpecs ?? []).map((item) => ({
        flowId: item.id,
        displayName: item.displayName,
      })),
    }),
    [layout, caseDetail],
  );

  // 打开时重置为第一步（清空文件、预检回执与错误）
  useEffect(() => {
    if (!open) return;
    setFile(null);
    setError(null);
    setPreview(null);
    setBusy(false);
    if (fileInputRef.current) fileInputRef.current.value = '';
  }, [open, mode]);

  const handleExport = async () => {
    if (!caseId || !scenarioId) return;
    const body: { format: SimioExportFormat; includeRealistic: boolean; loadFactor?: number; emptyReturnRatio?: number } = {
      format,
      includeRealistic,
    };
    if (includeRealistic) {
      const loadFactor = Number(loadFactorText);
      const emptyReturnRatio = Number(emptyRatioText);
      if (!Number.isFinite(loadFactor) || loadFactor <= 0 || loadFactor > 1) {
        setError('装载率须大于 0 且不超过 1（100% 为满载基准）。');
        return;
      }
      if (!Number.isFinite(emptyReturnRatio) || emptyReturnRatio < 0 || emptyReturnRatio > 1) {
        setError('空车回程比例须在 0%–100% 之间。');
        return;
      }
      body.loadFactor = loadFactor;
      body.emptyReturnRatio = emptyReturnRatio;
    }
    setBusy(true);
    setError(null);
    try {
      const { filename } = await api.exportSimioPackage(caseId, scenarioId, body);
      // 阶段 5A–6A 审计 P2-04：业务视角不直出英文技术文件名
      pushToast(
        isEngineering ? `已开始下载 Simio 仿真数据包：${filename}` : '已开始下载 Simio 仿真数据包',
        'ok',
      );
      onOpenChange(false);
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? simioErrorText(caught, isEngineering)
          : caught instanceof Error
            ? caught.message
            : 'Simio 导出失败',
      );
    } finally {
      setBusy(false);
    }
  };

  const runImport = async (dryRun: boolean) => {
    if (!caseId || !scenarioId) return;
    const invalid = validateSimioFile(file);
    if (invalid || !file) {
      setError(invalid ?? '请先选择 Simio 回传结果文件');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = await api.importSimioResults(caseId, scenarioId, file, dryRun);
      if (dryRun) {
        setPreview(response);
        return;
      }
      if (response.hasSourceHashMismatch) {
        pushToast('仿真校准已写回草稿；来源指纹与当前布局不一致，已标记为待重跑仿真', 'warn');
      } else {
        pushToast('仿真校准已写回草稿，拥堵口径与对比表已刷新', 'ok');
      }
      await onCommitted?.();
      onOpenChange(false);
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? simioErrorText(caught, isEngineering)
          : caught instanceof Error
            ? caught.message
            : 'Simio 回传失败',
      );
    } finally {
      setBusy(false);
    }
  };

  const validation = preview ? simioValidationState(preview.valid, preview.issues.length) : null;
  const compareRows = preview
    ? congestionCompareRows(preview.congestionPreview.before, preview.congestionPreview.after)
    : [];
  const metrics = preview?.dynamicMetrics ?? null;
  const queueMax = metrics ? maxQueueLength(metrics) : null;

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card wide" aria-describedby={undefined}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>{mode === 'export' ? '导出 Simio 仿真包' : '导入 Simio 校准结果'}</h3>
            </Dialog.Title>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              disabled={busy}
              onClick={() => onOpenChange(false)}
            >
              关闭
            </button>
          </div>

          <div className="modal-body">
            {mode === 'export' ? (
              <>
                <p className="panel-lead">
                  导出当前情景的工位清单、真实避障站间距离矩阵、搬运需求与设备参数，供 Simio 建模；导出零写盘。
                </p>

                <div className="field" style={{ marginBottom: 10 }}>
                  <label>导出格式</label>
                  <div className="chip-row" style={{ marginBottom: 4 }}>
                    {EXPORT_FORMATS.map((item) => (
                      <button
                        key={item.key}
                        type="button"
                        className={`chip${format === item.key ? ' active' : ''}`}
                        onClick={() => setFormat(item.key)}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                  <p className="page-note">
                    {EXPORT_FORMATS.find((item) => item.key === format)?.hint}
                  </p>
                </div>

                <div className="chip-row">
                  <label className="rot-check">
                    <input
                      type="checkbox"
                      checked={includeRealistic}
                      onChange={(event) => setIncludeRealistic(event.target.checked)}
                    />
                    附带真实搬运需求（装载率与空驶）
                  </label>
                </div>

                {includeRealistic ? (
                  <div className="inline-form">
                    <div className="field">
                      <label htmlFor="simio-export-load">装载率（0%–100%）</label>
                      <input
                        id="simio-export-load"
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={loadFactorText}
                        onChange={(event) => setLoadFactorText(event.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="simio-export-empty">空车回程比例（0%–100%）</label>
                      <input
                        id="simio-export-empty"
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={emptyRatioText}
                        onChange={(event) => setEmptyRatioText(event.target.value)}
                      />
                    </div>
                  </div>
                ) : null}

                <p className="page-note">
                  附带真实搬运需求时，导出包中的每条需求会附带按装载率放大后的有效趟次与空驶距离，供仿真侧直接建模。
                </p>
                <p className="page-note">
                  交付边界：Excel 工作簿不含完整通道节点/边拓扑与通道编号；需要精细重建路网或回传结果时，
                  请配套导出标准 JSON 数据包（两份可同时下载）。
                </p>
              </>
            ) : (
              <>
                <p className="panel-lead">
                  回传 Simio 仿真结果（标准 JSON 数据包）。第一步预检零写盘零入库，通过后再确认写回当前草稿情景；
                  写回会更新高峰仿真参数与仿真台账，用于校准拥堵推演与方案对比。
                </p>

                <div className="field" style={{ marginBottom: 10 }}>
                  <FilePickerField
                    label="第一步：选择回传数据包并预检（不落盘）"
                    id="simio-import-file"
                    inputRef={fileInputRef}
                    accept=".json"
                    fileName={file?.name ?? null}
                    onChange={(event) => {
                      setFile(event.target.files?.[0] ?? null);
                      setPreview(null);
                      setError(null);
                    }}
                  />
                  <p className="page-note">仅支持 .json，且不超过 5 MB。</p>
                </div>

                <div className="chip-row">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy || !caseId || !scenarioId}
                    onClick={() => void runImport(true)}
                  >
                    {busy ? '处理中…' : '预检并预览拥堵变化'}
                  </button>
                  {validation ? (
                    <span className={`mini-pill pill-${validation.tone}`}>{validation.title}</span>
                  ) : null}
                </div>

                {preview && validation ? (
                  <>
                    <div className={`rule-card${validation.tone === 'ok' ? ' ok' : ' warning'}`}>
                      <div className="rule-card-head">
                        <span>{validation.title}</span>
                        <span className={`mini-pill pill-${validation.tone}`}>
                          {preview.dryRun ? '预检（零写盘）' : '已写回'}
                        </span>
                      </div>
                      <p className="page-note" style={{ margin: 0 }}>
                        {validation.detail}
                      </p>
                    </div>

                    {/* 阶段 5A–6A 审计 P1-02：来源指纹不一致提示（写回后仍为待重跑，绝不洗白） */}
                    {preview.hasSourceHashMismatch ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>来源指纹与当前布局不一致</span>
                          <span className="mini-pill pill-warn">待重跑仿真</span>
                        </div>
                        <p className="page-note" style={{ margin: 0 }}>
                          该回传包来自旧版布局。写回后仿真参数会被标记为「基于旧版布局（待重跑仿真）」，
                          对比页与拥堵页会同步显示待重跑状态，不会被洗白为「已校准」。
                        </p>
                      </div>
                    ) : null}

                    {/* 拥堵校准前后对比卡 */}
                    <div className="panel-card" style={{ marginTop: 10 }}>
                      <h3>拥堵校准前后对比</h3>
                      <div className="table-scroll">
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>口径</th>
                              <th>校准前</th>
                              <th>校准后</th>
                            </tr>
                          </thead>
                          <tbody>
                            {compareRows.map((row) => (
                              <tr key={row.key}>
                                <td>{row.label}</td>
                                <td className="num">{row.before}</td>
                                <td className="num">{row.after}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {!preview.congestionPreview.after ? (
                        <p className="page-note">校验未通过时不给出校准后口径，避免误读。</p>
                      ) : null}
                    </div>

                    {/* 动态仿真绩效预览 */}
                    <div className="panel-card" style={{ marginTop: 10 }}>
                      <h3>动态仿真绩效预览</h3>
                      <div className="stat-mini-grid">
                        <div className="stat-mini">
                          <div className="l">日吞吐量</div>
                          <div className="v">{throughputText(metrics?.dailyThroughput)}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">平均在制品</div>
                          <div className="v">{wipText(metrics?.avgWip)}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">平均交付周期</div>
                          <div className="v">{leadTimeText(metrics?.avgLeadTimeHr)}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">车辆最高等待占比</div>
                          <div className="v">{pctText(maxVehicleWaitPct(metrics), 1)}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">通道最大平均排队长度</div>
                          <div className="v">{queueMax === null ? '—' : queueMax.toFixed(2)}</div>
                        </div>
                      </div>
                      {!metrics ? (
                        <p className="page-note">回传未附带动态仿真绩效，拥堵校准仍可写回。</p>
                      ) : null}
                      {isEngineering ? (
                        <details className="tech-fold">
                          <summary>工程视角：回传原始绩效字段</summary>
                          <div className="code-block">{JSON.stringify(metrics, null, 2)}</div>
                        </details>
                      ) : null}
                    </div>

                    {/* 校验问题清单 */}
                    {preview.issues.length > 0 ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>{`校验问题（${preview.issues.length}）`}</span>
                          <span className="mini-pill pill-bad">已阻断写回</span>
                        </div>
                        <ul className="matrix-issues">
                          {preview.issues.map((issue, index) => (
                            <li key={`${issue.code}-${issue.path}-${index}`}>
                              <span className="matrix-issue-text">
                                {isEngineering
                                  ? simioIssueTechText(issue)
                                  : simioIssueBusinessText(issue, maskCtx)}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}

                    {preview.warnings.length > 0 ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>{`回传提示（${preview.warnings.length}）`}</span>
                          <span className="mini-pill pill-warn">需人工复核</span>
                        </div>
                        <ul className="matrix-issues">
                          {preview.warnings.map((warning, index) => (
                            <li key={`${index}-${warning}`}>
                              <span className="matrix-issue-text">
                                {isEngineering ? warning : stage6aBusinessText(warning, maskCtx)}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}

                    {isEngineering ? (
                      <details className="tech-fold">
                        <summary>工程视角：回传原始标识</summary>
                        <div className="code-block">
                          {JSON.stringify(
                            {
                              runId: preview.runId,
                              sourceRunId: preview.sourceRunId,
                              modelVersion: preview.modelVersion,
                              sourceTimestamp: preview.sourceTimestamp,
                              persisted: preview.persisted,
                              inputHashes: preview.inputHashes,
                            },
                            null,
                            2,
                          )}
                        </div>
                      </details>
                    ) : null}

                    {/* 只读基准提示 + 一键克隆 */}
                    {isReadOnly ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>{READONLY_COMMIT_HINT}</span>
                          <span className="mini-pill pill-warn">只读基准</span>
                        </div>
                        <div className="chip-row" style={{ marginTop: 6 }}>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setCloneOpen(true)}
                          >
                            克隆为草稿
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </>
                ) : null}
              </>
            )}

            {error ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
            ) : null}
          </div>

          <div className="modal-foot">
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy}
              onClick={() => onOpenChange(false)}
            >
              取消
            </button>
            {mode === 'export' ? (
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || !caseId || !scenarioId}
                onClick={() => void handleExport()}
              >
                {busy ? '导出中…' : '立即下载'}
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  !preview ||
                  !canCommitSimio({ valid: preview.valid, isReadOnly, busy })
                }
                onClick={() => void runImport(false)}
              >
                {busy ? '写回中…' : '确认写回草稿'}
              </button>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
