import { useEffect, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { InputHashes, ReceiptRow } from '../api/types';
import { UnreachableCard, ViolationCard } from '../components/RuleCards';
import { findFlowSpec, useWorkbench } from '../store/useWorkbench';
import { PageShell } from './PageShell';

const HASH_FIELDS: Array<[keyof InputHashes, string]> = [
  ['anchorSha256', '主锚点 anchors.json'],
  ['assumptionsSha256', '假设 assumptions.json'],
  ['layout2dViewSha256', '平面布局视图 layout_2d.json'],
  ['heatmapViewSha256', '热力可视化视图 heatmap_viz.json'],
  ['solverViewSha256', '求解视图 solver_opt.json'],
  ['desViewSha256', '离散事件仿真视图 des.json'],
  ['blender3dViewSha256', '三维视图 blender_3d.json'],
];

function shortHash(value: string | null | undefined): string {
  if (!value) return '—';
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}

export function GovernancePage() {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const evaluation = useWorkbench((s) => s.evaluation);
  const savedAt = useWorkbench((s) => s.savedAt);
  const viewMode = useWorkbench((s) => s.viewMode);
  const select = useWorkbench((s) => s.select);
  const setNav = useWorkbench((s) => s.setNav);

  const [rows, setRows] = useState<ReceiptRow[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, InputHashes>>({});
  const [expandError, setExpandError] = useState<string | null>(null);

  const isEngineering = viewMode === 'engineering';
  const receipt = evaluation?.receipt;
  const violations = receipt?.violations ?? [];
  const hardViolations = violations.filter((item) => item.severity === 'hard_gate');
  const warnViolations = violations.filter((item) => item.severity !== 'hard_gate');
  const unreachable = receipt?.unreachableFlows ?? [];

  useEffect(() => {
    let cancelled = false;
    if (!caseId) return;
    api
      .listReceipts(caseId)
      .then((data) => {
        if (cancelled) return;
        setRows(data);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setLoadError(error instanceof ApiError ? error.message : '回执流水加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [caseId, scenarioId, savedAt]);

  const handleExpand = async (receiptId: string) => {
    if (expanded[receiptId]) return;
    try {
      const full = await api.getReceipt(receiptId);
      setExpanded((prev) => ({ ...prev, [receiptId]: full.inputHashes }));
      setExpandError(null);
    } catch (error) {
      setExpandError(error instanceof ApiError ? error.message : '回执详情加载失败');
    }
  };

  const latestForCurrent = rows.find((row) => row.scenario_id === scenarioId);
  const scenarioNames = new Map(
    (caseDetail?.scenarios ?? []).map((item) => [item.scenarioId, item.scenarioName]),
  );
  const inputChanged =
    latestForCurrent && receipt
      ? latestForCurrent.anchor_sha256 !== receipt.inputHashes.anchorSha256 ||
        latestForCurrent.layout_sha256 !== receipt.inputHashes.layout2dViewSha256
      : false;

  return (
    <PageShell
      title="合规与安全审查"
      lead="当前情景的硬约束阻断、不可达断路与预警，以及已入库回执的审计流水"
    >
      <div className="panel-card">
        <h3>{`硬约束阻断（${hardViolations.length} 条）`}</h3>
        {hardViolations.length === 0 ? (
          <p className="page-note">当前情景没有硬约束阻断。</p>
        ) : (
          hardViolations.map((violation, index) => (
            <ViolationCard
              key={`${violation.violationType}-${index}`}
              violation={violation}
              caseDetail={caseDetail}
              techOpen={isEngineering}
            />
          ))
        )}
      </div>

      <div className="panel-card">
        <h3>{`不可达断路（${unreachable.length} 条）`}</h3>
        {unreachable.length === 0 ? (
          <p className="page-note">当前情景没有不可达流线。</p>
        ) : (
          unreachable.map((item) => (
            <UnreachableCard
              key={item.flowRef.id}
              item={item}
              flowName={findFlowSpec(caseDetail, item.flowRef.id)?.displayName}
              techOpen={isEngineering}
              onLocate={() => {
                select({ type: 'flow', id: item.flowRef.id });
                setNav('canvas');
              }}
            />
          ))
        )}
      </div>

      <div className="panel-card">
        <h3>{`预警提示（${warnViolations.length} 条）`}</h3>
        {warnViolations.length === 0 ? (
          <p className="page-note">当前情景没有预警提示。</p>
        ) : (
          warnViolations.map((violation, index) => (
            <ViolationCard
              key={`${violation.violationType}-${index}`}
              violation={violation}
              caseDetail={caseDetail}
              techOpen={isEngineering}
            />
          ))
        )}
      </div>

      <div className="panel-card">
        <h3>回执审计流水</h3>
        <p className="panel-lead">
          {`最近计算时间：${receipt?.computedAt ?? '—'}；${
            latestForCurrent
              ? inputChanged
                ? '当前输入与最近入库回执不一致，保存后才会写入新回执'
                : '当前输入与最近入库回执一致'
              : '当前情景尚无入库回执'
          }`}
        </p>
        {loadError ? <p className="page-note">{loadError}</p> : null}
        {expandError ? <p className="page-note">{expandError}</p> : null}
        <table className="data-table">
          <thead>
            <tr>
              <th>情景</th>
              <th>最近计算时间</th>
              <th>入库状态</th>
              {isEngineering ? <th>回执编号</th> : null}
              {isEngineering ? <th>引擎版本</th> : null}
              {isEngineering ? <th>锚点哈希</th> : null}
              {isEngineering ? <th>布局哈希</th> : null}
              {isEngineering ? <th>入库时间</th> : null}
              {isEngineering ? <th>分视图哈希</th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isCurrent = row.receipt_id === receipt?.receiptId;
              return (
                <tr key={row.receipt_id}>
                  <td>{scenarioNames.get(row.scenario_id) ?? '未知情景'}</td>
                  <td className="num">{row.computed_at ?? '—'}</td>
                  <td>
                    <span className={`mini-pill ${isCurrent ? 'pill-ok' : 'pill-muted'}`}>
                      {isCurrent ? '当前回执' : '历史入库'}
                    </span>
                  </td>
                  {isEngineering ? <td className="mono">{row.receipt_id}</td> : null}
                  {isEngineering ? <td className="mono">{row.engine_version ?? '—'}</td> : null}
                  {isEngineering ? <td className="mono">{shortHash(row.anchor_sha256)}</td> : null}
                  {isEngineering ? <td className="mono">{shortHash(row.layout_sha256)}</td> : null}
                  {isEngineering ? <td className="num">{row.stored_at ?? '—'}</td> : null}
                  {isEngineering ? (
                    <td>
                      {expanded[row.receipt_id] ? (
                        <div className="code-block">
                          {HASH_FIELDS.map(([field, label]) => (
                            <div key={field}>{`${label}：${expanded[row.receipt_id][field] ?? '—'}`}</div>
                          ))}
                        </div>
                      ) : (
                        <button
                          type="button"
                          className="chip"
                          onClick={() => void handleExpand(row.receipt_id)}
                        >
                          展开 7 项分视图 SHA-256
                        </button>
                      )}
                    </td>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
        {receipt ? (
          <details className="tech-fold" open={isEngineering}>
            <summary>工程视角：当前回执 7 项分视图 SHA-256</summary>
            <div className="code-block">
              {HASH_FIELDS.map(([field, label]) => (
                <div key={field}>{`${label}：${receipt.inputHashes[field] ?? '—'}`}</div>
              ))}
              <div>{`receiptId: ${receipt.receiptId}`}</div>
              <div>{`engineVersion: ${receipt.engineVersion}`}</div>
            </div>
          </details>
        ) : null}
      </div>

      <div className="panel-card">
        <h3>对抗式前提证伪核查（阶段 3）</h3>
        <p className="panel-lead">
          阶段 3 将引入对抗式前提证伪：对当前结论所依赖的关键假设（如未批准搬迁投资、尖峰系数、通道通行能力）逐条构造反例并复算，验证结论在假设被推翻时是否仍然成立。
        </p>
        <p className="page-note">
          当前阶段仅展示确定性规则门禁与回执审计；证伪核查尚未接入，页面不提供执行入口。
        </p>
      </div>
    </PageShell>
  );
}
