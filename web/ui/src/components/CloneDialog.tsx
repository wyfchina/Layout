import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState, type FormEvent } from 'react';

import { useWorkbench } from '../store/useWorkbench';

const ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

export function CloneDialog() {
  const open = useWorkbench((s) => s.cloneOpen);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);
  const cloneScenario = useWorkbench((s) => s.cloneScenario);
  const scenario = useWorkbench((s) => s.scenario);
  const caseDetail = useWorkbench((s) => s.caseDetail);

  const [newId, setNewId] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const base = scenario?.scenarioId ?? 'draft';
    const existing = new Set((caseDetail?.scenarios ?? []).map((item) => item.scenarioId));
    let candidate = `${base}-draft`;
    let index = 1;
    while (existing.has(candidate)) {
      index += 1;
      candidate = `${base}-draft-${String(index).padStart(2, '0')}`;
    }
    setNewId(candidate);
    setName(`${scenario?.scenarioMeta.scenarioName ?? '情景'}（草稿）`);
    setDescription('');
    setError(null);
    setBusy(false);
  }, [open, scenario, caseDetail]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!ID_PATTERN.test(newId)) {
      setError('情景 ID 只能包含字母、数字、下划线与连字符，长度 1–64。');
      return;
    }
    if (!name.trim()) {
      setError('请填写草稿情景名称。');
      return;
    }
    setBusy(true);
    setError(null);
    await cloneScenario(newId, name.trim(), description.trim() || undefined);
    setBusy(false);
    setCloneOpen(false);
  };

  return (
    <Dialog.Root open={open} onOpenChange={setCloneOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          <form onSubmit={(event) => void handleSubmit(event)}>
            <div className="modal-head">
              <Dialog.Title asChild>
                <h3>克隆为草稿</h3>
              </Dialog.Title>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setCloneOpen(false)}
              >
                关闭
              </button>
            </div>
            <div className="modal-body">
              <p className="panel-lead">
                基准情景只读。克隆后将在可写工作区生成草稿，权威状态强制为「候选未批准」、时间组为「推演建议」，可拖动工位并保存。
              </p>
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="clone-scenario-id">草稿情景 ID</label>
                <input
                  id="clone-scenario-id"
                  type="text"
                  className="mono"
                  value={newId}
                  onChange={(event) => setNewId(event.target.value)}
                />
              </div>
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="clone-scenario-name">草稿情景名称</label>
                <input
                  id="clone-scenario-name"
                  type="text"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="clone-scenario-desc">说明（可选）</label>
                <textarea
                  id="clone-scenario-desc"
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="例如：把 CNC-02 向北移动 2m 观察通道负荷变化"
                />
              </div>
              {error ? (
                <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
              ) : null}
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setCloneOpen(false)}
              >
                取消
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? '克隆中…' : '克隆为草稿'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
