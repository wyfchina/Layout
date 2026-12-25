import { UnreachableCard, ViolationCard } from './RuleCards';
import { useWorkbench } from '../store/useWorkbench';
import { businessText } from '../utils/labels';

export function DiagDrawer() {
  const open = useWorkbench((s) => s.diagOpen);
  const setDiagOpen = useWorkbench((s) => s.setDiagOpen);
  const evaluation = useWorkbench((s) => s.evaluation);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isPreview = useWorkbench((s) => s.isPreview);
  const select = useWorkbench((s) => s.select);

  if (!open) return null;

  const receipt = evaluation?.receipt;
  const violations = receipt?.violations ?? [];
  const hardGates = violations.filter((item) => item.severity === 'hard_gate');
  const warnings = violations.filter((item) => item.severity !== 'hard_gate');
  const unreachable = receipt?.unreachableFlows ?? [];
  const techOpen = viewMode === 'engineering';

  return (
    <>
      <div className="diag-backdrop" onClick={() => setDiagOpen(false)} />
      <aside className="diag-drawer">
        <div className="diag-head">
          <h3>诊断抽屉{isPreview ? '（草稿预览）' : ''}</h3>
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => setDiagOpen(false)}>
            关闭
          </button>
        </div>
        <div className="diag-body">
          {hardGates.length === 0 && warnings.length === 0 && unreachable.length === 0 ? (
            <div className="rule-card ok">
              <div className="rule-card-head">
                <span>全部硬约束通过</span>
                <span className="mini-pill pill-ok">合规</span>
              </div>
              <div className="tri-part">
                <div className="k">触发原因</div>
                <div className="v">当前布局未发现净距、重叠或越界问题。</div>
                <div className="k">系统处置</div>
                <div className="v">所有流线均可按通道网完成搬运。</div>
                <div className="k">车间处理</div>
                <div className="v">无需额外现场处置。</div>
              </div>
            </div>
          ) : null}

          {hardGates.length > 0 ? (
            <>
              <div className="insp-section-title">
                <span>硬约束阻断（{hardGates.length}）</span>
              </div>
              {hardGates.map((violation, index) => (
                <ViolationCard
                  key={`hard-${violation.violationType}-${index}`}
                  violation={violation}
                  caseDetail={caseDetail}
                  techOpen={techOpen}
                />
              ))}
            </>
          ) : null}

          {warnings.length > 0 ? (
            <>
              <div className="insp-section-title">
                <span>预警提示（{warnings.length}）</span>
              </div>
              {warnings.map((violation, index) => (
                <ViolationCard
                  key={`warn-${violation.violationType}-${index}`}
                  violation={violation}
                  caseDetail={caseDetail}
                  techOpen={techOpen}
                />
              ))}
            </>
          ) : null}

          {unreachable.length > 0 ? (
            <>
              <div className="insp-section-title">
                <span>断路流线（{unreachable.length}）</span>
              </div>
              {unreachable.map((item) => {
                const flow = evaluation?.flows.find((entry) => entry.flowId === item.flowRef.id);
                return (
                  <UnreachableCard
                    key={item.flowRef.id}
                    item={item}
                    flowName={flow?.displayName}
                    techOpen={techOpen}
                    onLocate={() => select({ type: 'flow', id: item.flowRef.id })}
                  />
                );
              })}
            </>
          ) : null}

          {evaluation && evaluation.warnings.length > 0 ? (
            <>
              <div className="insp-section-title">
                <span>评估提示（{evaluation.warnings.length}）</span>
              </div>
              {evaluation.warnings.map((message, index) => (
                <div className="rule-card warning" key={`warning-${index}`}>
                  <div className="tri-part">
                    <div className="k">提示</div>
                    <div className="v">
                      {techOpen
                        ? message
                        : businessText(message, { layout, flows: evaluation.flows })}
                    </div>
                  </div>
                </div>
              ))}
            </>
          ) : null}

          {receipt ? (
            <details className="tech-fold" open={techOpen}>
              <summary>工程视角：回执与分视图 SHA-256</summary>
              <div className="code-block">
                <div>{`receiptId: ${receipt.receiptId}`}</div>
                <div>{`engineVersion: ${receipt.engineVersion}`}</div>
                <div>{`computedAt: ${receipt.computedAt}`}</div>
                {Object.entries(receipt.inputHashes).map(([key, value]) => (
                  <div key={key}>{`${key}: ${value ?? 'null'}`}</div>
                ))}
              </div>
            </details>
          ) : null}
        </div>
      </aside>
    </>
  );
}
