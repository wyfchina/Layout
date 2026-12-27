import * as AlertDialog from '@radix-ui/react-alert-dialog';
import * as Dialog from '@radix-ui/react-dialog';
import * as Tabs from '@radix-ui/react-tabs';
import { useEffect, useMemo, useState, type FormEvent } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type {
  AuthorityStatusDefault,
  CdmUnsIssue,
  CreateCaseRequest,
  EvaluationPeriod,
  ImportIssue,
  ImportMode,
  ImportResult,
} from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { cdmCollectionText, cdmFieldText, coverageCollectionText, importPreviewCounts } from '../utils/labels';

const CASE_ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

const EVALUATION_PERIOD_OPTIONS: Array<{ value: EvaluationPeriod; label: string }> = [
  { value: 'per_shift', label: '按班次' },
  { value: 'per_day', label: '按日' },
  { value: 'per_week', label: '按周' },
  { value: 'per_month', label: '按月' },
  { value: 'per_year', label: '按年' },
];

const AUTHORITY_OPTIONS: Array<{ value: AuthorityStatusDefault; label: string }> = [
  { value: 'candidate_not_approved', label: '候选未批准' },
  { value: 'field_verified', label: '现场核实' },
];

/** 导入器问题级别 → 中文（后端给出 error / warning / info） */
const IMPORT_SEVERITY_LABEL: Record<string, string> = {
  error: '错误',
  warning: '预警',
  info: '提示',
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const first = error.issues[0];
    return first ? `${error.message}（${first.code}：${first.message}）` : error.message;
  }
  if (error instanceof Error) return error.message;
  return '未知错误';
}

/** 由案例名称给出合法短横线建议；中文名无法直译时回落到 shop-01 形式的占位编号 */
function suggestCaseId(name: string): string {
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 32);
  if (slug.length >= 2) return slug;
  const stamp = new Date().toISOString().slice(11, 19).replace(/[:]/g, '');
  return `shop-${stamp}`;
}

function isExcelIssue(issue: ImportIssue | CdmUnsIssue): issue is ImportIssue {
  return 'sheet' in issue;
}

/* ------------------------------ 新建空白案例 ------------------------------ */

