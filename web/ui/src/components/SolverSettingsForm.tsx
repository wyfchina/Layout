import { useEffect, useMemo, useState } from 'react';

import type { IdentityRef, SolverOptView } from '../api/types';
import { findRole, useWorkbench } from '../store/useWorkbench';
import { capabilityLabel, objectiveWeightLabel, slotBusinessLabel, solverMethodLabel } from '../utils/labels';
import { AutoSlotDialog } from './AutoSlotDialog';

const ROTATION_OPTIONS = [0, 90, 180, 270];
const WEIGHT_KEYS = ['tvdActual', 'handlingHours', 'crossings', 'relocationPenalty'];

export interface SolverSettingsFormProps {
  /** 当前生效的求解视图（只读情景下仅展示，草稿态可编辑） */
  view: SolverOptView;
  sourceLabel: string;
  isReadOnly: boolean;
  busy: boolean;
  error: string | null;
  onSave: (view: SolverOptView) => void;
  onCloneRequest: () => void;
}

function toNumber(text: string, fallback: number): number {
  if (text.trim() === '') return fallback;
  const parsed = Number(text);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function cloneView(view: SolverOptView): SolverOptView {
  return {
    viewDomain: view.viewDomain,
    schemaVersion: view.schemaVersion,
    solverMethod: view.solverMethod,
    timeLimitSec: view.timeLimitSec,
    topN: view.topN,
    movableRoles: view.movableRoles.map((item) => ({
      targetRef: { ...item.targetRef },
      relocationPenalty: item.relocationPenalty,
    })),
    candidateSlots: view.candidateSlots.map((slot) => ({
      slotId: slot.slotId,
      x: slot.x,
      y: slot.y,
      maxWidthM: slot.maxWidthM,
      maxLengthM: slot.maxLengthM,
      allowedCapabilities: [...slot.allowedCapabilities],
    })),
    allowedRotationsDeg: [...view.allowedRotationsDeg],
    objectiveWeights: { ...view.objectiveWeights },
  };
}

function validate(view: SolverOptView): string | null {
  if (!Number.isInteger(view.timeLimitSec) || view.timeLimitSec < 1 || view.timeLimitSec > 3600) {
    return '求解限时须为 1–3600 秒的整数。';
  }
  if (!Number.isInteger(view.topN) || view.topN < 1 || view.topN > 20) {
    return '输出方案数须为 1–20 的整数。';
  }
  if (view.allowedRotationsDeg.length === 0) {
    return '至少保留一个允许旋转角。';
  }
  if (view.movableRoles.length === 0) {
    return '至少保留一个可移动工位，否则寻优无可移动对象。';
  }
  if (view.movableRoles.some((item) => !(item.relocationPenalty >= 0))) {
    return '搬迁惩罚不能为负数。';
  }
  for (const key of WEIGHT_KEYS) {
    const weight = view.objectiveWeights[key];
    if (typeof weight !== 'number' || !Number.isFinite(weight) || weight < 0) {
      return `目标权重「${objectiveWeightLabel(key)}」不能为负数。`;
    }
  }
  const slotIds = view.candidateSlots.map((slot) => slot.slotId);
  if (slotIds.some((id) => !id.trim())) return '候选槽位编号不能为空。';
  if (new Set(slotIds).size !== slotIds.length) return '候选槽位编号不能重复。';
  if (view.candidateSlots.some((slot) => !(slot.maxWidthM > 0) || !(slot.maxLengthM > 0))) {
    return '候选槽位的最大宽 / 最大长必须大于 0。';
  }
  return null;
}

export function SolverSettingsForm({
  view,
  sourceLabel,
  isReadOnly,
  busy,
  error,
  onSave,
  onCloneRequest,
}: SolverSettingsFormProps) {
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const layout = useWorkbench((s) => s.layout);
  /** 阶段 4A-2：业务视角隐藏 slot-* 内部编号，改用中文序号标签；工程视角显示原始 slotId */
  const viewMode = useWorkbench((s) => s.viewMode);
  /** 阶段 5B-2：情景是否只读决定采样是否附带内存平面；表单是否只读决定应用方式 */
  const scenarioIsReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const solverOptOverride = useWorkbench((s) => s.solverOptOverride);
  const solverOptOverrideNote = useWorkbench((s) => s.solverOptOverrideNote);
  const setSolverOptOverride = useWorkbench((s) => s.setSolverOptOverride);

  const [draft, setDraft] = useState<SolverOptView>(() => cloneView(view));
  const [localError, setLocalError] = useState<string | null>(null);
  const [addRoleId, setAddRoleId] = useState('');
  const [autoOpen, setAutoOpen] = useState(false);

  useEffect(() => {
    setDraft(cloneView(view));
    setLocalError(null);
  }, [view]);

  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(view), [draft, view]);

  const movableIds = useMemo(
    () => new Set(draft.movableRoles.map((item) => item.targetRef.id)),
    [draft.movableRoles],
  );

  /** 可加入可移动清单的工位：取画布布局里的 targetRef（含 kind / revision，保证契约可校验） */
  const addableRoles = useMemo(() => {
    const seen = new Map<string, IdentityRef>();
    for (const placement of layout?.placements ?? []) {
      const id = placement.targetRef.id;
      if (movableIds.has(id) || seen.has(id)) continue;
      seen.set(id, placement.targetRef);
    }
    return Array.from(seen.entries()).map(([id, targetRef]) => ({ id, targetRef }));
  }, [layout, movableIds]);

  const update = (mutator: (next: SolverOptView) => void) => {
    setDraft((prev) => {
      const next = cloneView(prev);
      mutator(next);
      return next;
    });
    setLocalError(null);
  };

  const handleSave = () => {
    const message = validate(draft);
    if (message) {
      setLocalError(message);
      return;
    }
    setLocalError(null);
    onSave(draft);
  };

  const message = localError ?? error;

  /** 阶段 5B-2：自动候选槽位应用（草稿 → 写入本页草稿；只读 → 装配本次运行内存覆写） */
  const handleAutoApply = (next: SolverOptView, slotCount: number) => {
    if (isReadOnly) {
      setSolverOptOverride(next, `自动候选槽位 ${slotCount} 个`);
      return;
    }
    setDraft(next);
    setLocalError(null);
  };

  return (
    <>
      <div className="panel-card">
        <h3>求解设置</h3>
        <p className="panel-lead">{sourceLabel}</p>
        {isReadOnly ? (
          <div className="rule-card warning">
            <div className="rule-card-head">
              <span>当前情景只读，求解设置不可编辑</span>
              <span className="mini-pill pill-warn">只读</span>
            </div>
            <div className="tri-part">
              <div className="k">如何编辑</div>
              <div className="v">
                克隆为草稿后即可编辑可移动工位、候选槽位、允许旋转角、目标权重与求解限时，并保存到该草稿。
              </div>
            </div>
            <div className="finding-foot">
              <button type="button" className="btn btn-sm" onClick={onCloneRequest}>
                克隆为草稿后编辑
              </button>
            </div>
          </div>
        ) : (
          <div className="inline-form">
            <div className="field">
              <label htmlFor="solver-time-limit">求解限时（秒）</label>
              <input
                id="solver-time-limit"
                type="number"
                min={1}
                max={3600}
                step={1}
                value={draft.timeLimitSec}
                onChange={(event) =>
                  update((next) => {
                    next.timeLimitSec = Math.round(toNumber(event.target.value, next.timeLimitSec));
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="solver-top-n">输出方案数</label>
              <input
                id="solver-top-n"
                type="number"
                min={1}
                max={20}
                step={1}
                value={draft.topN}
                onChange={(event) =>
                  update((next) => {
                    next.topN = Math.round(toNumber(event.target.value, next.topN));
                  })
                }
              />
            </div>
            <div className="field">
              <label>求解方法</label>
              <input type="text" value={solverMethodLabel(draft.solverMethod)} disabled />
            </div>
            <div className="field">
              <label>允许旋转角</label>
              <div>
                {ROTATION_OPTIONS.map((deg) => (
                  <label key={deg} className="rot-check">
                    <input
                      type="checkbox"
                      checked={draft.allowedRotationsDeg.includes(deg)}
                      onChange={(event) =>
                        update((next) => {
                          const set = new Set(next.allowedRotationsDeg);
                          if (event.target.checked) set.add(deg);
                          else set.delete(deg);
                          next.allowedRotationsDeg = Array.from(set).sort((a, b) => a - b);
                        })
                      }
                    />
                    {deg}°
                  </label>
                ))}
              </div>
            </div>
          </div>
        )}
        {isReadOnly ? (
          <div className="stat-mini-grid">
            <div className="stat-mini">
              <div className="l">求解方法</div>
              <div className="v" style={{ fontSize: 13 }}>
                {solverMethodLabel(view.solverMethod)}
              </div>
            </div>
            <div className="stat-mini">
              <div className="l">求解限时</div>
              <div className="v num">{`${view.timeLimitSec} 秒`}</div>
            </div>
            <div className="stat-mini">
              <div className="l">输出方案数</div>
              <div className="v num">{`${view.topN} 个`}</div>
            </div>
            <div className="stat-mini">
              <div className="l">允许旋转角</div>
              <div className="v num">
                {view.allowedRotationsDeg.map((deg) => `${deg}°`).join(' / ') || '—'}
              </div>
            </div>
          </div>
        ) : null}
      </div>

      {/* 目标权重（2 列）与可移动工位（2–3 列）：两块窄面板左右并排，窄屏折回单列 */}
      <div className="panel-grid-2">
      <div className="panel-card">
        <h3>目标权重</h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>目标项</th>
              <th className="r">权重</th>
            </tr>
          </thead>
          <tbody>
            {WEIGHT_KEYS.map((key) => (
              <tr key={key}>
                <td>{objectiveWeightLabel(key)}</td>
                <td className="r">
                  {isReadOnly ? (
                    <span className="num">{draft.objectiveWeights[key] ?? '—'}</span>
                  ) : (
                    <input
                      type="number"
                      className="cell-input"
                      min={0}
                      step={0.1}
                      aria-label={`${objectiveWeightLabel(key)}权重`}
                      value={draft.objectiveWeights[key] ?? 0}
                      onChange={(event) =>
                        update((next) => {
                          next.objectiveWeights[key] = toNumber(
                            event.target.value,
                            next.objectiveWeights[key] ?? 0,
                          );
                        })
                      }
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel-card">
        <h3>可移动工位</h3>
        <p className="panel-lead">寻优只移动下列工位；其余工位与通道图保持不动。</p>
        <table className="data-table">
          <thead>
            <tr>
              <th>工位</th>
              <th className="r">搬迁惩罚</th>
              {isReadOnly ? null : <th className="r">操作</th>}
            </tr>
          </thead>
          <tbody>
            {draft.movableRoles.map((item, index) => (
              <tr key={item.targetRef.id}>
                <td>{findRole(caseDetail, item.targetRef.id)?.displayName ?? item.targetRef.id}</td>
                <td className="r">
                  {isReadOnly ? (
                    <span className="num">{item.relocationPenalty}</span>
                  ) : (
                    <input
                      type="number"
                      className="cell-input"
                      min={0}
                      step={0.5}
                      aria-label={`${findRole(caseDetail, item.targetRef.id)?.displayName ?? item.targetRef.id}搬迁惩罚`}
                      value={item.relocationPenalty}
                      onChange={(event) =>
                        update((next) => {
                          next.movableRoles[index].relocationPenalty = toNumber(
                            event.target.value,
                            next.movableRoles[index].relocationPenalty,
                          );
                        })
                      }
                    />
                  )}
                </td>
                {isReadOnly ? null : (
                  <td className="r">
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() =>
                        update((next) => {
                          next.movableRoles = next.movableRoles.filter((_, i) => i !== index);
                        })
                      }
                    >
                      移出
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {isReadOnly || addableRoles.length === 0 ? null : (
          <div className="inline-form" style={{ marginTop: 10 }}>
            <div className="field">
              <label htmlFor="solver-add-role">加入可移动工位</label>
              <select
                id="solver-add-role"
                value={addRoleId}
                onChange={(event) => setAddRoleId(event.target.value)}
              >
                <option value="">请选择工位</option>
                {addableRoles.map((item) => (
                  <option key={item.id} value={item.id}>
                    {findRole(caseDetail, item.id)?.displayName ?? item.id}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              className="btn btn-sm"
              disabled={!addRoleId}
              onClick={() => {
                const picked = addableRoles.find((item) => item.id === addRoleId);
                if (!picked) return;
                update((next) => {
                  next.movableRoles.push({ targetRef: { ...picked.targetRef }, relocationPenalty: 0 });
                });
                setAddRoleId('');
              }}
            >
              加入可移动清单
            </button>
          </div>
        )}
      </div>
      </div>

      <div className="panel-card">
        <h3>候选槽位</h3>
        <p className="panel-lead">
          槽位为工位可落位的候选中心点与最大轮廓；允许能力留空表示不限制。
        </p>
        <div className="finding-foot">
          <button type="button" className="btn btn-sm" onClick={() => setAutoOpen(true)}>
            自动生成候选槽位…
          </button>
          <span className="page-note">
            {isReadOnly
              ? '只读情景：采样结果仅用于本次寻优（内存覆写），不写入情景'
              : '采样结果填入下方草稿，点击「保存求解设置」后落盘'}
          </span>
        </div>
        <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>{viewMode === 'engineering' ? '槽位编号' : '候选槽位'}</th>
              <th className="r">中心 X m</th>
              <th className="r">中心 Y m</th>
              <th className="r">最大宽 m</th>
              <th className="r">最大长 m</th>
              <th>允许能力</th>
              {isReadOnly ? null : <th className="r">操作</th>}
            </tr>
          </thead>
          <tbody>
            {draft.candidateSlots.map((slot, index) => {
              const slotLabel =
                viewMode === 'engineering' ? slot.slotId : slotBusinessLabel(index);
              return (
              <tr key={slot.slotId}>
                <td>
                  {viewMode === 'engineering' ? (
                    <span className="mono">{slot.slotId}</span>
                  ) : (
                    <span>{slotLabel}</span>
                  )}
                </td>
                {(['x', 'y', 'maxWidthM', 'maxLengthM'] as const).map((field) => (
                  <td className="r" key={field}>
                    {isReadOnly ? (
                      <span className="num">{slot[field]}</span>
                    ) : (
                      <input
                        type="number"
                        className="cell-input"
                        step={0.1}
                        aria-label={`${slotLabel} ${field}`}
                        value={slot[field]}
                        onChange={(event) =>
                          update((next) => {
                            next.candidateSlots[index][field] = toNumber(
                              event.target.value,
                              next.candidateSlots[index][field],
                            );
                          })
                        }
                      />
                    )}
                  </td>
                ))}
                <td>
                  {isReadOnly ? (
                    slot.allowedCapabilities.map(capabilityLabel).join('、') || '—'
                  ) : (
                    <input
                      type="text"
                      className="cell-input wide"
                      aria-label={`${slotLabel} 允许能力`}
                      value={slot.allowedCapabilities.join(', ')}
                      placeholder="留空表示不限制"
                      onChange={(event) =>
                        update((next) => {
                          next.candidateSlots[index].allowedCapabilities = event.target.value
                            .split(/[,，\s]+/)
                            .map((item) => item.trim())
                            .filter(Boolean);
                        })
                      }
                    />
                  )}
                </td>
                {isReadOnly ? null : (
                  <td className="r">
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() =>
                        update((next) => {
                          next.candidateSlots = next.candidateSlots.filter((_, i) => i !== index);
                        })
                      }
                    >
                      删除
                    </button>
                  </td>
                )}
              </tr>
              );
            })}
          </tbody>
        </table>
        </div>
        {isReadOnly ? null : (
          <div className="finding-foot">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() =>
                update((next) => {
                  const existing = new Set(next.candidateSlots.map((slot) => slot.slotId));
                  let index = 1;
                  let slotId = 'slot-draft-01';
                  while (existing.has(slotId)) {
                    index += 1;
                    slotId = `slot-draft-${String(index).padStart(2, '0')}`;
                  }
                  const anchor = next.candidateSlots[next.candidateSlots.length - 1];
                  next.candidateSlots.push({
                    slotId,
                    x: anchor ? anchor.x + 2 : 0,
                    y: anchor ? anchor.y : 0,
                    maxWidthM: anchor ? anchor.maxWidthM : 3,
                    maxLengthM: anchor ? anchor.maxLengthM : 3,
                    allowedCapabilities: [],
                  });
                })
              }
            >
              新增候选槽位
            </button>
          </div>
        )}
      </div>

      {isReadOnly ? null : (
        <div className="panel-card">
          <div className="inline-form" style={{ marginBottom: 0 }}>
            <button type="button" className="btn btn-primary" disabled={busy || !dirty} onClick={handleSave}>
              {busy ? '保存中…' : '保存求解设置'}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy || !dirty}
              onClick={() => {
                setDraft(cloneView(view));
                setLocalError(null);
              }}
            >
              放弃修改
            </button>
            <span className="page-note">
              {dirty ? '有未保存的修改' : '与已保存的求解视图一致'}
            </span>
          </div>
          {message ? (
            <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{message}</div>
          ) : null}
        </div>
      )}
      {isReadOnly && message ? (
        <p className="page-note" style={{ color: 'var(--color-bad)' }}>
          {message}
        </p>
      ) : null}

      {solverOptOverride ? (
        <div className="panel-card">
          <div className="inline-form" style={{ marginBottom: 0 }}>
            <span className="mini-pill pill-warn">仅本次运行生效</span>
            <span className="page-note">
              {`本次寻优将使用内存覆写（${solverOptOverrideNote ?? '自动候选槽位'}），不写入当前情景。`}
            </span>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setSolverOptOverride(null)}
            >
              清除本次运行覆写
            </button>
          </div>
        </div>
      ) : null}

      <AutoSlotDialog
        open={autoOpen}
        onOpenChange={setAutoOpen}
        applyMode={isReadOnly ? 'run' : 'draft'}
        useLayoutDraft={!scenarioIsReadOnly && Boolean(layout)}
        template={draft}
        onApply={handleAutoApply}
      />
    </>
  );
}
