/**
 * 阶段 4C-2：DXF 四步导入向导（选文件读图层 → 刚体对齐与图层语义映射 → 零写盘预检复核 → 采纳为草稿）。
 *
 * 严格口径：
 * - 先读 #35 dxfImport 能力，不可用时给中文安装提示并禁用提交；
 * - 只读基准情景也允许打开：产出只落工作区「候选未批准 · 推演建议」草稿，绝不修改基准；
 * - 预检（dryRun=true）与图层清单严格零写盘；仅第 4 步落盘；
 * - 业务视角隐藏实体 handle、英文错误码枚举与自动生成技术标识，工程视角折叠保留原文；
 * - 全部提示走 Radix Dialog / Toast，禁用原生 window.alert / confirm / prompt。
 */

import * as Dialog from '@radix-ui/react-dialog';
import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type {
  DxfIssue,
  DxfLayersResponse,
  DxfPreviewResponse,
  DxfSavedMapping,
  DxfTransportMode,
  SolverCapabilities,
} from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { countReceiptViolations, fmt } from '../utils/labels';
import {
  applySavedMapping,
  ARC_POLICY_LABEL,
  buildDxfImportForm,
  businessIssueText,
  byTypeText,
  engineeringIssueText,
  emptyMappingForm,
  issueTitle,
  LAYER_ROLE_LABEL,
  LAYER_ROLE_OPTIONS,
  NODE_TYPE_LABEL,
  NODE_TYPE_OPTIONS,
  OBSTACLE_TYPE_LABEL,
  OBSTACLE_TYPE_OPTIONS,
  parseMappingDocument,
  savedMappingLabel,
  severityLabel,
  suggestMappingForm,
  toMappingSubmitPayload,
  TRANSPORT_MODE_LABEL,
  TRANSPORT_MODE_OPTIONS,
  UNIT_LABEL,
  unitLabel,
  unitScaleBusinessText,
  validateDxfFile,
  validateMappingForm,
  type DxfMappingForm,
  type DxfMappingRowForm,
} from '../utils/stage4c';

const ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

const STEPS = ['选文件 · 读图层', '刚体对齐 · 图层语义', '零写盘预检复核', '采纳为草稿'];

function errorText(error: unknown, isEngineering: boolean): string {
  if (error instanceof ApiError) {
    if (!isEngineering) return error.message;
    const first = error.issues[0] as { code?: string; message?: string } | undefined;
    const detail = first?.message ? `（${first.code ?? ''}：${first.message}）` : '';
    return `${error.errorCode} · ${error.message}${detail}`;
  }
  return error instanceof Error ? error.message : String(error);
}