function NewCaseDialog() {
  const open = useWorkbench((s) => s.caseDialog === 'new');
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const refreshCasesAndSelect = useWorkbench((s) => s.refreshCasesAndSelect);
  const pushToast = useWorkbench((s) => s.pushToast);

  const [caseName, setCaseName] = useState('');
  const [caseId, setCaseId] = useState('');
  const [caseIdTouched, setCaseIdTouched] = useState(false);
  const [floorWidthM, setFloorWidthM] = useState('40');
  const [floorLengthM, setFloorLengthM] = useState('24');
  const [evaluationPeriod, setEvaluationPeriod] = useState<EvaluationPeriod>('per_day');
  const [periodWorkHours, setPeriodWorkHours] = useState('8.0');
  const [periodsPerYear, setPeriodsPerYear] = useState('250');
  const [targetUtilization, setTargetUtilization] = useState('0.85');
  const [includeDefaultEquipment, setIncludeDefaultEquipment] = useState(true);
  const [includePerimeterAisle, setIncludePerimeterAisle] = useState(true);
  const [includeDefaultPeakAssumption, setIncludeDefaultPeakAssumption] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setCaseName('');
    setCaseId('');
    setCaseIdTouched(false);
    setFloorWidthM('40');
    setFloorLengthM('24');
    setEvaluationPeriod('per_day');
    setPeriodWorkHours('8.0');
    setPeriodsPerYear('250');
    setTargetUtilization('0.85');
    setIncludeDefaultEquipment(true);
    setIncludePerimeterAisle(true);
    setIncludeDefaultPeakAssumption(false);
    setBusy(false);
    setError(null);
  }, [open]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const name = caseName.trim();
    if (!name) {
      setError('请填写案例名称');
      return;
    }
    if (!CASE_ID_PATTERN.test(caseId)) {
      setError('案例编号只能包含字母、数字、下划线与连字符，长度 1–64');
      return;
    }
    const width = Number(floorWidthM);
    const length = Number(floorLengthM);
    if (!Number.isFinite(width) || width <= 0 || !Number.isFinite(length) || length <= 0) {
      setError('厂房宽 / 长必须为大于 0 的数值');
      return;
    }
    const payload: CreateCaseRequest = {
      caseId,
      caseName: name,
      floorWidthM: width,
      floorLengthM: length,
      evaluationPeriod,
      periodWorkHours: Number(periodWorkHours),
      periodsPerYear: Math.round(Number(periodsPerYear)),
      targetUtilization: Number(targetUtilization),
      dataOrigin: 'production',
      includeDefaultEquipment,
      includePerimeterAisle,
      includeDefaultPeakAssumption,
    };
    setBusy(true);
    setError(null);
    try {
      const created = await api.createCase(payload);
      await refreshCasesAndSelect(created.caseId);
      pushToast(`已新建空白案例「${created.caseName}」并切入`, 'ok');
      setCaseDialog(null);
    } catch (createError) {
      setError(`新建失败：${errorText(createError)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={(next) => setCaseDialog(next ? 'new' : null)}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined} style={{ width: 620 }}>
          <form onSubmit={(event) => void handleSubmit(event)}>
            <div className="modal-head">
              <Dialog.Title asChild>
                <h3>新建空白案例</h3>
              </Dialog.Title>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setCaseDialog(null)}
              >
                关闭
              </button>
            </div>
            <div className="modal-body">
              <p className="panel-lead">
                在工作区生成一个立即可用的空白车间草稿包（权威状态为「候选未批准」），整包通过契约门禁后原子落盘。
              </p>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="new-case-name">案例名称</label>
                  <input
                    id="new-case-name"
                    type="text"
                    value={caseName}
                    placeholder="例如：总装车间二期"
                    onChange={(event) => {
                      const next = event.target.value;
                      setCaseName(next);
                      if (!caseIdTouched) setCaseId(suggestCaseId(next));
                    }}
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-case-id">案例编号（字母 / 数字 / _ / -）</label>
                  <input
                    id="new-case-id"
                    type="text"
                    className="mono"
                    value={caseId}
                    onChange={(event) => {
                      setCaseIdTouched(true);
                      setCaseId(event.target.value);
                    }}
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="new-case-width">厂房宽 (m)</label>
                  <input
                    id="new-case-width"
                    type="number"
                    step={0.5}
                    min={1}
                    value={floorWidthM}
                    onChange={(event) => setFloorWidthM(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-case-length">厂房长 (m)</label>
                  <input
                    id="new-case-length"
                    type="number"
                    step={0.5}
                    min={1}
                    value={floorLengthM}
                    onChange={(event) => setFloorLengthM(event.target.value)}
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="new-case-period">评价周期</label>
                  <select
                    id="new-case-period"
                    value={evaluationPeriod}
                    onChange={(event) => setEvaluationPeriod(event.target.value as EvaluationPeriod)}
                  >
                    {EVALUATION_PERIOD_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="new-case-hours">周期工时 (h)</label>
                  <input
                    id="new-case-hours"
                    type="number"
                    step={0.5}
                    min={0.5}
                    value={periodWorkHours}
                    onChange={(event) => setPeriodWorkHours(event.target.value)}
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="new-case-periods">年周期数</label>
                  <input
                    id="new-case-periods"
                    type="number"
                    step={1}
                    min={1}
                    value={periodsPerYear}
                    onChange={(event) => setPeriodsPerYear(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-case-util">目标负荷率（0–1）</label>
                  <input
                    id="new-case-util"
                    type="number"
                    step={0.01}
                    min={0.01}
                    max={1}
                    value={targetUtilization}
                    onChange={(event) => setTargetUtilization(event.target.value)}
                  />
                </div>
              </div>
              <div className="chip-row">
                <label className="layer-row" style={{ gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={includeDefaultEquipment}
                    onChange={(event) => setIncludeDefaultEquipment(event.target.checked)}
                  />
                  <span>预置 2t 叉车 / 手推车参考设备</span>
                </label>
                <label className="layer-row" style={{ gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={includePerimeterAisle}
                    onChange={(event) => setIncludePerimeterAisle(event.target.checked)}
                  />
                  <span>生成内缩 2 m 环形主通道</span>
                </label>
                <label className="layer-row" style={{ gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={includeDefaultPeakAssumption}
                    onChange={(event) => setIncludeDefaultPeakAssumption(event.target.checked)}
                  />
                  <span>预置概念性尖峰假设</span>
                </label>
              </div>
              {error ? (
                <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
              ) : null}
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setCaseDialog(null)}
              >
                取消
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? '新建中…' : '新建并进入案例'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/* ------------------------------ 两阶段数据导入 ------------------------------ */

function ImportDialog() {
  const open = useWorkbench((s) => s.caseDialog === 'import');
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const caseId = useWorkbench((s) => s.caseId);
  const cases = useWorkbench((s) => s.cases);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const refreshCasesAndSelect = useWorkbench((s) => s.refreshCasesAndSelect);
  const pushToast = useWorkbench((s) => s.pushToast);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isEngineering = viewMode === 'engineering';

  const [tab, setTab] = useState<'excel' | 'cdm'>('excel');
  const [mode, setMode] = useState<ImportMode>('create_case');
  const [excelFile, setExcelFile] = useState<File | null>(null);
  const [ignoreSampleRows, setIgnoreSampleRows] = useState(true);
  const [authority, setAuthority] = useState<AuthorityStatusDefault>('candidate_not_approved');
  const [cdmFile, setCdmFile] = useState<File | null>(null);
  const [cdmWidth, setCdmWidth] = useState('40');
  const [cdmLength, setCdmLength] = useState('24');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);

  const currentCase = useMemo(
    () => cases.find((item) => item.caseId === caseId) ?? null,
    [cases, caseId],
  );
  const canUpdate = Boolean(currentCase && currentCase.source === 'workspace' && !isReadOnly);

  useEffect(() => {
    if (!open) return;
    setTab('excel');
    setMode('create_case');
    setExcelFile(null);
    setIgnoreSampleRows(true);
    setAuthority('candidate_not_approved');
    setCdmFile(null);
    setCdmWidth('40');
    setCdmLength('24');
    setBusy(false);
    setError(null);
    setPreview(null);
  }, [open]);

  // 输入变化后旧预检结论失效，必须重新预检才能落盘
  useEffect(() => {
    setPreview(null);
  }, [tab, mode, excelFile, ignoreSampleRows, authority, cdmFile, cdmWidth, cdmLength]);

  const runImport = async (dryRun: boolean) => {
    setBusy(true);
    setError(null);
    try {
      let result: ImportResult;
      if (tab === 'excel') {
        if (!excelFile) {
          setError('请先选择 .xlsx 台账文件');
          return;
        }
        result = await api.importExcel({
          file: excelFile,
          dryRun,
          mode,
          targetCaseId: mode === 'update_anchors' ? caseId : null,
          ignoreSampleRows,
          authorityStatusDefault: authority,
        });
      } else {
        if (!cdmFile) {
          setError('请先选择 .json 快照文件');
          return;
        }
        result = await api.importCdmUns({
          file: cdmFile,
          dryRun,
          mode,
          targetCaseId: mode === 'update_anchors' ? caseId : null,
          floorWidthM: Number(cdmWidth),
          floorLengthM: Number(cdmLength),
        });
      }
      setPreview(result);
      if (dryRun) {
        pushToast(
          result.valid ? '预检通过，可以确认落盘' : `预检未通过：${result.summary.errorCount ?? 0} 项错误`,
          result.valid ? 'ok' : 'warn',
        );
      } else if (result.caseId) {
        await refreshCasesAndSelect(result.caseId);
        pushToast('导入已落盘并切入目标案例', 'ok');
        setCaseDialog(null);
      }
    } catch (importError) {
      setPreview(null);
      setError(`导入失败：${errorText(importError)}`);
    } finally {
      setBusy(false);
    }
  };

  const templateUrl = api.excelTemplateUrl(true);
  const summary = preview?.summary ?? null;
  const coverage = preview?.coverageReport ?? null;
  // CDM_UNS 快照的 summary 不含 5 项计数，回退读 coverage.mappedCounts（见 importPreviewCounts）
  const counts = importPreviewCounts(summary, coverage);

  return (
    <Dialog.Root open={open} onOpenChange={(next) => setCaseDialog(next ? 'import' : null)}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined} style={{ width: 820 }}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>导入 Excel / CDM_UNS 数据</h3>
            </Dialog.Title>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setCaseDialog(null)}
            >
              关闭
            </button>
          </div>

          <div className="modal-body">
            <div className="chip-row" style={{ marginBottom: 8 }}>
              <a className="btn btn-sm" href={templateUrl} download>
                下载 6 页签中文模板
              </a>
              <span style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
                模板含填写说明行与下拉枚举；先预检挑错，确认无误再落盘。
              </span>
            </div>

            <div className="form-row">
              <div className="field">
                <label htmlFor="import-mode">导入模式</label>
                <select
                  id="import-mode"
                  value={mode}
                  onChange={(event) => setMode(event.target.value as ImportMode)}
                >
                  <option value="create_case">新建工作区案例</option>
                  <option value="update_anchors" disabled={!canUpdate}>
                    更新当前工作区案例主锚点
                  </option>
                </select>
              </div>
              <div className="field">
                <label>目标案例</label>
                <div style={{ fontSize: 12, paddingTop: 6 }}>
                  {mode === 'update_anchors'
                    ? (currentCase?.caseName ?? '（未选择）')
                    : '由导入器自动分配新案例编号'}
                </div>
              </div>
            </div>
            {!canUpdate ? (
              <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)', marginBottom: 8 }}>
                当前案例为只读基准或非工作区案例，「更新主锚点」不可用；请先新建或克隆工作区案例。
              </div>
            ) : null}

            <Tabs.Root value={tab} onValueChange={(value) => setTab(value === 'cdm' ? 'cdm' : 'excel')}>
              <Tabs.List className="page-tabs" aria-label="导入来源">
                <Tabs.Trigger className="page-tab" value="excel">
                  Excel 台账导入
                </Tabs.Trigger>
                <Tabs.Trigger className="page-tab" value="cdm">
                  CDM_UNS 静态快照
                </Tabs.Trigger>
              </Tabs.List>

              <Tabs.Content value="excel" className="tab-body">
                <div className="form-row">
                  <div className="field">
                    <FilePickerField
                      label="选择 .xlsx 台账文件"
                      id="import-excel-file"
                      accept=".xlsx"
                      fileName={excelFile?.name ?? null}
                      onChange={(event) => setExcelFile(event.target.files?.[0] ?? null)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="import-authority">导入数据权威状态</label>
                    <select
                      id="import-authority"
                      value={authority}
                      onChange={(event) => setAuthority(event.target.value as AuthorityStatusDefault)}
                    >
                      {AUTHORITY_OPTIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <label className="layer-row" style={{ gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={ignoreSampleRows}
                    onChange={(event) => setIgnoreSampleRows(event.target.checked)}
                  />
                  <span>忽略模板示例行（隐藏元数据页签登记的示例行号）</span>
                </label>
              </Tabs.Content>

              <Tabs.Content value="cdm" className="tab-body">
                <div className="form-row">
                  <div className="field">
                    <FilePickerField
                      label="选择 .json 快照文件"
                      id="import-cdm-file"
                      accept=".json"
                      fileName={cdmFile?.name ?? null}
                      onChange={(event) => setCdmFile(event.target.files?.[0] ?? null)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="import-cdm-width">厂房默认宽 (m)</label>
                    <input
                      id="import-cdm-width"
                      type="number"
                      step={0.5}
                      min={1}
                      value={cdmWidth}
                      onChange={(event) => setCdmWidth(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="import-cdm-length">厂房默认长 (m)</label>
                    <input
                      id="import-cdm-length"
                      type="number"
                      step={0.5}
                      min={1}
                      value={cdmLength}
                      onChange={(event) => setCdmLength(event.target.value)}
                    />
                  </div>
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
                  快照为纯文件转换，零网络访问；未识别集合与多余扩展键会在预检中列明，不会静默丢弃。
                </div>
              </Tabs.Content>
            </Tabs.Root>

            {mode === 'update_anchors' ? (
              <div
                style={{
                  marginTop: 8,
                  padding: '6px 8px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--color-warn-bg)',
                  color: 'var(--color-warn-text)',
                  fontSize: 12,
                }}
              >
                主锚点变更将使历史治理签认自动过期，需重新复审。
              </div>
            ) : null}

            {summary ? (
              <div className="panel-card" style={{ marginTop: 8 }}>
                <h3>预检汇总</h3>
                <div className="kv-grid">
                  <span>工位</span>
                  <span className="num">{counts.roleCount}</span>
                  <span>物料</span>
                  <span className="num">{counts.materialCount}</span>
                  <span>设备</span>
                  <span className="num">{counts.equipmentCount}</span>
                  <span>流线</span>
                  <span className="num">{counts.flowCount}</span>
                  <span>规则</span>
                  <span className="num">{counts.ruleCount}</span>
                  <span>错误 / 预警</span>
                  <span className="num">
                    {summary.errorCount ?? 0} / {summary.warningCount ?? 0}
                  </span>
                </div>
                {summary.stagedRoleIds && summary.stagedRoleIds.length > 0 ? (
                  <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)', marginTop: 6 }}>
                    {`自动排入暂存带工位 ${summary.stagedRoleIds.length} 个（尚未赋予正式坐标，可拖动到目标位置）`}
                  </div>
                ) : null}
                {summary.staleHint ? (
                  <div style={{ fontSize: 11.5, color: 'var(--color-warn-text)', marginTop: 6 }}>
                    {summary.staleHint}
                  </div>
                ) : null}
              </div>
            ) : null}

            {coverage ? (
              <div className="panel-card" style={{ marginTop: 8 }}>
                <h3>映射覆盖率</h3>
                <div className="kv-grid">
                  <span>来源标准</span>
                  <span>{coverage.sourceStandard}</span>
                  {Object.entries(coverage.mappedCounts).map(([key, value]) => (
                    <span key={`mapped-${key}`} style={{ display: 'contents' }}>
                      <span>{`映射 · ${coverageCollectionText(key, isEngineering)}`}</span>
                      <span className="num">{value}</span>
                    </span>
                  ))}
                </div>
                {coverage.skippedCollections.length > 0 ? (
                  <div style={{ fontSize: 11.5, marginTop: 6 }}>
                    <strong>被跳过集合：</strong>
                    {coverage.skippedCollections
                      .map(
                        (item) =>
                          `${cdmCollectionText(item.collection, isEngineering)}（${item.itemCount} 条，${item.reason}）`,
                      )
                      .join('；')}
                  </div>
                ) : null}
                {coverage.ignoredFields.length > 0 ? (
                  <div style={{ fontSize: 11.5, marginTop: 4 }}>
                    <strong>忽略的多余字段：</strong>
                    {coverage.ignoredFields.map((field) => cdmFieldText(field, isEngineering)).join('、')}
                  </div>
                ) : null}
                {coverage.defaultedFields.length > 0 ? (
                  <div style={{ fontSize: 11.5, marginTop: 4 }}>
                    <strong>按默认值补齐：</strong>
                    {coverage.defaultedFields.map((field) => cdmFieldText(field, isEngineering)).join('、')}
                  </div>
                ) : null}
              </div>
            ) : null}

            {preview ? (
              <table className="data-table" style={{ marginTop: 8 }}>
                <thead>
                  <tr>
                    <th>{tab === 'excel' ? '页签' : '集合'}</th>
                    <th className="r">行号 / 上游 ID</th>
                    <th>列 / 字段</th>
                    <th>级别</th>
                    <th>原因</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.issues.length === 0 ? (
                    <tr>
                      <td colSpan={5} style={{ color: 'var(--color-ok-text)' }}>
                        无问题记录
                      </td>
                    </tr>
                  ) : (
                    preview.issues.map((issue, index) => (
                      <tr key={index}>
                        <td>{isExcelIssue(issue) ? issue.sheet : issue.collection}</td>
                        <td className="r">
                          {isExcelIssue(issue) ? (issue.row > 0 ? issue.row : '—') : issue.upstreamId}
                        </td>
                        <td>{isExcelIssue(issue) ? issue.column : issue.field}</td>
                        <td>{IMPORT_SEVERITY_LABEL[issue.severity] ?? issue.severity}</td>
                        <td>{issue.message}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            ) : null}

            {error ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
            ) : null}
          </div>

          <div className="modal-foot">
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setCaseDialog(null)}
            >
              取消
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => void runImport(true)}
            >
              {busy ? '处理中…' : '第一步：预检数据（不落盘）'}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !preview || !preview.valid}
              onClick={() => void runImport(false)}
            >
              第二步：确认导入并落盘
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/* ------------------------------ 删除自建案例 ------------------------------ */

function DeleteCaseDialog() {
  const open = useWorkbench((s) => s.caseDialog === 'delete');
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const caseId = useWorkbench((s) => s.caseId);
  const cases = useWorkbench((s) => s.cases);
  const deleteCurrentWorkspaceCase = useWorkbench((s) => s.deleteCurrentWorkspaceCase);
  const [busy, setBusy] = useState(false);

  const target = cases.find((item) => item.caseId === caseId) ?? null;

  useEffect(() => {
    if (open) setBusy(false);
  }, [open]);

  const handleConfirm = async () => {
    setBusy(true);
    await deleteCurrentWorkspaceCase();
    setBusy(false);
    setCaseDialog(null);
  };

  return (
    <AlertDialog.Root open={open} onOpenChange={(next) => setCaseDialog(next ? 'delete' : null)}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="modal-backdrop" />
        <AlertDialog.Content className="modal-card" aria-describedby={undefined}>
          <div className="modal-head">
            <AlertDialog.Title asChild>
              <h3>删除自建案例</h3>
            </AlertDialog.Title>
          </div>
          <div className="modal-body">
            <p className="panel-lead">
              {`将永久删除工作区案例「${target?.caseName ?? '（未知）'}」及其全部情景与草稿布局，删除后自动切回基准案例。该操作不可撤销。`}
            </p>
          </div>
          <div className="modal-foot">
            <AlertDialog.Cancel asChild>
              <button type="button" className="btn btn-ghost" disabled={busy}>
                取消
              </button>
            </AlertDialog.Cancel>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void handleConfirm()}
            >
              {busy ? '删除中…' : '确认删除'}
            </button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

/* ------------------------------ 删除草稿情景 ------------------------------ */

function DeleteScenarioDialog() {
  const open = useWorkbench((s) => s.caseDialog === 'deleteScenario');
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const scenario = useWorkbench((s) => s.scenario);
  const dirty = useWorkbench((s) => s.dirty);
  const deleteCurrentWorkspaceScenario = useWorkbench((s) => s.deleteCurrentWorkspaceScenario);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) setBusy(false);
  }, [open]);

  const handleConfirm = async () => {
    setBusy(true);
    const ok = await deleteCurrentWorkspaceScenario();
    setBusy(false);
    // 失败（只读基准 / 最后一个情景 / 仍有寻优任务）时保留弹窗，由顶部错误提示说明原因
    if (ok) setCaseDialog(null);
  };

  const name = scenario?.scenarioMeta.scenarioName ?? '（未知）';

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => setCaseDialog(next ? 'deleteScenario' : null)}
    >
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="modal-backdrop" />
        <AlertDialog.Content className="modal-card" aria-describedby={undefined}>
          <div className="modal-head">
            <AlertDialog.Title asChild>
              <h3>删除草稿情景</h3>
            </AlertDialog.Title>
          </div>
          <div className="modal-body">
            <p className="panel-lead">
              {`将永久删除工作区草稿情景「${name}」的布局与视图，并同步清理该情景的计算回执、寻优任务与治理审查记录；删除后自动切到同案例的剩余情景。该操作不可撤销。`}
            </p>
            {dirty ? (
              <p style={{ fontSize: 12.5, color: 'var(--color-text-secondary)', margin: '8px 0 0' }}>
                当前情景还有未保存的改动，删除后这些改动将一并丢弃。
              </p>
            ) : null}
          </div>
          <div className="modal-foot">
            <AlertDialog.Cancel asChild>
              <button type="button" className="btn btn-ghost" disabled={busy}>
                取消
              </button>
            </AlertDialog.Cancel>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void handleConfirm()}
            >
              {busy ? '删除中…' : '确认删除'}
            </button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

/** 案例级弹窗总入口（顶栏案例切换菜单触发），全部基于 Radix，零原生弹窗 */
export function CaseAuthoringDialogs() {
  return (
    <>
      <NewCaseDialog />
      <ImportDialog />
      <DeleteCaseDialog />
      <DeleteScenarioDialog />
    </>
  );
}
