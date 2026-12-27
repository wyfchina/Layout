import { useMemo } from 'react';

import type { ContractIssue, Layout2D } from '../api/types';
import {
  MAX_CANDIDATE_CORRIDORS,
  TRANSPORT_MODE_OPTIONS,
  canAddCorridor,
  corridorIssuesById,
  corridorNodeOptions,
  emptyCorridorDraft,
  mapCorridorIssues,
  validateCorridorDraft,
  type CorridorDraft,
  type CorridorEndpointMode,
  type CorridorNodeOption,
} from '../utils/stage5b';

export interface CorridorConfigEditorProps {
  layout: Layout2D | null;
  drafts: CorridorDraft[];
  onChange: (next: CorridorDraft[]) => void;
  /** #46 同步 422 CORRIDOR_VALIDATION_FAILED 的 issues（原始结构，按 path 精确绑定回走廊行） */
  issues?: ContractIssue[];
  /** 提交尝试后展示前端字段校验提示（纯字段合法性；几何与契约校验一律交给后端） */
  showValidation?: boolean;
  isEngineering: boolean;
  disabled?: boolean;
}

interface EndpointFieldsProps {
  side: 'from' | 'to';
  sideLabel: string;
  corridorId: string;
  draft: CorridorDraft;
  nodeOptions: CorridorNodeOption[];
  disabled: boolean;
  onPatch: (patch: Partial<CorridorDraft>) => void;
}

