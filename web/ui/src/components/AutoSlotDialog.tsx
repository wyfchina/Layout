/**
 * 阶段 5B-2 支柱一：自动候选槽位弹窗（#44）。
 *
 * - 可移动工位多选（锁定工位排除并标注「已锁定，不可选」）；
 * - 采样策略 / 步长 / 通道安全包络 / 最小间距 / 槽位上限 / 允许旋转角 / 端口接入走廊开关；
 * - 「开始采样」调 #44（纯内存零写盘；草稿态附带内存平面 layout2dDraft）；
 * - 结果为纯中文汇总（总槽位 = 原位 + 自动、7 类排除原因计数、中文告警）；
 * - 双态应用：草稿 → 填入求解设置草稿；只读基准 → 装配为本次运行内存覆写（仅本次运行生效）。
 *
 * 严格零前端估算：槽位与统计全部来自后端回执，本组件只做表单校验与展示。
 */

import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { GenerateSlotsResponse, SolverOptView } from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { businessWarningText, slotBusinessLabel, type WarningTextContext } from '../utils/labels';
import {
  buildGenerateSlotsRequest,
  buildSolverOptWithSlots,
  defaultAutoSlotParams,
  excludedReasonRows,
  excludedReasonTotal,
  missingTargetRefIds,
  roleDisplayName,
  ROTATION_OPTIONS,
  slotCountText,
  SLOT_STRATEGY_OPTIONS,
  validateAutoSlotParams,
  AUTO_SLOT_LIMITS,
  type AutoSlotParams,
} from '../utils/stage5b';

export interface AutoSlotDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * 应用方式：
   * - 'draft'：写入求解设置草稿（由 SolverSettingsForm 提供，仍需用户点击保存落盘）；
   * - 'run'：装配为本次运行内存覆写（仅本次运行生效，不写入情景）。
   */
  applyMode: 'draft' | 'run';
  /** 是否附带内存平面 layout2dDraft（仅情景可写且已有内存平面时为 true） */
  useLayoutDraft: boolean;
  /** 既有求解视图：沿用 solverMethod / 限时 / 输出方案数 / 目标权重 / 搬迁惩罚 */
  template: SolverOptView | null;
  /** 应用回调（由调用方写入草稿或本次运行覆写） */
  onApply: (view: SolverOptView, slotCount: number) => void;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const first = error.issues[0];
    return first ? `${error.message}（${first.message}）` : error.message;
  }
  return error instanceof Error ? error.message : String(error);
}

