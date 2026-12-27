/**
 * 阶段 5A-2 任务4：From-To 矩阵面板（与画布双向聚光灯联动）。
 *
 * - 三态切换：全部搬运（只读汇总）/ 仅起止频次（可编辑）/ 仅工艺路线（只读）；
 * - 对角线置灰禁编；热力按相对强度分档（色值一律走 tokens.css 的 --matrix-heat-*）；
 * - 对称双向 (A→B) 与 (B→A) 均 > 0 时标「双向」徽标，并在矩阵下方汇总双向 / 疑似返工工位对；
 * - 点击非空矩阵格 → select({ type: 'pair', fromRoleId, toRoleId })，右侧图聚光灯高亮起止对（不跳页）；
 * - 反向联动：画布选中单条流线时自动高亮矩阵对应格；
 * - 可写草稿 + 仅起止频次模式：单击单元格行内改数（#43 预检 → 落盘两阶段）与「从 Excel 粘贴矩阵」；
 * - 只读基准情景给出「克隆为草稿后编辑」提示；业务视角零内部编号，工程视角可展开看原始标识。
 */

import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useState } from 'react';

import { api, ApiError } from '../api/client';
import type {
  FromToMatrixChange,
  FromToMatrixIssue,
  FromToMatrixRequest,
  FromToMatrixResponse,
  FromToZeroPolicy,
} from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { fmt } from '../utils/labels';
import {
  buildFromToMatrix,
  matrixIssueBusinessText,
  matrixIssueEngineeringText,
  matrixIssueSeverityLabel,
  matrixIssueTitle,
  matrixModeHint,
  matrixModeLabel,
  matrixSummaryText,
  parseFromToTsv,
  zeroPolicyLabel,
  type FromToTsvRole,
  type InternalIdContext,
  type MatrixCell,
  type MatrixMode,
} from '../utils/stage5a';

const MODES: MatrixMode[] = ['all', 'ft', 'pr'];

// 阶段 5A–6A 审计 P2-01：起止频次属案例级共享搬运需求，改动影响同案例其他草稿情景
const SHARED_DEMAND_IMPACT_HINT =
  '更新起止频次将写入案例级搬运需求，同步影响同案例下的其他草稿情景，并使相关草稿的既有治理签认与仿真校准进入过期状态。';

const ACTION_LABEL: Record<string, string> = {
  created: '新增',
  updated: '更新',
  zeroed: '清零',
  deleted: '删除',
  unchanged: '未变',
};

const ACTION_PILL: Record<string, string> = {
  created: 'pill-ok',
  updated: 'pill-warn',
  zeroed: 'pill-warn',
  deleted: 'pill-bad',
  unchanged: '',
};

function normalizeIssues(raw: unknown): FromToMatrixIssue[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const record = (item ?? {}) as Record<string, unknown>;
    return {
      code: typeof record.code === 'string' ? record.code : 'UNKNOWN',
      severity: typeof record.severity === 'string' ? record.severity : 'error',
      path: typeof record.path === 'string' ? record.path : '',
      message: typeof record.message === 'string' ? record.message : '',
    };
  });
}

function changeText(change: FromToMatrixChange): string {
  const parts: string[] = [];
  if (typeof change.tripCountPerPeriod === 'number') {
    parts.push(`每期趟次 ${fmt(change.tripCountPerPeriod, 2)}`);
  }
  if (typeof change.from === 'number' && typeof change.to === 'number') {
    parts.push(`${fmt(change.from, 2)} → ${fmt(change.to, 2)}`);
  }
  return parts.join(' · ');
}