/** 走廊端点：复用既有通道节点（下拉显示中文节点名称）或新建坐标点（X/Y + 可选自定义中文标签） */
function EndpointFields({
  side,
  sideLabel,
  corridorId,
  draft,
  nodeOptions,
  disabled,
  onPatch,
}: EndpointFieldsProps) {
  const mode = side === 'from' ? draft.fromMode : draft.toMode;
  const nodeId = side === 'from' ? draft.fromNodeId : draft.toNodeId;
  const xText = side === 'from' ? draft.fromX : draft.toX;
  const yText = side === 'from' ? draft.fromY : draft.toY;
  const labelText = side === 'from' ? draft.fromLabel : draft.toLabel;
  const idBase = `corridor-${corridorId}-${side}`;
  const setMode = (next: CorridorEndpointMode) =>
    onPatch(side === 'from' ? { fromMode: next } : { toMode: next });
  const patchSide = (patch: Partial<CorridorDraft>) => onPatch(patch);

  return (
    <div className="corridor-endpoint">
      <div className="corridor-endpoint-title">{sideLabel}</div>
      <div className="chip-row">
        <button
          type="button"
          className={`chip${mode === 'node' ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => setMode('node')}
        >
          复用既有通道节点
        </button>
        <button
          type="button"
          className={`chip${mode === 'point' ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => setMode('point')}
        >
          新建坐标点
        </button>
      </div>
      {mode === 'node' ? (
        <div className="field">
          <label htmlFor={`${idBase}-node`}>既有通道节点</label>
          <select
            id={`${idBase}-node`}
            value={nodeId}
            disabled={disabled}
            onChange={(event) =>
              patchSide(
                side === 'from'
                  ? { fromNodeId: event.target.value }
                  : { toNodeId: event.target.value },
              )
            }
          >
            <option value="">请选择…</option>
            {nodeOptions.map((option) => (
              <option key={option.nodeId} value={option.nodeId}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      ) : (
        <div className="form-row">
          <div className="field">
            <label htmlFor={`${idBase}-x`}>X 坐标（m）</label>
            <input
              id={`${idBase}-x`}
              type="number"
              step={0.5}
              value={xText}
              disabled={disabled}
              onChange={(event) =>
                patchSide(side === 'from' ? { fromX: event.target.value } : { toX: event.target.value })
              }
            />
          </div>
          <div className="field">
            <label htmlFor={`${idBase}-y`}>Y 坐标（m）</label>
            <input
              id={`${idBase}-y`}
              type="number"
              step={0.5}
              value={yText}
              disabled={disabled}
              onChange={(event) =>
                patchSide(side === 'from' ? { fromY: event.target.value } : { toY: event.target.value })
              }
            />
          </div>
          <div className="field" style={{ gridColumn: '1 / -1' }}>
            <label htmlFor={`${idBase}-label`}>自定义中文标签（可选）</label>
            <input
              id={`${idBase}-label`}
              type="text"
              value={labelText}
              disabled={disabled}
              placeholder="例如：中央窄门"
              onChange={(event) =>
                patchSide(
                  side === 'from'
                    ? { fromLabel: event.target.value }
                    : { toLabel: event.target.value },
                )
              }
            />
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 阶段 5B-2：备选走廊编辑器（上限 5 条）。
 * 表单只做字段合法性校验；几何与契约校验一律由 #46 后端同步 422 裁决，
 * 业务视角只展示纯中文原因，不直出 obs-* / corridorId / 英文枚举。
 */
export function CorridorConfigEditor({
  layout,
  drafts,
  onChange,
  issues,
  showValidation = false,
  isEngineering,
  disabled = false,
}: CorridorConfigEditorProps) {
  const nodeOptions = useMemo(() => corridorNodeOptions(layout), [layout]);
  const grouped = useMemo(() => corridorIssuesById(mapCorridorIssues(issues)), [issues]);
  const globalIssues = grouped.get('') ?? [];
  const canAdd = canAddCorridor(drafts.length);

  const patch = (index: number, next: Partial<CorridorDraft>) => {
    onChange(drafts.map((item, position) => (position === index ? { ...item, ...next } : item)));
  };
  const remove = (index: number) => {
    onChange(drafts.filter((_, position) => position !== index));
  };
  const add = () => {
    onChange([...drafts, emptyCorridorDraft(drafts.map((item) => item.corridorId))]);
  };
  const toggleMode = (index: number, draft: CorridorDraft, value: string) => {
    const nextModes = draft.allowedModes.includes(value)
      ? draft.allowedModes.filter((item) => item !== value)
      : [...draft.allowedModes, value];
    patch(index, { allowedModes: nextModes });
  };

  return (
    <div>
      {globalIssues.length > 0 ? (
        <div className="rule-card warning">
          <div className="rule-card-head">
            <span>备选走廊校验未通过</span>
            <span className="mini-pill pill-bad">需修正</span>
          </div>
          <ul className="evidence-list">
            {globalIssues.map((issue, index) => (
              <li key={index}>{isEngineering ? issue.engineeringText : issue.businessText}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {drafts.length === 0 ? (
        <p className="page-note">
          未配置备选走廊：本次扫描只在既有通道与可选搬迁预算内寻优；如需评估新建通道，请新增备选走廊。
        </p>
      ) : null}

      {drafts.map((draft, index) => {
        const rowIssues = grouped.get(draft.corridorId) ?? [];
        const fieldIssues = showValidation ? validateCorridorDraft(draft) : [];
        const invalid = rowIssues.length > 0 || fieldIssues.length > 0;
        return (
          <div
            className={`corridor-card${invalid ? ' invalid' : ''}`}
            key={draft.corridorId}
            data-corridor-index={index + 1}
          >
            <div className="corridor-card-head">
              <span className="corridor-card-title">{`备选走廊 ${index + 1}`}</span>
              {isEngineering ? (
                <span className="mono corridor-card-id">{draft.corridorId}</span>
              ) : null}
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                disabled={disabled}
                onClick={() => remove(index)}
              >
                删除
              </button>
            </div>

            <div className="form-row">
              <div className="field">
                <label htmlFor={`corridor-${draft.corridorId}-label`}>中文名称</label>
                <input
                  id={`corridor-${draft.corridorId}-label`}
                  type="text"
                  value={draft.label}
                  disabled={disabled}
                  placeholder="例如：中央窄门重载旁路"
                  onChange={(event) => patch(index, { label: event.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor={`corridor-${draft.corridorId}-cost`}>建设费用（元）</label>
                <input
                  id={`corridor-${draft.corridorId}-cost`}
                  type="number"
                  min={0}
                  step={1000}
                  value={draft.constructionCost}
                  disabled={disabled}
                  onChange={(event) => patch(index, { constructionCost: event.target.value })}
                />
              </div>
            </div>

            <EndpointFields
              side="from"
              sideLabel="起点"
              corridorId={draft.corridorId}
              draft={draft}
              nodeOptions={nodeOptions}
              disabled={disabled}
              onPatch={(next) => patch(index, next)}
            />
            <EndpointFields
              side="to"
              sideLabel="终点"
              corridorId={draft.corridorId}
              draft={draft}
              nodeOptions={nodeOptions}
              disabled={disabled}
              onPatch={(next) => patch(index, next)}
            />

            <div className="form-row" style={{ marginTop: 8 }}>
              <div className="field">
                <label htmlFor={`corridor-${draft.corridorId}-width`}>宽度（m）</label>
                <input
                  id={`corridor-${draft.corridorId}-width`}
                  type="number"
                  min={0.1}
                  step={0.1}
                  value={draft.widthM}
                  disabled={disabled}
                  onChange={(event) => patch(index, { widthM: event.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor={`corridor-${draft.corridorId}-height`}>限高（m，可选）</label>
                <input
                  id={`corridor-${draft.corridorId}-height`}
                  type="number"
                  min={0.1}
                  step={0.1}
                  value={draft.heightLimitM}
                  disabled={disabled}
                  placeholder="留空表示不限高"
                  onChange={(event) => patch(index, { heightLimitM: event.target.value })}
                />
              </div>
            </div>

            <div className="chip-row">
              <button
                type="button"
                className={`chip${draft.oneWay ? '' : ' active'}`}
                disabled={disabled}
                onClick={() => patch(index, { oneWay: false })}
              >
                双向通行
              </button>
              <button
                type="button"
                className={`chip${draft.oneWay ? ' active' : ''}`}
                disabled={disabled}
                onClick={() => patch(index, { oneWay: true })}
              >
                单向通行
              </button>
            </div>

            <div className="corridor-modes">
              <div className="corridor-modes-label">允许通行方式（至少 1 项）</div>
              <div className="chip-row">
                {TRANSPORT_MODE_OPTIONS.map((option) => (
                  <label className="rot-check" key={option.value}>
                    <input
                      type="checkbox"
                      checked={draft.allowedModes.includes(option.value)}
                      disabled={disabled}
                      onChange={() => toggleMode(index, draft, option.value)}
                    />
                    {option.label}
                  </label>
                ))}
              </div>
            </div>

            {rowIssues.length > 0 ? (
              <ul className="evidence-list corridor-issues">
                {rowIssues.map((issue, position) => (
                  <li key={`backend-${position}`}>
                    {isEngineering ? issue.engineeringText : issue.businessText}
                  </li>
                ))}
              </ul>
            ) : null}
            {fieldIssues.length > 0 ? (
              <ul className="evidence-list corridor-issues">
                {fieldIssues.map((issue, position) => (
                  <li key={`field-${position}`}>{issue.message}</li>
                ))}
              </ul>
            ) : null}
          </div>
        );
      })}

      <div className="finding-foot">
        <button
          type="button"
          className="btn btn-sm"
          disabled={disabled || !canAdd}
          onClick={add}
        >
          新增备选走廊
        </button>
        <span className="page-note">
          {`已配置 ${drafts.length} / ${MAX_CANDIDATE_CORRIDORS} 条`}
          {canAdd ? '' : `（已达上限 ${MAX_CANDIDATE_CORRIDORS} 条）`}
        </span>
      </div>
    </div>
  );
}
