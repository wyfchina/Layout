import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState, type FormEvent } from 'react';

import type { AcknowledgeAction, AcknowledgePayload } from '../api/client';
import type { GovernanceFinding } from '../api/types';
import { ACK_ACTION_LABEL, governanceModuleLabel } from '../utils/labels';

const ACTIONS: AcknowledgeAction[] = ['plan_fix', 'waive_with_evidence', 'accepted_risk'];

export interface AcknowledgeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  finding: GovernanceFinding | null;
  busy: boolean;
  error: string | null;
  onSubmit: (payload: AcknowledgePayload) => void;
}

export function AcknowledgeDialog({
  open,
  onOpenChange,
  finding,
  busy,
  error,
  onSubmit,
}: AcknowledgeDialogProps) {
  const [action, setAction] = useState<AcknowledgeAction>('plan_fix');
  const [rationale, setRationale] = useState('');
  const [signerName, setSignerName] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !finding) return;
    const existing = finding.acknowledgment;
    setAction((existing?.action as AcknowledgeAction | undefined) ?? 'plan_fix');
    setRationale(existing?.rationale ?? '');
    setSignerName(existing?.signerName ?? '');
    setLocalError(null);
  }, [open, finding]);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!finding) return;
    if (!rationale.trim()) {
      setLocalError('请填写回应理由（必答项须留痕）。');
      return;
    }
    if (!signerName.trim()) {
      setLocalError('请填写签认人姓名。');
      return;
    }
    setLocalError(null);
    onSubmit({
      findingId: finding.findingId,
      action,
      rationale: rationale.trim(),
      signerName: signerName.trim(),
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
                <h3>填写回应与签认</h3>
              </Dialog.Title>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => onOpenChange(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body">
              <p className="panel-lead">
                {finding
                  ? `${governanceModuleLabel(finding.module)} · ${finding.title}`
                  : '未选择质询条目'}
              </p>
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="ack-action">处置动作</label>
                <select
                  id="ack-action"
                  value={action}
                  onChange={(event) => setAction(event.target.value as AcknowledgeAction)}
                >
                  {ACTIONS.map((item) => (
                    <option key={item} value={item}>
                      {ACK_ACTION_LABEL[item]}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="ack-rationale">回应理由（必填，随报告附录留痕）</label>
                <textarea
                  id="ack-rationale"
                  value={rationale}
                  onChange={(event) => setRationale(event.target.value)}
                  placeholder="例如：已取得工程部搬迁报价单与安全评估结论，纳入下一轮改造计划。"
                />
              </div>
              <div className="field">
                <label htmlFor="ack-signer">签认人（必填）</label>
                <input
                  id="ack-signer"
                  type="text"
                  value={signerName}
                  onChange={(event) => setSignerName(event.target.value)}
                  placeholder="例如：张三（工艺工程）"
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
              <button type="submit" className="btn btn-primary" disabled={busy || !finding}>
                {busy ? '提交中…' : '提交签认'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