export function AutoSlotDialog({
  open,
  onOpenChange,
  applyMode,
  useLayoutDraft,
  template,
  onApply,
}: AutoSlotDialogProps) {
  const caseId = useWorkbench((s) => s.caseId);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const viewMode = useWorkbench((s) => s.viewMode);
  const pushToast = useWorkbench((s) => s.pushToast);

  const isEngineering = viewMode === 'engineering';
  const anchors = caseDetail?.anchors ?? null;

  const [params, setParams] = useState<AutoSlotParams>(() => defaultAutoSlotParams());
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<GenerateSlotsResponse | null>(null);

  /** 可移动工位候选：取当前平面摆放；锁定工位不可选 */
  const roleOptions = useMemo(() => {
    const seen = new Map<string, { id: string; name: string; locked: boolean }>();
    for (const placement of layout?.placements ?? []) {
      const id = placement.targetRef.id;
      if (seen.has(id)) continue;
      seen.set(id, {
        id,
        name: roleDisplayName(anchors, id),
        locked: placement.isLocked === true,
      });
    }
    return Array.from(seen.values());
  }, [layout, anchors]);

  useEffect(() => {
    if (!open) return;
    setParams(defaultAutoSlotParams());
    setSelectedIds(roleOptions.filter((item) => !item.locked).map((item) => item.id));
    setBusy(false);
    setError(null);
    setResult(null);
  }, [open, roleOptions]);

  const reasonRows = useMemo(() => excludedReasonRows(result?.excludedReasons), [result]);
  const reasonTotal = useMemo(() => excludedReasonTotal(reasonRows), [reasonRows]);

  /** 业务视角提示脱敏上下文：工位 / 槽位 / 设备 / 流线中文名（工程视角不脱敏） */
  const warnCtx = useMemo<WarningTextContext>(
    () => ({
      roleNameById: Object.fromEntries(
        (anchors?.manufacturingRoles ?? []).map((item) => [item.id, item.displayName]),
      ),
      slotLabelById: Object.fromEntries(
        (result?.candidateSlots ?? []).map((slot, index) => [slot.slotId, slotBusinessLabel(index)]),
      ),
      equipmentNameById: Object.fromEntries(
        (anchors?.handlingEquipmentProfiles ?? []).map((item) => [item.id, item.displayName]),
      ),
      flows: (anchors?.materialFlowSpecs ?? []).map((item) => ({
        flowId: item.id,
        displayName: item.displayName,
      })),
    }),
    [anchors, result],
  );

  const toggleId = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  };

  const handleSample = async () => {
    if (!caseId || !scenarioId) return;
    const message = validateAutoSlotParams(params);
    if (message) {
      setError(message);
      return;
    }
    if (selectedIds.length === 0) {
      setError('请至少选择 1 个可移动工位');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // 情景可写且有内存平面时传 layout2dDraft；只读基准按后端已保存平面采样
      const body = buildGenerateSlotsRequest(params, selectedIds, useLayoutDraft ? layout : null);
      setResult(await api.generateSlots(caseId, scenarioId, body));
    } catch (next) {
      setResult(null);
      setError(errorText(next));
    } finally {
      setBusy(false);
    }
  };

  const handleApply = () => {
    if (!result) return;
    const input = {
      candidateSlots: result.candidateSlots,
      movableRoleIds: selectedIds,
      anchors,
      layout,
      template,
      allowedRotationsDeg: params.allowedRotationsDeg,
    };
    const missing = missingTargetRefIds(input);
    if (missing.length > 0) {
      setError(
        `以下工位缺少主锚点引用，无法装配求解设置：${missing
          .map((id) => roleDisplayName(anchors, id))
          .join('、')}`,
      );
      return;
    }
    const view = buildSolverOptWithSlots(input);
    const count = result.candidateSlots.length;
    onApply(view, count);
    if (applyMode === 'run') {
      pushToast(`已装配 ${count} 个候选槽位用于本次寻优（仅内存，不写入情景）`, 'ok');
    } else {
      pushToast(`已填入 ${count} 个候选槽位，请点击保存落盘`, 'ok');
    }
    onOpenChange(false);
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>自动生成候选槽位</h3>
            </Dialog.Title>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => onOpenChange(false)}>
              关闭
            </button>
          </div>

          <div className="modal-body">
            <p className="panel-lead">
              采样在内存中完成，不写盘、不改动当前情景；槽位为工位可落位的候选中心点与最大轮廓。
            </p>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>可移动工位（多选）</label>
              <div className="table-scroll" style={{ maxHeight: 180 }}>
                {roleOptions.length === 0 ? (
                  <p className="page-note">当前平面没有可移动工位。</p>
                ) : (
                  roleOptions.map((item) => (
                    <label key={item.id} className="rot-check">
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(item.id)}
                        disabled={item.locked}
                        onChange={() => toggleId(item.id)}
                      />
                      {item.name}
                      {item.locked ? <span className="page-note">（已锁定，不可选）</span> : null}
                      {isEngineering ? <span className="mono">{item.id}</span> : null}
                    </label>
                  ))
                )}
              </div>
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>采样策略（可多选）</label>
              <div>
                {SLOT_STRATEGY_OPTIONS.map((option) => (
                  <label key={option.value} className="rot-check" title={option.hint}>
                    <input
                      type="checkbox"
                      checked={params.strategies.includes(option.value)}
                      onChange={(event) =>
                        setParams((prev) => ({
                          ...prev,
                          strategies: event.target.checked
                            ? [...prev.strategies, option.value]
                            : prev.strategies.filter((item) => item !== option.value),
                        }))
                      }
                    />
                    {option.label}
                  </label>
                ))}
              </div>
            </div>

            <div className="inline-form">
              <div className="field">
                <label htmlFor="autoslot-step">采样步长（m）</label>
                <input
                  id="autoslot-step"
                  type="number"
                  min={AUTO_SLOT_LIMITS.stepM.min}
                  max={AUTO_SLOT_LIMITS.stepM.max}
                  step={0.1}
                  value={params.stepM}
                  onChange={(event) =>
                    setParams((prev) => ({ ...prev, stepM: Number(event.target.value) }))
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="autoslot-clearance">通道安全包络（m）</label>
                <input
                  id="autoslot-clearance"
                  type="number"
                  min={AUTO_SLOT_LIMITS.aisleClearanceM.min}
                  max={AUTO_SLOT_LIMITS.aisleClearanceM.max}
                  step={0.1}
                  value={params.aisleClearanceM}
                  onChange={(event) =>
                    setParams((prev) => ({ ...prev, aisleClearanceM: Number(event.target.value) }))
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="autoslot-spacing">槽位最小间距（m）</label>
                <input
                  id="autoslot-spacing"
                  type="number"
                  min={AUTO_SLOT_LIMITS.minSlotSpacingM.min}
                  max={AUTO_SLOT_LIMITS.minSlotSpacingM.max}
                  step={0.1}
                  value={params.minSlotSpacingM}
                  onChange={(event) =>
                    setParams((prev) => ({ ...prev, minSlotSpacingM: Number(event.target.value) }))
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="autoslot-max">槽位上限（个）</label>
                <input
                  id="autoslot-max"
                  type="number"
                  min={AUTO_SLOT_LIMITS.maxSlots.min}
                  max={AUTO_SLOT_LIMITS.maxSlots.max}
                  step={1}
                  value={params.maxSlots}
                  onChange={(event) =>
                    setParams((prev) => ({ ...prev, maxSlots: Number(event.target.value) }))
                  }
                />
              </div>
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>允许旋转角</label>
              <div>
                {ROTATION_OPTIONS.map((deg) => (
                  <label key={deg} className="rot-check">
                    <input
                      type="checkbox"
                      checked={params.allowedRotationsDeg.includes(deg)}
                      onChange={(event) =>
                        setParams((prev) => ({
                          ...prev,
                          allowedRotationsDeg: event.target.checked
                            ? [...prev.allowedRotationsDeg, deg].sort((a, b) => a - b)
                            : prev.allowedRotationsDeg.filter((item) => item !== deg),
                        }))
                      }
                    />
                    {deg}°
                  </label>
                ))}
              </div>
            </div>

            <label className="rot-check" style={{ marginBottom: 10 }}>
              <input
                type="checkbox"
                checked={params.requireAisleAccess}
                onChange={(event) =>
                  setParams((prev) => ({ ...prev, requireAisleAccess: event.target.checked }))
                }
              />
              要求端口可接入走廊
            </label>

            {error ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
            ) : null}

            {result ? (
              <div style={{ marginTop: 10 }}>
                <p className="panel-lead">{slotCountText(result.stats)}</p>
                <div className="stat-mini-grid">
                  {reasonRows.map((row) => (
                    <div className="stat-mini" key={row.key}>
                      <div className="l">{row.label}</div>
                      <div className="v num">{row.count}</div>
                    </div>
                  ))}
                  <div className="stat-mini">
                    <div className="l">排除点合计</div>
                    <div className="v num">{reasonTotal}</div>
                  </div>
                </div>

                {result.warnings.length > 0 ? (
                  <ul className="evidence-list" style={{ marginTop: 8 }}>
                    {result.warnings.map((item, index) => (
                      <li key={index}>{isEngineering ? item : businessWarningText(item, warnCtx)}</li>
                    ))}
                  </ul>
                ) : null}

                <div className="table-scroll" style={{ maxHeight: 200, marginTop: 8 }}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>{isEngineering ? '槽位编号' : '候选槽位'}</th>
                        <th className="r">中心 X m</th>
                        <th className="r">中心 Y m</th>
                        <th className="r">最大宽 m</th>
                        <th className="r">最大长 m</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.candidateSlots.map((slot, index) => (
                        <tr key={slot.slotId}>
                          <td>
                            {isEngineering ? (
                              <span className="mono">{slot.slotId}</span>
                            ) : (
                              <span>{slotBusinessLabel(index)}</span>
                            )}
                          </td>
                          <td className="r num">{slot.x}</td>
                          <td className="r num">{slot.y}</td>
                          <td className="r num">{slot.maxWidthM}</td>
                          <td className="r num">{slot.maxLengthM}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}
          </div>

          <div className="modal-foot">
            {applyMode === 'run' ? (
              <span className="mini-pill pill-warn">仅本次运行生效</span>
            ) : null}
            <button type="button" className="btn btn-ghost" onClick={() => onOpenChange(false)}>
              取消
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => void handleSample()}>
              {busy ? '采样中…' : '开始采样'}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!result || busy}
              onClick={handleApply}
            >
              {applyMode === 'run' ? '用于本次寻优（仅内存）' : '填入求解设置'}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
