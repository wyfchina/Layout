import * as AlertDialog from '@radix-ui/react-alert-dialog';
import { useState } from 'react';

import { findFlowSpec, findRole, useWorkbench, type SelectionType } from '../store/useWorkbench';

const TYPE_LABEL: Record<SelectionType, string> = {
  role: '工位',
  edge: '通道段',
  flow: '搬运流线',
  obstacle: '障碍',
  node: '通道节点',
  pair: '起止工位对',
};

const CONSEQUENCE: Record<SelectionType, string> = {
  role: '将从草稿布局中移除该工位。引用它的流线会因缺少接入点转为「断路」并计入不可达；仅当该工位是草稿新增且没有任何引用时，才会同步清理主锚点。移除后立即重算并写入计算回执。',
  flow: '将从草稿主锚点中移除该流线及其规范关系，移除后立即重算并写入计算回执。',
  edge: '将从草稿通道网中删除该走廊段，途经该段的流线可能转为断路；保存后落盘。',
  node: '将删除该节点及其相连走廊，途经的流线可能转为断路；保存后落盘。',
  obstacle: '将从草稿布局中删除该障碍；保存后落盘。',
  pair: '起止工位对聚光灯不支持删除，请先选中具体工位或流线。',
};

export function DeleteConfirmDialog() {
  const pending = useWorkbench((s) => s.pendingDelete);
  const cancelDelete = useWorkbench((s) => s.cancelDelete);
  const confirmDelete = useWorkbench((s) => s.confirmDelete);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const [busy, setBusy] = useState(false);

  const open = pending !== null;

  const name = (() => {
    if (!pending) return '';
    if (pending.type === 'role') return findRole(caseDetail, pending.id)?.displayName ?? pending.id;
    if (pending.type === 'flow') return findFlowSpec(caseDetail, pending.id)?.displayName ?? pending.id;
    if (pending.type === 'obstacle') {
      return layout?.obstacles.find((item) => item.obstacleId === pending.id)?.displayName ?? pending.id;
    }
    if (pending.type === 'edge') {
      return layout?.aisleGraph.edges.find((item) => item.edgeId === pending.id)?.label || pending.id;
    }
    return layout?.aisleGraph.nodes.find((item) => item.nodeId === pending.id)?.label || pending.id;
  })();

  const handleConfirm = async () => {
    setBusy(true);
    await confirmDelete();
    setBusy(false);
  };

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next && !busy) cancelDelete();
      }}
    >
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="modal-backdrop" />
        <AlertDialog.Content className="modal-card" aria-describedby={undefined}>
          <div className="modal-head">
            <AlertDialog.Title asChild>
              <h3>{pending ? `确认${pending.type === 'role' || pending.type === 'flow' ? '移除' : '删除'}${TYPE_LABEL[pending.type]}` : '确认删除'}</h3>
            </AlertDialog.Title>
          </div>
          <div className="modal-body">
            <p className="panel-lead">{pending ? `对象：${name}` : ''}</p>
            {pending ? (
              <p style={{ fontSize: 12.5, color: 'var(--color-text-secondary)', margin: 0 }}>
                {CONSEQUENCE[pending.type]}
              </p>
            ) : null}
            {pending && viewMode === 'engineering' ? (
              <div className="code-block" style={{ marginTop: 8 }}>
                {`${pending.type} · ${pending.id}`}
              </div>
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
              {busy ? '处理中…' : '确认移除'}
            </button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
