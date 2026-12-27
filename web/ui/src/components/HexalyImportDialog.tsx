import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type { HexalyImportResponse, SolverOptView } from '../api/types';
import { findRole, useWorkbench } from '../store/useWorkbench';
import { fmt, fmtSignedPct } from '../utils/labels';
import {
  buildHexalyImportForm,
  importWarningTitle,
  readPathLabel,
  validateHexalyFile,
} from '../utils/stage4b';

const ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

export interface HexalyImportDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 借用配置：为非空时随表单附带 solverOptOverride（源情景没有 views/solver_opt.json） */
  overrideView: SolverOptView | null;
  /** 落盘成功回调：由页面统一刷新案例 / 对比表并切回画布 */
  onAdopted: (result: HexalyImportResponse) => void | Promise<void>;
}

function errorMessage(error: unknown, isEngineering: boolean): string {
  if (error instanceof ApiError) {
    if (!isEngineering) return error.message;
    const first = error.issues[0];
    const detail = first ? `（${first.code}：${first.message}）` : '';
    return `${error.errorCode} · ${error.message}${detail}`;
  }
  return error instanceof Error ? error.message : String(error);
}

export function HexalyImportDialog({
  open,
  onOpenChange,
  overrideView,
  onAdopted,
}: HexalyImportDialogProps) {
  const caseId = useWorkbench((s) => s.caseId);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenario = useWorkbench((s) => s.scenario);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isEngineering = viewMode === 'engineering';

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [preview, setPreview] = useState<HexalyImportResponse | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [adoptBusy, setAdoptBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newId, setNewId] = useState('');
  const [name, setName] = useState('');

  const existingIds = useMemo(
    () => (caseDetail?.scenarios ?? []).map((item) => item.scenarioId),
    [caseDetail],
  );
  const baseScenarioId = scenarioId ?? 'draft';
  const baseScenarioName = scenario?.scenarioMeta.scenarioName ?? '当前情景';

  // 打开时重置为第一步，并按现有情景生成不重名的草稿编号与默认名称
  useEffect(() => {
    if (!open) return;
    setFile(null);
    setFileError(null);
    setPreview(null);
    setError(null);
    setPreviewBusy(false);
    setAdoptBusy(false);
    if (fileInputRef.current) fileInputRef.current.value = '';
    const existing = new Set(existingIds);
    let candidate = `${baseScenarioId}-hexaly`;
    let index = 1;
    while (existing.has(candidate)) {
      index += 1;
      candidate = `${baseScenarioId}-hexaly-${String(index).padStart(2, '0')}`;
    }
    setNewId(candidate);
    setName(`${baseScenarioName}（Excel 回传）`);
  }, [open, baseScenarioId, baseScenarioName, existingIds]);

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.target.files?.[0] ?? null;
    setFile(picked);
    setPreview(null);
    setError(null);
    setFileError(validateHexalyFile(picked));
  };

  const handlePreview = async () => {
    if (!caseId || !scenarioId) return;
    const invalid = validateHexalyFile(file);
    if (invalid || !file) {
      setFileError(invalid ?? '请先选择要回传的 .xlsx 工作簿。');
      return;
    }
    setPreviewBusy(true);
    setError(null);
    try {
      const form = buildHexalyImportForm({
        file,
        dryRun: true,
        solverOptOverride: overrideView,
      });
      setPreview(await api.importHexalyExcel(caseId, scenarioId, form));
    } catch (err) {
      setPreview(null);
      setError(errorMessage(err, isEngineering));
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleAdopt = async (event: FormEvent) => {
    event.preventDefault();
    if (!caseId || !scenarioId || !file || !preview) return;
    if (!ID_PATTERN.test(newId)) {
      setError('情景 ID 只能包含字母、数字、下划线与连字符，长度 1–64。');
      return;
    }
    if (!name.trim()) {
      setError('请填写草稿情景名称。');
      return;
    }
    setAdoptBusy(true);
    setError(null);
    try {
      const form = buildHexalyImportForm({
        file,
        dryRun: false,
        newScenarioId: newId,
        scenarioName: name.trim(),
        solverOptOverride: overrideView,
      });
      const result = await api.importHexalyExcel(caseId, scenarioId, form);
      await onAdopted(result);
      onOpenChange(false);
    } catch (err) {
      setError(errorMessage(err, isEngineering));
    } finally {
      setAdoptBusy(false);
    }
  };

  const hashWarnings = (preview?.warnings ?? []).filter(
    (item) => item.code === 'SOURCE_HASH_MISMATCH',
  );
  const delta = preview?.deltaVsBaseline ?? null;

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          <form onSubmit={(event) => void handleAdopt(event)}>
            <div className="modal-head">
              <Dialog.Title asChild>
                <h3>回传 Excel 候选排布</h3>
              </Dialog.Title>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => onOpenChange(false)}>
                关闭
              </button>
            </div>

            <div className="modal-body">
              <p className="panel-lead">
                上传在 Analytic Solver 中求解并保存后的 6 页签工作簿；平台会按回传排布重新核验全部指标，
                采纳后只在可写工作区生成「候选未批准 · 推演建议」草稿，不修改当前情景与基准。
              </p>

              {/* ---------------- 第一步：预检复核（不落盘） ---------------- */}
              <div className="field" style={{ marginBottom: 10 }}>
                <FilePickerField
                  label="第一步：选择工作簿并预检复核（不落盘）"
                  id="hexaly-import-file"
                  inputRef={fileInputRef}
                  accept=".xlsx"
                  fileName={file?.name ?? null}
                  onChange={handleFileChange}
                />
                <p className="page-note">仅支持 .xlsx，且不超过 10 MB。</p>
                {overrideView ? (
                  <p className="page-note">
                    当前情景没有求解视图，本次回传将借用已勾选的求解配置参与复核。
                  </p>
                ) : null}
                {fileError ? (
                  <div style={{ marginTop: 6, color: 'var(--color-bad)', fontSize: 12 }}>{fileError}</div>
                ) : null}
              </div>

              <div className="inline-form">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={previewBusy || adoptBusy}
                  onClick={() => void handlePreview()}
                >
                  {previewBusy ? '预检中…' : '预检复核（不落盘）'}
                </button>
                {preview ? <span className="mini-pill pill-ok">预检通过</span> : null}
              </div>

              {preview ? (
                <>
                  {hashWarnings.length > 0 ? (
                    <div className="rule-card warning" style={{ marginTop: 10 }}>
                      <div className="rule-card-head">
                        <span>{importWarningTitle(hashWarnings[0])}</span>
                        <span className="mini-pill pill-warn">需人工复核</span>
                      </div>
                      <div className="tri-part">
                        <div className="k">说明</div>
                        <div className="v">{hashWarnings[0].message}</div>
                      </div>
                      {isEngineering ? (
                        <div className="tri-part">
                          <div className="k">原始告警码</div>
                          <div className="v mono">
                            {`${hashWarnings[0].code} · ${(hashWarnings[0].details ?? []).join('、')}`}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  <div className="panel-card" style={{ marginTop: 10 }}>
                    <h3>平台权威复核结果</h3>
                    <p className="page-note">所有指标均由平台确定性引擎重新核验，不采用 Excel 自算数字。</p>
                    <table className="data-table">
                      <tbody>
                        <tr>
                          <td>主力工艺总距（实际）</td>
                          <td className="r num">{`${fmt(preview.metrics.tvdActualPr, 2)} m`}</td>
                          <td className="r num">{fmtSignedPct(delta?.tvdActualPrPct ?? null)}</td>
                        </tr>
                        <tr>
                          <td>通道效率（主力工艺）</td>
                          <td className="r num">{`${fmt(preview.metrics.aisleEffectivenessPrPct, 2)}%`}</td>
                          <td className="r num">
                            {delta?.aisleEffectivenessPrDeltaPct === null ||
                            delta?.aisleEffectivenessPrDeltaPct === undefined
                              ? '—'
                              : `${delta.aisleEffectivenessPrDeltaPct >= 0 ? '+' : ''}${fmt(delta.aisleEffectivenessPrDeltaPct, 2)} 个点`}
                          </td>
                        </tr>
                        <tr>
                          <td>年化运行成本</td>
                          <td className="r num">{`${fmt(preview.metrics.annualOpex, 0)} 元`}</td>
                          <td className="r num">
                            {delta?.annualOpexSaving === null || delta?.annualOpexSaving === undefined
                              ? '—'
                              : `${delta.annualOpexSaving >= 0 ? '省' : '增'} ${fmt(Math.abs(delta.annualOpexSaving), 0)} 元`}
                          </td>
                        </tr>
                        <tr>
                          <td>硬约束违约 / 不可达流线</td>
                          <td className="r num">
                            {`${preview.kpiCounts.hardGateViolations} / ${preview.kpiCounts.unreachableFlows}`}
                          </td>
                          <td className="r num">
                            {`${delta?.hardGateViolationsDelta ?? '—'} / ${delta?.unreachableFlowsDelta ?? '—'}`}
                          </td>
                        </tr>
                        <tr>
                          <td>混行 / 逆流冲突</td>
                          <td className="r num">{preview.crossingSummary.totalConflicts}</td>
                          <td className="r num">{delta?.crossingConflictsDelta ?? '—'}</td>
                        </tr>
                      </tbody>
                    </table>
                    <p className="page-note">
                      {`移动工位 ${preview.placements.filter((item) => item.isRelocated).length} 个 · 读值来源：${readPathLabel(preview.readPath)}`}
                    </p>
                    {isEngineering ? (
                      <details className="tech-fold">
                        <summary>工程视角：回传原始标识</summary>
                        <div className="code-block">{`readPath: ${preview.readPath}`}</div>
                        <div className="code-block">{`sourceMeta: ${JSON.stringify(preview.sourceMeta)}`}</div>
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>工位</th>
                              <th>槽位</th>
                              <th className="r">旋转</th>
                              <th className="r">X m</th>
                              <th className="r">Y m</th>
                            </tr>
                          </thead>
                          <tbody>
                            {preview.placements.map((item) => (
                              <tr key={item.roleId}>
                                <td className="mono">{item.roleId}</td>
                                <td className="mono">{item.slotId}</td>
                                <td className="r num">{`${item.rotationDeg}°`}</td>
                                <td className="r num">{fmt(item.posX, 2)}</td>
                                <td className="r num">{fmt(item.posY, 2)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </details>
                    ) : (
                      <p className="page-note">
                        {`涉及工位：${
                          preview.placements
                            .map((item) => findRole(caseDetail, item.roleId)?.displayName ?? '某工位')
                            .join('、') || '—'
                        }`}
                      </p>
                    )}
                  </div>

                  {/* ---------------- 第二步：采纳为草稿 ---------------- */}
                  <div className="field" style={{ marginTop: 10 }}>
                    <label htmlFor="hexaly-new-id">第二步：草稿情景 ID</label>
                    <input
                      id="hexaly-new-id"
                      type="text"
                      className="mono"
                      value={newId}
                      onChange={(event) => setNewId(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="hexaly-new-name">草稿情景名称</label>
                    <input
                      id="hexaly-new-name"
                      type="text"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </div>
                </>
              ) : null}

              {error ? (
                <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
              ) : null}
            </div>

            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => onOpenChange(false)}>
                取消
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={!preview || adoptBusy || previewBusy}
              >
                {adoptBusy ? '采纳中…' : '采纳为草稿'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
