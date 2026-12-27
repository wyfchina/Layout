import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState, type FormEvent } from 'react';

import { useWorkbench } from '../store/useWorkbench';

const ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

export interface AdoptCandidateDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 候选名次（1 起）；为 null 时不预填 */
  rank: number | null;
  baseScenarioId: string;
  baseScenarioName: string;
  /** 案例内已存在的情景 ID，用于避免重名（后端仍会以 409 SCENARIO_ALREADY_EXISTS 兜底） */
  existingIds: string[];
  busy: boolean;
  error: string | null;
  onSubmit: (payload: {
    newScenarioId: string;
    scenarioName: string;
    description?: string;
  }) => void;
}

export function AdoptCandidateDialog({
  open,
  onOpenChange,
  rank,
  baseScenarioId,
  baseScenarioName,
  existingIds,
  busy,
  error,
  onSubmit,
}: AdoptCandidateDialogProps) {
  const [newId, setNewId] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  const isEngineering = useWorkbench((s) => s.viewMode) === 'engineering';

  useEffect(() => {
    if (!open) return;
    const suffix = rank === null ? 'opt' : `opt-${rank}`;
    const existing = new Set(existingIds);
    let candidate = `${baseScenarioId}-${suffix}`;
    let index = 1;
    while (existing.has(candidate)) {
      index += 1;
      candidate = `${baseScenarioId}-${suffix}-${String(index).padStart(2, '0')}`;
    }
    setNewId(candidate);
    setName(`${baseScenarioName}（自动排布候选 ${rank ?? '—'}）`);
    setDescription('');
    setLocalError(null);
  }, [open, rank, baseScenarioId, baseScenarioName, existingIds]);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!ID_PATTERN.test(newId)) {
      setLocalError('情景 ID 只能包含字母、数字、下划线与连字符，长度 1–64。');
      return;
    }
    if (!name.trim()) {
      setLocalError('请填写草稿情景名称。');
      return;
    }
    setLocalError(null);
    onSubmit({
      newScenarioId: newId,
      scenarioName: name.trim(),
      description: description.trim() || undefined,
    });
  };

  const message = localError ?? error;

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          <form onSubmit={handleSubmit}>
            <div className="modal-head">
              <Dialog.Title asChild>
                <h3>采纳为草稿</h3>
              </Dialog.Title>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => onOpenChange(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body">
              <p className="panel-lead">
                采纳后只在可写工作区生成新草稿：权威状态强制为「候选未批准」、时间组为「推演建议」，并记录来源情景与寻优任务编号；当前情景与基准案例不会被修改。
              </p>
              {isEngineering ? (
                <div className="field" style={{ marginBottom: 10 }}>
                  <label htmlFor="adopt-scenario-id">草稿情景 ID（工程视角可自定义）</label>
                  <input
                    id="adopt-scenario-id"
                    type="text"
                    className="mono"
                    value={newId}
                    onChange={(event) => setNewId(event.target.value)}
                  />
                </div>
              ) : (
                <p className="page-note">
                  草稿编号由系统自动生成，无需填写（切到工程视角可查看或自定义）。
                </p>
              )}
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="adopt-scenario-name">草稿情景名称</label>
                <input
                  id="adopt-scenario-name"
                  type="text"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="adopt-scenario-desc">说明（可选）</label>
                <textarea
                  id="adopt-scenario-desc"
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="例如：采纳自动排布 Top-1，观察主力工艺总距与通道效率变化"
                />
              </div>
              {message ? (
                <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{message}</div>
              ) : null}
            </div>
            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => onOpenChange(false)}>
                取消
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? '采纳中…' : '采纳为草稿'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