function IssueList({
  issues,
  ctx,
  engineering,
}: {
  issues: FromToMatrixIssue[];
  ctx: InternalIdContext;
  engineering: boolean;
}) {
  if (issues.length === 0) return null;
  return (
    <ul className="matrix-issues">
      {issues.map((issue, index) => (
        <li key={`${issue.code}-${index}`}>
          <span
            className={`mini-pill ${issue.severity === 'error' ? 'pill-bad' : 'pill-warn'}`}
          >
            {matrixIssueSeverityLabel(issue.severity)}
          </span>
          <span className="matrix-issue-title">{matrixIssueTitle(issue)}</span>
          <span className="matrix-issue-text">{matrixIssueBusinessText(issue, ctx)}</span>
          {engineering ? (
            <span className="matrix-issue-raw mono">{matrixIssueEngineeringText(issue)}</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function ChangeList({
  changes,
  engineering,
}: {
  changes: FromToMatrixChange[];
  engineering: boolean;
}) {
  if (changes.length === 0) return null;
  return (
    <ul className="matrix-changes">
      {changes.slice(0, 60).map((change, index) => (
        <li key={`${change.index}-${index}`}>
          <span className={`mini-pill ${ACTION_PILL[change.action] ?? ''}`}>
            {ACTION_LABEL[change.action] ?? '变更'}
          </span>
          <span className="mono">{`#${change.index + 1}`}</span>
          <span>{changeText(change) || '—'}</span>
          {change.warning ? (
            <span className="matrix-issue-text">
              {change.warning === 'DELETE_DOWNGRADED_TO_ZERO'
                ? '该记录已批准或仍被引用，不能删除，已安全降级为置零。'
                : '需要人工核对'}
            </span>
          ) : null}
          {engineering && change.flowId ? (
            <span className="matrix-issue-raw mono">{change.flowId}</span>
          ) : null}
        </li>
      ))}
      {changes.length > 60 ? (
        <li className="matrix-muted">{`… 另有 ${changes.length - 60} 条变更未展示`}</li>
      ) : null}
    </ul>
  );
}

interface EditorState {
  fromRoleId: string;
  toRoleId: string;
  fromName: string;
  toName: string;
  text: string;
  equipmentId: string;
  precheck: FromToMatrixResponse | null;
  precheckKey: string | null;
  busy: boolean;
  error: string | null;
}

export function FromToMatrixPanel() {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const scenario = useWorkbench((s) => s.scenario);
  const evaluation = useWorkbench((s) => s.evaluation);
  const selection = useWorkbench((s) => s.selection);
  const viewMode = useWorkbench((s) => s.viewMode);
  const select = useWorkbench((s) => s.select);
  const setLayer = useWorkbench((s) => s.setLayer);
  const setRouteMode = useWorkbench((s) => s.setRouteMode);
  const pushToast = useWorkbench((s) => s.pushToast);
  const refreshCase = useWorkbench((s) => s.refreshCase);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const refreshComparison = useWorkbench((s) => s.refreshComparison);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);

  const [mode, setMode] = useState<MatrixMode>('all');
  const [editor, setEditor] = useState<EditorState | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);

  const isEngineering = viewMode === 'engineering';
  const isReadOnly = scenario?.isReadOnly ?? true;
  const canEdit = !isReadOnly && mode === 'ft';

  const roles = useMemo(() => {
    const list = (caseDetail?.anchors.manufacturingRoles ?? []).map((role) => ({
      roleId: role.id,
      roleName: role.displayName || role.id,
      roleCode: role.roleCode ?? null,
    }));
    return list;
  }, [caseDetail]);

  const equipments = useMemo(
    () =>
      (caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => ({
        id: item.id,
        name: item.displayName || item.id,
      })),
    [caseDetail],
  );

  const matrix = useMemo(
    () =>
      buildFromToMatrix({
        flows: evaluation?.flows ?? [],
        roles,
        mode,
        specs: caseDetail?.anchors.materialFlowSpecs ?? [],
      }),
    [evaluation, roles, mode, caseDetail],
  );

  const idContext = useMemo<InternalIdContext>(() => {
    const roleNames: Record<string, string> = {};
    for (const role of roles) roleNames[role.roleId] = role.roleName;
    const equipmentNames: Record<string, string> = {};
    for (const item of equipments) equipmentNames[item.id] = item.name;
    const flowNames: Record<string, string> = {};
    for (const flow of evaluation?.flows ?? []) flowNames[flow.flowId] = flow.displayName;
    return { roleNames, equipmentNames, flowNames };
  }, [roles, equipments, evaluation]);

  // 矩阵 → 画布：pair 选中；画布 → 矩阵：单条流线选中时高亮其起止格
  const highlight = useMemo(() => {
    if (!selection) return null;
    if (selection.type === 'pair' && selection.fromRoleId && selection.toRoleId) {
      return { from: selection.fromRoleId, to: selection.toRoleId };
    }
    if (selection.type === 'flow') {
      const flow = (evaluation?.flows ?? []).find((item) => item.flowId === selection.id);
      return flow ? { from: flow.fromRoleId, to: flow.toRoleId } : null;
    }
    return null;
  }, [selection, evaluation]);

  const openEditor = (cell: MatrixCell) => {
    const record = cell.ftRecords.length === 1 ? cell.ftRecords[0] : null;
    setEditor({
      fromRoleId: cell.fromRoleId,
      toRoleId: cell.toRoleId,
      fromName: cell.fromRoleName,
      toName: cell.toRoleName,
      text: record ? String(record.tripCountPerPeriod) : cell.value > 0 ? String(cell.value) : '',
      equipmentId: record?.equipmentId ?? '',
      precheck: null,
      precheckKey: null,
      busy: false,
      error: null,
    });
  };

  const selectPair = (fromRoleId: string, toRoleId: string) => {
    setRouteMode('actual');
    setLayer('flows', true);
    setLayer('stations', true);
    select({
      type: 'pair',
      id: `${fromRoleId}->${toRoleId}`,
      fromRoleId,
      toRoleId,
    });
  };

  const handleCellClick = (cell: MatrixCell) => {
    if (cell.isDiagonal) return;
    selectPair(cell.fromRoleId, cell.toRoleId);
    if (canEdit) openEditor(cell);
  };

  const editorKey = editor
    ? JSON.stringify([editor.text, editor.equipmentId, editor.fromRoleId, editor.toRoleId])
    : null;
  const precheckStale = Boolean(editor?.precheck && editor.precheckKey !== editorKey);

  const buildSingleRequest = (target: EditorState, dryRun: boolean): FromToMatrixRequest | null => {
    const numeric = Number(target.text);
    if (target.text.trim() === '' || !Number.isFinite(numeric)) {
      return null;
    }
    if (numeric < 0) return null;
    const defaultEquipmentId = target.equipmentId || equipments[0]?.id || '';
    if (!defaultEquipmentId) return null;
    return {
      dryRun,
      defaultEquipmentId,
      zeroPolicy: 'set_zero',
      cells: [
        {
          fromRoleId: target.fromRoleId,
          toRoleId: target.toRoleId,
          tripCountPerPeriod: numeric,
          equipmentProfileId: target.equipmentId || null,
        },
      ],
    };
  };

  const runEditor = async (dryRun: boolean) => {
    if (!editor || !caseId || !scenarioId) return;
    const body = buildSingleRequest(editor, dryRun);
    if (!body) {
      setEditor((prev) =>
        prev
          ? {
              ...prev,
              error:
                equipments.length === 0
                  ? '当前案例没有可用的搬运设备，无法写入起止频次。'
                  : '请填写非负数值的每期趟次。',
              precheck: null,
              precheckKey: null,
            }
          : prev,
      );
      return;
    }
    setEditor((prev) => (prev ? { ...prev, busy: true, error: null } : prev));
    try {
      const response = await api.updateFromToMatrix(caseId, scenarioId, body);
      if (dryRun) {
        setEditor((prev) =>
          prev ? { ...prev, busy: false, precheck: response, precheckKey: editorKey } : prev,
        );
        return;
      }
      await refreshCase();
      await selectScenario(scenarioId);
      await refreshComparison();
      pushToast(`起止频次已落盘：${matrixSummaryText(response.summary)}`, 'ok');
      setEditor((prev) => (prev ? { ...prev, busy: false, precheck: null, precheckKey: null } : prev));
    } catch (error) {
      if (error instanceof ApiError) {
        const issues = normalizeIssues(error.issues);
        setEditor((prev) =>
          prev
            ? {
                ...prev,
                busy: false,
                error:
                  error.errorCode === 'FORBIDDEN_READONLY_BENCHMARK'
                    ? '当前为只读基准情景，请先克隆为草稿后再编辑。'
                    : '矩阵校验未通过，磁盘零变化。',
                precheck: dryRun
                  ? null
                  : {
                      valid: false,
                      dryRun: false,
                      summary: {},
                      changes: [],
                      issues,
                    },
                precheckKey: dryRun ? null : editorKey,
              }
            : prev,
        );
        if (!dryRun) {
          pushToast('矩阵校验未通过，磁盘零变化', 'bad');
        }
        return;
      }
      setEditor((prev) =>
        prev
          ? { ...prev, busy: false, error: error instanceof Error ? error.message : '请求失败' }
          : prev,
      );
    }
  };

  return (
    <div className="matrix-panel">
      <div className="matrix-toolbar">
        <div className="segmented" role="tablist" aria-label="矩阵查看模式">
          {MODES.map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={mode === item}
              className={mode === item ? 'active' : undefined}
              onClick={() => {
                setMode(item);
                setEditor(null);
              }}
            >
              {matrixModeLabel(item)}
            </button>
          ))}
        </div>
        {canEdit ? (
          <button type="button" className="btn btn-sm" onClick={() => setPasteOpen(true)}>
            从 Excel 粘贴矩阵
          </button>
        ) : null}
      </div>

      <p className="page-note">{matrixModeHint(mode)}</p>
      <p className="page-note">{SHARED_DEMAND_IMPACT_HINT}</p>

      {isReadOnly ? (
        <div className="rule-card" style={{ borderLeftColor: 'var(--color-warn)' }}>
          <div className="rule-card-head">
            <span>只读基准情景</span>
            <span className="mini-pill pill-warn">不可编辑</span>
          </div>
          <p className="page-note" style={{ margin: 0 }}>
            当前情景为只读基准，矩阵仅供查看。克隆为草稿后即可编辑起止频次。
          </p>
          <div className="chip-row" style={{ marginTop: 6 }}>
            <button type="button" className="btn btn-sm" onClick={() => setCloneOpen(true)}>
              克隆为草稿后编辑
            </button>
          </div>
        </div>
      ) : null}

      {!isReadOnly && mode !== 'ft' ? (
        <p className="page-note">切到「仅起止频次」后可编辑单元格并粘贴 Excel 矩阵。</p>
      ) : null}

      <div className="matrix-wrap">
        <table className="matrix-table">
          <thead>
            <tr>
              <th className="matrix-corner">起点 ↓ / 终点 →</th>
              {matrix.roles.map((role) => (
                <th key={role.roleId} title={role.roleName}>
                  <span className="matrix-th-name">{role.roleName}</span>
                  {isEngineering && role.roleCode ? (
                    <span className="matrix-th-code mono">{role.roleCode}</span>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {matrix.rows.map((row, rowIndex) => {
              const fromRole = matrix.roles[rowIndex];
              return (
                <tr key={fromRole.roleId}>
                  <th scope="row" title={fromRole.roleName}>
                    <span className="matrix-th-name">{fromRole.roleName}</span>
                    {isEngineering && fromRole.roleCode ? (
                      <span className="matrix-th-code mono">{fromRole.roleCode}</span>
                    ) : null}
                  </th>
                  {row.map((cell) => {
                    const isSelected =
                      highlight !== null &&
                      highlight.from === cell.fromRoleId &&
                      highlight.to === cell.toRoleId;
                    const classNames = ['matrix-cell'];
                    if (cell.isDiagonal) classNames.push('diag');
                    else if (cell.value <= 0) classNames.push('empty');
                    else classNames.push(`heat-${cell.heatLevel}`);
                    if (isSelected) classNames.push('selected');
                    if (cell.editable && canEdit) classNames.push('editable');
                    const title = cell.isDiagonal
                      ? '对角线（自环）不可编辑'
                      : `${cell.fromRoleName} → ${cell.toRoleName}：工艺路线 ${fmt(cell.prIntensity, 2)}（${cell.prCount} 条）· 起止频次 ${fmt(cell.ftIntensity, 2)}（${cell.ftCount} 条）`;
                    return (
                      <td key={`${cell.fromRoleId}-${cell.toRoleId}`} className={classNames.join(' ')}>
                        <button
                          type="button"
                          className="matrix-cell-btn"
                          title={title}
                          disabled={cell.isDiagonal}
                          onClick={() => handleCellClick(cell)}
                        >
                          {cell.isDiagonal ? (
                            <span className="matrix-diag-mark">—</span>
                          ) : (
                            <>
                              <span className="matrix-value">{cell.value > 0 ? fmt(cell.value, 1) : ''}</span>
                              {cell.isBidirectional ? (
                                <span className="matrix-bidi">双向</span>
                              ) : null}
                              {isEngineering && cell.value > 0 ? (
                                <span className="matrix-sub mono">
                                  {`工艺 ${cell.prCount} / 频次 ${cell.ftCount}`}
                                </span>
                              ) : null}
                            </>
                          )}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {matrix.roles.length === 0 ? <p className="page-note">当前情景没有可展示的工位或流线。</p> : null}

      {/* 双向 / 疑似返工汇总 */}
      <div className="matrix-section">
        <div className="matrix-section-title">
          {`双向 / 疑似返工工位对（${matrix.bidirectionalPairs.length}）`}
        </div>
        {matrix.bidirectionalPairs.length === 0 ? (
          <p className="page-note">当前模式下没有同时存在往返搬运的工位对。</p>
        ) : (
          <ul className="matrix-bidi-list">
            {matrix.bidirectionalPairs.map((pair) => (
              <li key={`${pair.aRoleId}-${pair.bRoleId}`}>
                <button
                  type="button"
                  className="matrix-bidi-item"
                  onClick={() => selectPair(pair.aRoleId, pair.bRoleId)}
                >
                  <span>{`${pair.aRoleName} ⇄ ${pair.bRoleName}`}</span>
                  <span className="matrix-muted">
                    {`去 ${fmt(pair.forward, 1)} · 回 ${fmt(pair.backward, 1)} · 合计 ${fmt(pair.total, 1)}`}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* 单格行内编辑（#43 预检 → 落盘） */}
      {editor && canEdit ? (
        <div className="matrix-editor">
          <div className="matrix-section-title">
            {`编辑起止频次：${editor.fromName} → ${editor.toName}`}
          </div>
          <div className="matrix-editor-row">
            <label htmlFor="matrix-trip-input">每期趟次</label>
            <input
              id="matrix-trip-input"
              type="number"
              min={0}
              step={1}
              className="mono"
              value={editor.text}
              onChange={(event) =>
                setEditor((prev) => (prev ? { ...prev, text: event.target.value } : prev))
              }
            />
            <label htmlFor="matrix-equip-select">搬运设备</label>
            <select
              id="matrix-equip-select"
              value={editor.equipmentId}
              onChange={(event) =>
                setEditor((prev) => (prev ? { ...prev, equipmentId: event.target.value } : prev))
              }
            >
              <option value="">默认（首个搬运设备）</option>
              {equipments.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
          <div className="matrix-editor-actions">
            <button
              type="button"
              className="btn btn-sm"
              disabled={editor.busy}
              onClick={() => void runEditor(true)}
            >
              {editor.busy ? '处理中…' : '预检（零写盘）'}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={editor.busy || !editor.precheck || !editor.precheck.valid || precheckStale}
              onClick={() => void runEditor(false)}
            >
              确认落盘
            </button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setEditor(null)}>
              取消
            </button>
          </div>
          {precheckStale ? (
            <p className="page-note" style={{ color: 'var(--color-warn-text)' }}>
              输入已变更，请重新预检后再落盘。
            </p>
          ) : null}
          {editor.error ? (
            <p className="page-note" style={{ color: 'var(--color-bad)' }}>
              {editor.error}
            </p>
          ) : null}
          {editor.precheck ? (
            <div className="matrix-result">
              <div className="matrix-result-head">
                <span
                  className={`mini-pill ${editor.precheck.valid ? 'pill-ok' : 'pill-bad'}`}
                >
                  {editor.precheck.valid
                    ? '预检通过（零写盘）'
                    : editor.precheck.dryRun
                      ? '预检未通过'
                      : '落盘被拦截（磁盘零变化）'}
                </span>
                <span>{matrixSummaryText(editor.precheck.summary)}</span>
              </div>
              <p className="page-note" style={{ color: 'var(--color-warn-text)' }}>
                {SHARED_DEMAND_IMPACT_HINT}
              </p>
              <IssueList
                issues={normalizeIssues(editor.precheck.issues)}
                ctx={idContext}
                engineering={isEngineering}
              />
              <ChangeList changes={editor.precheck.changes ?? []} engineering={isEngineering} />
            </div>
          ) : null}
        </div>
      ) : null}

      {canEdit ? (
        <FromToPasteDialog
          open={pasteOpen}
          onOpenChange={setPasteOpen}
          roles={roles}
          equipments={equipments}
          idContext={idContext}
          engineering={isEngineering}
        />
      ) : null}
    </div>
  );
}

/** 两阶段粘贴弹窗：Ctrl+V 贴 TSV → 第一步 #43 dryRun=true 零写盘预检 → 第二步 dryRun=false 落盘 */
function FromToPasteDialog({
  open,
  onOpenChange,
  roles,
  equipments,
  idContext,
  engineering,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  roles: Array<{ roleId: string; roleName: string; roleCode: string | null }>;
  equipments: Array<{ id: string; name: string }>;
  idContext: InternalIdContext;
  engineering: boolean;
}) {
  const caseId = useWorkbench((s) => s.caseId);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const pushToast = useWorkbench((s) => s.pushToast);
  const refreshCase = useWorkbench((s) => s.refreshCase);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const refreshComparison = useWorkbench((s) => s.refreshComparison);

  const [defaultEquipmentId, setDefaultEquipmentId] = useState(equipments[0]?.id ?? '');
  const [zeroPolicy, setZeroPolicy] = useState<FromToZeroPolicy>('set_zero');
  const [rawText, setRawText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [precheck, setPrecheck] = useState<FromToMatrixResponse | null>(null);
  const [precheckKey, setPrecheckKey] = useState<string | null>(null);
  const [committed, setCommitted] = useState<FromToMatrixResponse | null>(null);

  const tsvRoles = useMemo<FromToTsvRole[]>(
    () => roles.map((role) => ({ roleId: role.roleId, displayName: role.roleName, roleCode: role.roleCode })),
    [roles],
  );

  useEffect(() => {
    if (!defaultEquipmentId && equipments.length > 0) {
      setDefaultEquipmentId(equipments[0].id);
    }
  }, [defaultEquipmentId, equipments]);

  const parsed = useMemo(
    () => parseFromToTsv(rawText, tsvRoles, { emptyPolicy: 'skip' }),
    [rawText, tsvRoles],
  );

  const currentKey = JSON.stringify([rawText, defaultEquipmentId, zeroPolicy]);
  const precheckStale = precheck !== null && precheckKey !== currentKey;
  const parseBlocked = parsed.errors.length > 0 || parsed.cells.length === 0;

  const runStage = async (dryRun: boolean) => {
    if (!caseId || !scenarioId) return;
    if (dryRun && parseBlocked) return;
    setBusy(true);
    setError(null);
    try {
      const response = await api.updateFromToMatrix(caseId, scenarioId, {
        dryRun,
        defaultEquipmentId: defaultEquipmentId || equipments[0]?.id || '',
        zeroPolicy,
        cells: parsed.cells.map((cell) => ({
          fromRoleId: cell.fromRoleId,
          toRoleId: cell.toRoleId,
          tripCountPerPeriod: cell.tripCountPerPeriod,
          equipmentProfileId: null,
        })),
      });
      if (dryRun) {
        setPrecheck(response);
        setPrecheckKey(currentKey);
        setCommitted(null);
      } else {
        await refreshCase();
        await selectScenario(scenarioId);
        await refreshComparison();
        setCommitted(response);
        setPrecheck(null);
        setPrecheckKey(null);
        pushToast(`矩阵已落盘：${matrixSummaryText(response.summary)}`, 'ok');
      }
    } catch (caught) {
      if (caught instanceof ApiError) {
        const issues = normalizeIssues(caught.issues);
        if (caught.errorCode === 'FORBIDDEN_READONLY_BENCHMARK') {
          setError('当前为只读基准情景，请先克隆为草稿后再编辑。');
        } else {
          setError(dryRun ? '预检未通过（磁盘零变化）。' : '矩阵校验未通过，磁盘零变化。');
        }
        setPrecheck({
          valid: false,
          dryRun,
          summary: {},
          changes: [],
          issues,
        });
        setPrecheckKey(currentKey);
        setCommitted(null);
      } else {
        setError(caught instanceof Error ? caught.message : '请求失败');
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card wide" aria-describedby={undefined}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>从 Excel 粘贴 From-To 矩阵</h3>
            </Dialog.Title>
          </div>
          <div className="modal-body">
            <p className="panel-lead">
              在 Excel 或 WPS 中选中带表头的矩形区域（含首行终点工位名与首列起点工位名），Ctrl+V
              粘贴到下方文本框。第一步预检零写盘，通过后再确认落盘。
            </p>

            <div className="panel-card">
              <h3>导入选项</h3>
              <div className="dxf-row-fields">
                <label htmlFor="paste-equip">默认搬运设备</label>
                <select
                  id="paste-equip"
                  value={defaultEquipmentId}
                  onChange={(event) => setDefaultEquipmentId(event.target.value)}
                >
                  {equipments.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
                <label htmlFor="paste-zero">零值策略</label>
                <select
                  id="paste-zero"
                  value={zeroPolicy}
                  onChange={(event) => setZeroPolicy(event.target.value as FromToZeroPolicy)}
                >
                  <option value="set_zero">{zeroPolicyLabel('set_zero')}</option>
                  <option value="delete_draft">{zeroPolicyLabel('delete_draft')}</option>
                </select>
              </div>
            </div>

            <div className="panel-card" style={{ marginTop: 10 }}>
              <h3>粘贴区（TSV）</h3>
              <textarea
                className="matrix-paste-area mono"
                rows={8}
                placeholder={'起点＼终点\t机加 1\t总装\n机加 1\t0\t12\n总装\t3\t0'}
                value={rawText}
                onChange={(event) => {
                  setRawText(event.target.value);
                  setCommitted(null);
                }}
              />
              <p className="page-note">
                {`已识别终点列 ${parsed.headerRoleIds.length} 个 · 起点行 ${parsed.rowRoleIds.length} 个 · 有效单元格 ${parsed.cells.length} 个 · 忽略对角线 ${parsed.ignoredDiagonal} 个 · 忽略空行 ${parsed.ignoredEmptyRows} 行 · 忽略空白格 ${parsed.ignoredEmptyCells} 个`}
              </p>
            </div>

            {parsed.errors.length > 0 ? (
              <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)', marginTop: 10 }}>
                <div className="rule-card-head">
                  <span>{`解析发现 ${parsed.errors.length} 处问题`}</span>
                  <span className="mini-pill pill-bad">已拦截，未提交</span>
                </div>
                <ul className="matrix-issues">
                  {parsed.errors.slice(0, 30).map((item, index) => (
                    <li key={`${item.row}-${item.column}-${index}`}>
                      <span className="mini-pill pill-bad">
                        {item.column > 0 ? `第 ${item.row} 行第 ${item.column} 列` : `第 ${item.row} 行`}
                      </span>
                      <span className="matrix-issue-text">{item.message}</span>
                    </li>
                  ))}
                  {parsed.errors.length > 30 ? (
                    <li className="matrix-muted">{`… 另有 ${parsed.errors.length - 30} 处问题未展示`}</li>
                  ) : null}
                </ul>
              </div>
            ) : null}

            {parsed.cells.length === 0 && rawText.trim() !== '' && parsed.errors.length === 0 ? (
              <p className="page-note" style={{ color: 'var(--color-bad)' }}>
                未解析到任何有效单元格，请检查是否复制了带表头的矩形区域。
              </p>
            ) : null}

            {error ? (
              <p className="page-note" style={{ color: 'var(--color-bad)' }}>
                {error}
              </p>
            ) : null}

            {precheck ? (
              <div className="matrix-result">
                <div className="matrix-result-head">
                  <span className={`mini-pill ${precheck.valid ? 'pill-ok' : 'pill-bad'}`}>
                    {precheck.valid
                      ? '预检通过（零写盘）'
                      : precheck.dryRun
                        ? '预检未通过'
                        : '落盘被拦截（磁盘零变化）'}
                  </span>
                  <span>{matrixSummaryText(precheck.summary)}</span>
                </div>
                <p className="page-note" style={{ color: 'var(--color-warn-text)' }}>
                  {SHARED_DEMAND_IMPACT_HINT}
                </p>
                {precheckStale ? (
                  <p className="page-note" style={{ color: 'var(--color-warn-text)' }}>
                    输入或选项已变更，请重新预检后再落盘。
                  </p>
                ) : null}
                <IssueList
                  issues={normalizeIssues(precheck.issues)}
                  ctx={idContext}
                  engineering={engineering}
                />
                <ChangeList changes={precheck.changes ?? []} engineering={engineering} />
              </div>
            ) : null}

            {committed ? (
              <div className="matrix-result">
                <div className="matrix-result-head">
                  <span className="mini-pill pill-ok">已落盘并重算权威评估</span>
                  <span>{matrixSummaryText(committed.summary)}</span>
                </div>
                <IssueList
                  issues={normalizeIssues(committed.issues)}
                  ctx={idContext}
                  engineering={engineering}
                />
                <ChangeList changes={committed.changes ?? []} engineering={engineering} />
              </div>
            ) : null}
          </div>
          <div className="modal-foot">
            <Dialog.Close asChild>
              <button type="button" className="btn btn-ghost" disabled={busy}>
                关闭
              </button>
            </Dialog.Close>
            <button
              type="button"
              className="btn"
              disabled={busy || parseBlocked}
              onClick={() => void runStage(true)}
            >
              {busy ? '处理中…' : '预检（零写盘）'}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !precheck || !precheck.valid || precheckStale || parseBlocked}
              onClick={() => void runStage(false)}
            >
              确认落盘
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