export function DxfImportDialog() {
  const open = useWorkbench((s) => s.dxfImportOpen);
  const setOpen = useWorkbench((s) => s.setDxfImportOpen);
  const caseId = useWorkbench((s) => s.caseId);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenario = useWorkbench((s) => s.scenario);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isEngineering = viewMode === 'engineering';

  const [step, setStep] = useState(1);
  const [caps, setCaps] = useState<SolverCapabilities | null>(null);
  const [capsBusy, setCapsBusy] = useState(false);

  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [layers, setLayers] = useState<DxfLayersResponse | null>(null);
  const [layersBusy, setLayersBusy] = useState(false);

  const [savedMappings, setSavedMappings] = useState<DxfSavedMapping[]>([]);
  const [mappingsBusy, setMappingsBusy] = useState(false);
  const [selectedMapping, setSelectedMapping] = useState('');
  const [mappingWarnings, setMappingWarnings] = useState<string[]>([]);
  const [mappingFileName, setMappingFileName] = useState<string | null>(null);

  const [form, setForm] = useState<DxfMappingForm>(() => emptyMappingForm());
  const [formErrors, setFormErrors] = useState<string[]>([]);

  const [preview, setPreview] = useState<DxfPreviewResponse | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [adoptBusy, setAdoptBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newId, setNewId] = useState('');
  const [name, setName] = useState('');

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const mappingInputRef = useRef<HTMLInputElement | null>(null);

  const engineAvailable = caps?.dxfImport ? caps.dxfImport.available : true;
  const engineReason = caps?.dxfImport?.reason ?? null;
  const isReadOnly = scenario?.isReadOnly ?? true;

  const existingIds = useMemo(
    () => (caseDetail?.scenarios ?? []).map((item) => item.scenarioId),
    [caseDetail],
  );

  const reset = useCallback(() => {
    setStep(1);
    setFile(null);
    setFileError(null);
    setLayers(null);
    setLayersBusy(false);
    setSelectedMapping('');
    setMappingWarnings([]);
    setMappingFileName(null);
    setForm(emptyMappingForm());
    setFormErrors([]);
    setPreview(null);
    setPreviewBusy(false);
    setAdoptBusy(false);
    setError(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (mappingInputRef.current) mappingInputRef.current.value = '';
  }, []);

  // 打开时重置为第 1 步，读取 #35 能力与 #40 已保存映射，并生成不重名的草稿编号
  useEffect(() => {
    if (!open) return;
    reset();
    let cancelled = false;
    setCapsBusy(true);
    setMappingsBusy(true);
    void (async () => {
      try {
        const result = await api.getSolverCapabilities();
        if (!cancelled) setCaps(result);
      } catch {
        if (!cancelled) setCaps(null);
      } finally {
        if (!cancelled) setCapsBusy(false);
      }
    })();
    void (async () => {
      if (!caseId) {
        if (!cancelled) setMappingsBusy(false);
        return;
      }
      try {
        const result = await api.listDxfMappings(caseId);
        if (!cancelled) setSavedMappings(result.mappings);
      } catch {
        if (!cancelled) setSavedMappings([]);
      } finally {
        if (!cancelled) setMappingsBusy(false);
      }
    })();

    const existing = new Set(existingIds);
    const base = scenarioId ?? 'draft';
    let candidate = `${base}-dxf`;
    let index = 1;
    while (existing.has(candidate)) {
      index += 1;
      candidate = `${base}-dxf-${String(index).padStart(2, '0')}`;
    }
    setNewId(candidate);
    setName(`${scenario?.scenarioMeta.scenarioName ?? '当前情景'}（DXF 矢量直读）`);
    return () => {
      cancelled = true;
    };
  }, [open, reset, caseId, scenarioId, scenario, existingIds]);

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.target.files?.[0] ?? null;
    setFile(picked);
    setLayers(null);
    setPreview(null);
    setError(null);
    setMappingWarnings([]);
    const invalid = validateDxfFile(picked);
    setFileError(invalid);
    if (invalid || !picked || !caseId || !scenarioId || !engineAvailable) return;

    setLayersBusy(true);
    try {
      const result = await api.importDxfScenario(
        caseId,
        scenarioId,
        buildDxfImportForm({ file: picked, dryRun: true }),
      );
      if (result.mode !== 'layers') {
        setError('后端未返回图层清单，请重试。');
        return;
      }
      setLayers(result);
      setForm(suggestMappingForm(result.layerStats, result.insunits));
      setFormErrors([]);
    } catch (err) {
      setLayers(null);
      setError(errorText(err, isEngineering));
    } finally {
      setLayersBusy(false);
    }
  };

  const handleApplySaved = (filename: string) => {
    setSelectedMapping(filename);
    setPreview(null);
    setError(null);
    if (!layers) return;
    const item = savedMappings.find((entry) => entry.filename === filename);
    if (!item || !item.mapping) {
      setMappingWarnings([]);
      return;
    }
    const applied = applySavedMapping(
      form,
      { mapping: item.mapping, sourceDxfSha256: item.sourceDxfSha256 },
      layers.layerStats,
    );
    setForm(applied.form);
    setMappingWarnings(applied.warnings);
    setFormErrors([]);
  };

  const handleLocalMappingFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.target.files?.[0] ?? null;
    setMappingFileName(picked ? picked.name : null);
    setPreview(null);
    setError(null);
    if (!picked) return;
    if (!layers) {
      setError('请先在第 1 步选择 .dxf 并读取图层清单。');
      return;
    }
    try {
      const text = await picked.text();
      const parsed = parseMappingDocument(text);
      if (!parsed.ok) {
        setError(parsed.error);
        return;
      }
      const applied = applySavedMapping(form, parsed.value, layers.layerStats);
      setForm(applied.form);
      setMappingWarnings(applied.warnings);
      setSelectedMapping('');
      setFormErrors([]);
    } catch (err) {
      setError(errorText(err, isEngineering));
    }
  };

  const updateRow = (index: number, patch: Partial<DxfMappingRowForm>) => {
    setForm((current) => ({
      ...current,
      rows: current.rows.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    }));
    setPreview(null);
  };

  const toggleMode = (index: number, mode: DxfTransportMode) => {
    const row = form.rows[index];
    if (!row) return;
    const exists = row.allowedModes.includes(mode);
    updateRow(index, {
      allowedModes: exists
        ? row.allowedModes.filter((item) => item !== mode)
        : [...row.allowedModes, mode],
    });
  };

  const handlePreview = async () => {
    if (!caseId || !scenarioId || !file) return;
    const errors = validateMappingForm(form);
    setFormErrors(errors);
    if (errors.length > 0) {
      setError(null);
      return;
    }
    setPreviewBusy(true);
    setError(null);
    try {
      const result = await api.importDxfScenario(
        caseId,
        scenarioId,
        buildDxfImportForm({
          file,
          dryRun: true,
          mapping: toMappingSubmitPayload(form),
        }),
      );
      if (result.mode !== 'preview') {
        setError('后端未返回预检结果，请重试。');
        return;
      }
      setPreview(result);
    } catch (err) {
      setPreview(null);
      setError(errorText(err, isEngineering));
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleAdopt = async () => {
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
      const result = await api.importDxfScenario(
        caseId,
        scenarioId,
        buildDxfImportForm({
          file,
          dryRun: false,
          mapping: toMappingSubmitPayload(form),
          newScenarioId: newId,
          scenarioName: name.trim(),
        }),
      );
      if (result.mode !== 'preview' || !result.newScenarioId) {
        setError('后端未返回落盘结果，请重试。');
        return;
      }
      // 采纳后立即刷新案例与对比表：画布 KPI 需立刻拿到新草稿行，避免误标「当前情景为对比基线」
      const store = useWorkbench.getState();
      await store.refreshCase();
      await store.selectScenario(result.newScenarioId);
      await store.refreshComparison();
      store.setNav('canvas');
      store.requestFit();
      store.pushToast(
        `已采纳 DXF 导入为未批准草稿「${result.scenarioName ?? result.newScenarioId}」`,
        'ok',
      );
      setOpen(false);
    } catch (err) {
      setError(errorText(err, isEngineering));
    } finally {
      setAdoptBusy(false);
    }
  };

  const canGoStep2 = Boolean(layers) && !fileError;
  const canGoStep3 = canGoStep2;
  const canGoStep4 = Boolean(preview) && preview?.valid === true && (preview?.errorCount ?? 0) === 0;

  const geometry = preview?.geometryPreview ?? null;
  const evaluation = preview?.evaluationPreview ?? null;
  const receiptCounts = countReceiptViolations(evaluation?.receipt);
  const blockingIssues = (preview?.issues ?? []).filter((item) => item.severity === 'error');

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card wide" aria-describedby={undefined}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>导入车间 CAD（DXF）矢量图</h3>
            </Dialog.Title>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setOpen(false)}>
              关闭
            </button>
          </div>

          <div className="modal-body">
            <p className="panel-lead">
              四步向导：读图层 → 刚体对齐与图层语义 → 零写盘预检复核 → 采纳为草稿。
              预检与图层清单严格零写盘；仅最后一步在工作区生成「候选未批准 · 推演建议」草稿，
              绝不修改只读基准与当前情景。
            </p>

            {isReadOnly ? (
              <div className="rule-card warning">
                <div className="rule-card-head">
                  <span>当前为只读基准情景</span>
                  <span className="mini-pill pill-warn">产出仅落工作区</span>
                </div>
                <div className="tri-part">
                  <div className="k">说明</div>
                  <div className="v">
                    允许导入：产出为工作区未批准新草稿，不修改基准，也不改当前情景。
                  </div>
                </div>
              </div>
            ) : null}

            {capsBusy ? <p className="page-note">正在探测 DXF 解析引擎可用性…</p> : null}
            {!capsBusy && !engineAvailable ? (
              <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)' }}>
                <div className="rule-card-head">
                  <span>本机未安装 DXF 解析依赖</span>
                  <span
                    className="mini-pill"
                    style={{ background: 'var(--color-bad-bg)', color: 'var(--color-bad-text)' }}
                  >
                    已禁用提交
                  </span>
                </div>
                <div className="tri-part">
                  <div className="k">安装提示</div>
                  <div className="v">
                    {engineReason ?? '请先执行 pip install \'ezdxf>=1.3\'（或 pip install \'.[cad]\'）。'}
                  </div>
                </div>
              </div>
            ) : null}

            <div className="dxf-steps">
              {STEPS.map((label, index) => {
                const target = index + 1;
                const enabled =
                  target === 1 ||
                  (target === 2 && canGoStep2) ||
                  (target === 3 && canGoStep3) ||
                  (target === 4 && canGoStep4);
                return (
                  <button
                    key={label}
                    type="button"
                    className={`chip${step === target ? ' active' : ''}`}
                    disabled={!enabled}
                    onClick={() => setStep(target)}
                  >
                    {`${target}. ${label}`}
                  </button>
                );
              })}
            </div>

            {/* ---------------- 第 1 步：选文件 + 读图层 ---------------- */}
            {step === 1 ? (
              <div>
                <div className="field">
                  <FilePickerField
                    label="第 1 步：选择 .dxf 图纸并读取图层清单"
                    id="dxf-import-file"
                    inputRef={fileInputRef}
                    accept=".dxf"
                    disabled={!engineAvailable}
                    fileName={file?.name ?? null}
                    onChange={(event) => void handleFileChange(event)}
                  />
                  <p className="page-note">
                    仅支持 .dxf（ASCII 文本格式），上限 20 MB；.dwg 请先在 AutoCAD / 浩辰 / 中望中另存为
                    DXF 2010 或 DXF 2018（ASCII）。
                  </p>
                  {fileError ? (
                    <div style={{ marginTop: 6, color: 'var(--color-bad)', fontSize: 12 }}>
                      {fileError}
                    </div>
                  ) : null}
                </div>

                <div className="inline-form">
                  <div className="field">
                    <label htmlFor="dxf-saved-mapping">载入已保存映射配置（#40）</label>
                    <select
                      id="dxf-saved-mapping"
                      value={selectedMapping}
                      disabled={!layers || mappingsBusy || savedMappings.length === 0}
                      onChange={(event) => handleApplySaved(event.target.value)}
                    >
                      <option value="">
                        {mappingsBusy
                          ? '读取中…'
                          : savedMappings.length === 0
                            ? '工作区暂无已保存映射'
                            : '请选择已保存映射配置'}
                      </option>
                      {savedMappings.map((item, index) => (
                        <option key={item.filename} value={item.filename}>
                          {savedMappingLabel(item, index, isEngineering)}
                        </option>
                      ))}
                    </select>
                  </div>
                  <FilePickerField
                    inputRef={mappingInputRef}
                    accept=".json,application/json"
                    disabled={!layers}
                    buttonLabel="导入本地映射 JSON"
                    buttonClassName="btn btn-ghost"
                    fileName={mappingFileName}
                    onChange={(event) => void handleLocalMappingFile(event)}
                  />
                </div>

                {mappingWarnings.length > 0 ? (
                  <div className="rule-card warning">
                    <div className="rule-card-head">
                      <span>映射配置套用提示</span>
                      <span className="mini-pill pill-warn">需人工复核</span>
                    </div>
                    {mappingWarnings.map((item) => (
                      <div className="tri-part" key={item}>
                        <div className="k">提示</div>
                        <div className="v">{item}</div>
                      </div>
                    ))}
                  </div>
                ) : null}

                {layersBusy ? <p className="page-note">正在读取图层清单…</p> : null}

                {layers ? (
                  <>
                    {layers.layerStats.length === 0 ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>未读到任何图层与模型空间实体</span>
                          <span className="mini-pill pill-warn">无法继续映射</span>
                        </div>
                        <div className="tri-part">
                          <div className="k">可能原因</div>
                          <div className="v">
                            图纸为二进制 DXF、换行格式不被解析器支持（CRLF），或全部实体位于图纸空间。
                          </div>
                        </div>
                        <div className="tri-part">
                          <div className="k">处理建议</div>
                          <div className="v">
                            请在 AutoCAD / 浩辰 / 中望中另存为 DXF 2010 或 DXF 2018（ASCII 文本格式）后重试。
                          </div>
                        </div>
                      </div>
                    ) : null}
                    <div className="panel-card" style={{ marginTop: 10 }}>
                      <h3>图纸与图层统计</h3>
                      <p className="page-note">
                        {`模型空间实体 ${layers.modelspaceEntityCount} 个 · 图纸空间实体 ${layers.paperspaceEntityCount} 个 · $INSUNITS 探测值：${layers.insunitsName}${
                          layers.insunits === null || layers.insunits === 0 ? '（必须在第 2 步显式选择单位）' : ''
                        }`}
                      </p>
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>图层名</th>
                            <th className="r">实体数</th>
                            <th>类型分布</th>
                            <th className="r">闭合数</th>
                            <th className="r">圆 / 圆弧</th>
                            <th>块名</th>
                          </tr>
                        </thead>
                        <tbody>
                          {layers.layerStats.map((item) => (
                            <tr key={item.layer}>
                              <td className="mono">{item.layer}</td>
                              <td className="r num">{item.entityCount}</td>
                              <td>{byTypeText(item.byType)}</td>
                              <td className="r num">{item.closedCount}</td>
                              <td className="r num">{`${item.circleCount} / ${item.arcCount}`}</td>
                              <td>{item.blockNames.length > 0 ? item.blockNames.join('、') : '—'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {layers.blockHints.length > 0 ? (
                        <p className="page-note">
                          {`块参照提示 ${layers.blockHints.length} 个：${layers.blockHints
                            .slice(0, 6)
                            .map((item) => `${item.blockName}@${item.layer}`)
                            .join('、')}`}
                        </p>
                      ) : null}
                    </div>

                    {layers.warnings.length > 0 ? (
                      <div className="rule-card warning" style={{ marginTop: 10 }}>
                        <div className="rule-card-head">
                          <span>图纸读取提示</span>
                          <span className="mini-pill pill-warn">需人工复核</span>
                        </div>
                        {layers.warnings.map((item, index) => (
                          <div className="tri-part" key={`${item.code}-${index}`}>
                            <div className="k">{issueTitle(item)}</div>
                            <div className="v">{businessIssueText(item)}</div>
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </>
                ) : null}
              </div>
            ) : null}

            {/* ---------------- 第 2 步：刚体对齐 + 图层语义映射 ---------------- */}
            {step === 2 ? (
              <div>
                <div className="panel-card">
                  <h3>刚体对齐（DXF 图纸坐标 → 平台世界坐标，米）</h3>
                  <div className="inline-form">
                    <div className="field">
                      <label htmlFor="dxf-unit">图纸单位</label>
                      <select
                        id="dxf-unit"
                        value={form.unit}
                        style={
                          form.unit
                            ? undefined
                            : { borderColor: 'var(--color-bad)', color: 'var(--color-bad-text)' }
                        }
                        onChange={(event) =>
                          setForm((current) => ({
                            ...current,
                            unit: event.target.value as DxfMappingForm['unit'],
                          }))
                        }
                      >
                        <option value="">请选择（系统绝不默认）</option>
                        {(Object.keys(UNIT_LABEL) as Array<keyof typeof UNIT_LABEL>).map((unit) => (
                          <option key={unit} value={unit}>
                            {UNIT_LABEL[unit]}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="field">
                      <label htmlFor="dxf-origin-label">原点说明（必填）</label>
                      <input
                        id="dxf-origin-label"
                        type="text"
                        placeholder="例如：厂房西南角柱心"
                        value={form.originLabel}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, originLabel: event.target.value }))
                        }
                      />
                    </div>
                  </div>

                  <div className="inline-form">
                    <div className="field">
                      <label htmlFor="dxf-origin-x">基准点 DXF X</label>
                      <input
                        id="dxf-origin-x"
                        type="text"
                        className="mono"
                        value={form.dxfX}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, dxfX: event.target.value }))
                        }
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="dxf-origin-y">基准点 DXF Y</label>
                      <input
                        id="dxf-origin-y"
                        type="text"
                        className="mono"
                        value={form.dxfY}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, dxfY: event.target.value }))
                        }
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="dxf-world-x">对应世界 X（米）</label>
                      <input
                        id="dxf-world-x"
                        type="text"
                        className="mono"
                        value={form.worldX}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, worldX: event.target.value }))
                        }
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="dxf-world-y">对应世界 Y（米）</label>
                      <input
                        id="dxf-world-y"
                        type="text"
                        className="mono"
                        value={form.worldY}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, worldY: event.target.value }))
                        }
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="dxf-rotation">逆时针旋转角（度）</label>
                      <input
                        id="dxf-rotation"
                        type="text"
                        className="mono"
                        value={form.rotationDeg}
                        onChange={(event) =>
                          setForm((current) => ({ ...current, rotationDeg: event.target.value }))
                        }
                      />
                    </div>
                  </div>
                  <p className="page-note">
                    原点说明用于审计追溯（例如「厂房西南角柱心」）；世界坐标遵循右手系 SI、原点在厂房左下角、
                    +Y 向北，旋转角逆时针为正。
                  </p>

                  <details className="tech-fold">
                    <summary>比例尺核验点（可选，偏差 &gt; 1% 将阻断落盘）</summary>
                    <label className="layer-row">
                      <span>启用比例尺核验</span>
                      <input
                        type="checkbox"
                        checked={form.scaleCheckEnabled}
                        onChange={(event) =>
                          setForm((current) => ({
                            ...current,
                            scaleCheckEnabled: event.target.checked,
                          }))
                        }
                      />
                    </label>
                    <div className="inline-form">
                      <div className="field">
                        <label htmlFor="dxf-check-x">第二点 DXF X</label>
                        <input
                          id="dxf-check-x"
                          type="text"
                          className="mono"
                          value={form.dxfX2}
                          onChange={(event) =>
                            setForm((current) => ({ ...current, dxfX2: event.target.value }))
                          }
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="dxf-check-y">第二点 DXF Y</label>
                        <input
                          id="dxf-check-y"
                          type="text"
                          className="mono"
                          value={form.dxfY2}
                          onChange={(event) =>
                            setForm((current) => ({ ...current, dxfY2: event.target.value }))
                          }
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="dxf-check-dist">两点真实距离（米）</label>
                        <input
                          id="dxf-check-dist"
                          type="text"
                          className="mono"
                          value={form.expectedDistanceM}
                          onChange={(event) =>
                            setForm((current) => ({
                              ...current,
                              expectedDistanceM: event.target.value,
                            }))
                          }
                        />
                      </div>
                    </div>
                    <p className="page-note">
                      系统绝不据此拉伸 CAD 坐标：偏差超过 1% 只报错并要求人工复核单位。
                    </p>
                  </details>
                </div>

                <div className="panel-card" style={{ marginTop: 10 }}>
                  <h3>逐图层语义映射（规则建议值，必须人工确认）</h3>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>图层名</th>
                        <th>角色</th>
                        <th>属性</th>
                        <th>建议依据</th>
                      </tr>
                    </thead>
                    <tbody>
                      {form.rows.map((row, index) => (
                        <tr key={row.layer}>
                          <td className="mono">{row.layer}</td>
                          <td>
                            <select
                              aria-label={`图层 ${row.layer} 角色`}
                              value={row.role}
                              onChange={(event) =>
                                updateRow(index, {
                                  role: event.target.value as DxfMappingRowForm['role'],
                                })
                              }
                            >
                              {LAYER_ROLE_OPTIONS.map((role) => (
                                <option key={role} value={role}>
                                  {LAYER_ROLE_LABEL[role]}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td>
                            {row.role === 'obstacle' ? (
                              <div className="dxf-row-fields">
                                <select
                                  aria-label={`图层 ${row.layer} 障碍类型`}
                                  value={row.obstacleType}
                                  onChange={(event) =>
                                    updateRow(index, {
                                      obstacleType: event.target.value as DxfMappingRowForm['obstacleType'],
                                    })
                                  }
                                >
                                  <option value="">请选择障碍类型</option>
                                  {OBSTACLE_TYPE_OPTIONS.map((type) => (
                                    <option key={type} value={type}>
                                      {OBSTACLE_TYPE_LABEL[type]}
                                    </option>
                                  ))}
                                </select>
                                <label className="layer-row">
                                  <span>阻断寻路</span>
                                  <input
                                    type="checkbox"
                                    checked={row.blocksRouting}
                                    onChange={(event) =>
                                      updateRow(index, { blocksRouting: event.target.checked })
                                    }
                                  />
                                </label>
                                <input
                                  type="text"
                                  className="mono"
                                  placeholder="单线墙厚（米，可选）"
                                  aria-label={`图层 ${row.layer} 单线墙厚`}
                                  value={row.wallThicknessM}
                                  onChange={(event) =>
                                    updateRow(index, { wallThicknessM: event.target.value })
                                  }
                                />
                              </div>
                            ) : null}
                            {row.role === 'aisle' ? (
                              <div className="dxf-row-fields">
                                <input
                                  type="text"
                                  className="mono"
                                  placeholder="净宽（米，必填）"
                                  aria-label={`图层 ${row.layer} 净宽`}
                                  value={row.widthM}
                                  onChange={(event) =>
                                    updateRow(index, { widthM: event.target.value })
                                  }
                                />
                                <div className="dxf-modes">
                                  {TRANSPORT_MODE_OPTIONS.map((mode) => (
                                    <label className="layer-row" key={mode}>
                                      <span>{TRANSPORT_MODE_LABEL[mode]}</span>
                                      <input
                                        type="checkbox"
                                        checked={row.allowedModes.includes(mode)}
                                        onChange={() => toggleMode(index, mode)}
                                      />
                                    </label>
                                  ))}
                                </div>
                                <label className="layer-row">
                                  <span>单向通行</span>
                                  <input
                                    type="checkbox"
                                    checked={row.oneWay}
                                    onChange={(event) =>
                                      updateRow(index, { oneWay: event.target.checked })
                                    }
                                  />
                                </label>
                                <input
                                  type="text"
                                  className="mono"
                                  placeholder="成本系数（>0）"
                                  aria-label={`图层 ${row.layer} 成本系数`}
                                  value={row.costMultiplier}
                                  onChange={(event) =>
                                    updateRow(index, { costMultiplier: event.target.value })
                                  }
                                />
                                <select
                                  aria-label={`图层 ${row.layer} 节点类型`}
                                  value={row.nodeType}
                                  onChange={(event) =>
                                    updateRow(index, {
                                      nodeType: event.target.value as DxfMappingRowForm['nodeType'],
                                    })
                                  }
                                >
                                  <option value="">节点类型（可选）</option>
                                  {NODE_TYPE_OPTIONS.map((type) => (
                                    <option key={type} value={type}>
                                      {NODE_TYPE_LABEL[type]}
                                    </option>
                                  ))}
                                </select>
                                <input
                                  type="text"
                                  className="mono"
                                  placeholder="限高（米，可选）"
                                  aria-label={`图层 ${row.layer} 限高`}
                                  value={row.heightLimitM}
                                  onChange={(event) =>
                                    updateRow(index, { heightLimitM: event.target.value })
                                  }
                                />
                              </div>
                            ) : null}
                            {row.role !== 'obstacle' && row.role !== 'aisle' ? '—' : null}
                          </td>
                          <td>{row.suggestionReason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="panel-card" style={{ marginTop: 10 }}>
                  <h3>高级选项</h3>
                  <div className="inline-form">
                    <div className="field">
                      <label htmlFor="dxf-arc-policy">圆弧策略</label>
                      <select
                        id="dxf-arc-policy"
                        value={form.arcPolicy}
                        onChange={(event) =>
                          setForm((current) => ({
                            ...current,
                            arcPolicy: event.target.value as DxfMappingForm['arcPolicy'],
                          }))
                        }
                      >
                        {(Object.keys(ARC_POLICY_LABEL) as Array<keyof typeof ARC_POLICY_LABEL>).map(
                          (policy) => (
                            <option key={policy} value={policy}>
                              {ARC_POLICY_LABEL[policy]}
                            </option>
                          ),
                        )}
                      </select>
                    </div>
                    <label className="layer-row">
                      <span>同步渲染为精确标尺 PNG 底图</span>
                      <input
                        type="checkbox"
                        checked={form.renderFloorplanPng}
                        onChange={(event) =>
                          setForm((current) => ({
                            ...current,
                            renderFloorplanPng: event.target.checked,
                          }))
                        }
                      />
                    </label>
                  </div>
                  <p className="page-note">
                    开启后按同一刚体变换渲染矢量底图并写入画布最底层，标尺与几何所见即所算。
                  </p>
                </div>

                {formErrors.length > 0 && step === 2 ? (
                  <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)' }}>
                    <div className="rule-card-head">
                      <span>映射表尚未通过校验</span>
                      <span
                        className="mini-pill"
                        style={{ background: 'var(--color-bad-bg)', color: 'var(--color-bad-text)' }}
                      >
                        请先修正
                      </span>
                    </div>
                    {formErrors.map((item) => (
                      <div className="tri-part" key={item}>
                        <div className="k">待修正</div>
                        <div className="v">{item}</div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}

            {/* ---------------- 第 3 步：零写盘预检复核 ---------------- */}
            {step === 3 ? (
              <div>
                <div className="inline-form">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={previewBusy || adoptBusy || !file || !engineAvailable}
                    onClick={() => void handlePreview()}
                  >
                    {previewBusy ? '预检中…' : '预检复核（不落盘）'}
                  </button>
                  {preview ? (
                    <span className={`mini-pill ${preview.valid ? 'pill-ok' : 'pill-warn'}`}>
                      {preview.valid ? '预检通过' : `存在 ${preview.errorCount} 项阻断问题`}
                    </span>
                  ) : null}
                </div>

                {preview ? (
                  <>
                    {geometry ? (
                      <div className="panel-card">
                        <h3>几何摘要（零写盘）</h3>
                        <table className="data-table">
                          <tbody>
                            <tr>
                              <td>厂房轮廓</td>
                              <td className="r num">
                                {geometry.floorBoundary
                                  ? `${geometry.floorBoundary.length} 顶点`
                                  : '未产生'}
                              </td>
                            </tr>
                            <tr>
                              <td>障碍 / 圆柱近似 / 单线墙外扩</td>
                              <td className="r num">
                                {`${geometry.obstacleCount} / ${geometry.circleApproximatedCount} / ${geometry.wallOffsetCount}`}
                              </td>
                            </tr>
                            <tr>
                              <td>走廊节点 / 边 / 打断路口</td>
                              <td className="r num">
                                {`${geometry.nodeCount} / ${geometry.edgeCount} / ${geometry.splitIntersectionCount}`}
                              </td>
                            </tr>
                            <tr>
                              <td>圆弧近似数</td>
                              <td className="r num">{geometry.arcApproximatedCount}</td>
                            </tr>
                            <tr>
                              <td>工位候选提示</td>
                              <td className="r num">{preview.stationHints.length}</td>
                            </tr>
                            <tr>
                              <td>已忽略图层 / 实体</td>
                              <td className="r num">
                                {`${preview.ignored.layers.length} / ${preview.ignored.entityCount}`}
                              </td>
                            </tr>
                            <tr>
                              <td>精确标尺底图</td>
                              <td className="r num">
                                {geometry.floorplan
                                  ? `${geometry.floorplan.widthPx} × ${geometry.floorplan.heightPx} px（${fmt(geometry.floorplan.pixelsPerMeter, 2)} px/m）`
                                  : '未开启'}
                              </td>
                            </tr>
                            <tr>
                              <td>单位换算</td>
                              <td className="r num">
                                {isEngineering
                                  ? (preview.summary.unitScaleText ?? unitLabel(preview.unit))
                                  : unitScaleBusinessText(preview.scaleFactor, preview.unit)}
                              </td>
                            </tr>
                          </tbody>
                        </table>
                        {preview.ignored.layers.length > 0 ? (
                          <p className="page-note">
                            {`已忽略图层：${preview.ignored.layers
                              .map((item) => `${item.layer}（${item.entityCount}）`)
                              .join('、')}`}
                          </p>
                        ) : null}
                      </div>
                    ) : (
                      <div className="rule-card warning">
                        <div className="rule-card-head">
                          <span>未执行几何换算</span>
                          <span className="mini-pill pill-warn">映射表未过校验</span>
                        </div>
                        <div className="tri-part">
                          <div className="k">说明</div>
                          <div className="v">{preview.summary.note ?? '请先修正映射表后重新预检。'}</div>
                        </div>
                      </div>
                    )}

                    <div className="panel-card" style={{ marginTop: 10 }}>
                      <h3>平台权威复核摘要</h3>
                      <p className="page-note">
                        全部指标由平台确定性引擎重新核验，不采用 CAD 自带任何数值。
                      </p>
                      {evaluation ? (
                        <table className="data-table">
                          <tbody>
                            <tr>
                              <td>主力工艺总距（实际）</td>
                              <td className="r num">
                                {`${fmt(evaluation.receipt.metrics.tvdActualPr, 2)} m`}
                              </td>
                            </tr>
                            <tr>
                              <td>硬约束违约 / 预警 / 不可达流线</td>
                              <td className="r num">
                                {`${receiptCounts.hardGateViolations} / ${receiptCounts.warningViolations} / ${receiptCounts.unreachableFlows}`}
                              </td>
                            </tr>
                            <tr>
                              <td>年化运行成本</td>
                              <td className="r num">
                                {`${fmt(evaluation.receipt.metrics.annualOpex, 0)} 元`}
                              </td>
                            </tr>
                          </tbody>
                        </table>
                      ) : (
                        <p className="page-note">契约门禁未通过，未执行评估（避免在非法几何上产出误导性指标）。</p>
                      )}
                    </div>

                    <div className="panel-card" style={{ marginTop: 10 }}>
                      <h3>{`问题清单（${preview.issues.length}）`}</h3>
                      {preview.issues.length === 0 ? (
                        <p className="page-note">本次预检未发现任何问题。</p>
                      ) : (
                        preview.issues.map((item: DxfIssue, index: number) => (
                          <div
                            className="rule-card"
                            key={`${item.code}-${index}`}
                            style={{
                              borderLeftColor:
                                item.severity === 'error' ? 'var(--color-bad)' : 'var(--color-warn)',
                            }}
                          >
                            <div className="rule-card-head">
                              <span>{issueTitle(item)}</span>
                              <span
                                className="mini-pill"
                                style={
                                  item.severity === 'error'
                                    ? {
                                        background: 'var(--color-bad-bg)',
                                        color: 'var(--color-bad-text)',
                                      }
                                    : undefined
                                }
                              >
                                {severityLabel(item.severity)}
                              </span>
                            </div>
                            <div className="tri-part">
                              <div className="k">说明</div>
                              <div className="v">{businessIssueText(item)}</div>
                            </div>
                            {isEngineering ? (
                              <details className="tech-fold">
                                <summary>工程视角：原始问题码与实体标识</summary>
                                <div className="code-block">{engineeringIssueText(item)}</div>
                              </details>
                            ) : null}
                          </div>
                        ))
                      )}
                      {blockingIssues.length > 0 ? (
                        <p className="page-note">
                          {`存在 ${blockingIssues.length} 项阻断问题，修正后重新预检才可落盘。`}
                        </p>
                      ) : null}
                    </div>
                  </>
                ) : null}
              </div>
            ) : null}

            {/* ---------------- 第 4 步：采纳为草稿 ---------------- */}
            {step === 4 ? (
              <div>
                <div className="panel-card">
                  <h3>采纳为未批准草稿</h3>
                  <p className="page-note">
                    落盘只写工作区（output/workspaces/），生成「候选未批准 · 推演建议」草稿；
                    采纳后自动刷新案例与对比表并切回画布，绝不把新草稿误标为对比基线。
                  </p>
                  <div className="field">
                    <label htmlFor="dxf-new-id">草稿情景 ID</label>
                    <input
                      id="dxf-new-id"
                      type="text"
                      className="mono"
                      value={newId}
                      onChange={(event) => setNewId(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="dxf-new-name">草稿情景名称</label>
                    <input
                      id="dxf-new-name"
                      type="text"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </div>
                </div>
              </div>
            ) : null}

            {formErrors.length > 0 && step === 3 ? (
              <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)' }}>
                <div className="rule-card-head">
                  <span>映射表尚未通过校验，无法预检</span>
                  <span
                    className="mini-pill"
                    style={{ background: 'var(--color-bad-bg)', color: 'var(--color-bad-text)' }}
                  >
                    请回第 2 步修正
                  </span>
                </div>
                {formErrors.map((item) => (
                  <div className="tri-part" key={item}>
                    <div className="k">待修正</div>
                    <div className="v">{item}</div>
                  </div>
                ))}
              </div>
            ) : null}

            {error ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
            ) : null}
          </div>

          <div className="modal-foot">
            <button type="button" className="btn btn-ghost" onClick={() => setOpen(false)}>
              取消
            </button>
            {step > 1 ? (
              <button type="button" className="btn btn-ghost" onClick={() => setStep(step - 1)}>
                上一步
              </button>
            ) : null}
            {step < 4 ? (
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  (step === 1 && !canGoStep2) ||
                  (step === 2 && !canGoStep3) ||
                  (step === 3 && !canGoStep4)
                }
                onClick={() => setStep(step + 1)}
              >
                下一步
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled={!canGoStep4 || adoptBusy || previewBusy || !engineAvailable}
                onClick={() => void handleAdopt()}
              >
                {adoptBusy ? '采纳中…' : '采纳为草稿'}
              </button>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
