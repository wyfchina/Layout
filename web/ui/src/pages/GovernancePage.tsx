import { useEffect, useState } from 'react';

import { api, ApiError, type AcknowledgePayload } from '../api/client';
import type {
  GovernanceBoundHashes,
  GovernanceFinding,
  GovernanceReview,
  GovernanceReviewSummary,
  InputHashes,
  ReceiptRow,
} from '../api/types';
import { AcknowledgeDialog } from '../components/AcknowledgeDialog';
import { UnreachableCard, useBusinessText, ViolationCard } from '../components/RuleCards';
import { findFlowSpec, useWorkbench } from '../store/useWorkbench';
import {
  ackActionLabel,
  evidenceText,
  gateBannerText,
  gateStatusLabel,
  governanceModuleLabel,
  severityLabel,
} from '../utils/labels';
import { PageShell } from './PageShell';

const HASH_FIELDS: Array<[keyof InputHashes, string]> = [
  ['anchorSha256', '主锚点 anchors.json'],
  ['assumptionsSha256', '假设 assumptions.json'],
  ['layout2dViewSha256', '平面布局视图 layout_2d.json'],
  ['heatmapViewSha256', '热力可视化视图 heatmap_viz.json'],
  ['solverViewSha256', '求解视图 solver_opt.json'],
  ['desViewSha256', '离散事件仿真视图 des_sim.json'],
  ['blender3dViewSha256', '三维视图 blender_3d.json'],
];

/** 四模块展示顺序：必答模块在前，参考模块在后 */
const MODULE_ORDER = ['compliance', 'adversarial', 'diagnosis', 'knowledge'];
const MODULE_HINT: Record<string, string> = {
  compliance: '确定性规则门禁：逐条核对硬约束与不可达断路。',
  adversarial: '对结论依赖的关键假设构造反例并复算，验证结论是否仍然成立。',
  diagnosis: '绕行、高负荷、混行与逆流等异常线索，供评审参考。',
  knowledge: '参考建议，非强制标准。',
};

function shortHash(value: string | null | undefined): string {
  if (!value) return '—';
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : String(error);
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
  const pushToast = useWorkbench((s) => s.pushToast);
  const exportHtml = useWorkbench((s) => s.exportHtml);
  const toBusiness = useBusinessText();

  // ---- 回执审计流水（阶段 2 既有） ----
  const [rows, setRows] = useState<ReceiptRow[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, InputHashes>>({});
  const [expandError, setExpandError] = useState<string | null>(null);

  // ---- 治理审查与签认台（阶段 3B） ----
  const [summaries, setSummaries] = useState<GovernanceReviewSummary[]>([]);
  const [currentHashes, setCurrentHashes] = useState<GovernanceBoundHashes | null>(null);
  const [review, setReview] = useState<GovernanceReview | null>(null);
  const [govError, setGovError] = useState<string | null>(null);
  const [govLoading, setGovLoading] = useState(false);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [ackOpen, setAckOpen] = useState(false);
  const [ackTarget, setAckTarget] = useState<GovernanceFinding | null>(null);
  const [ackBusy, setAckBusy] = useState(false);
  const [ackError, setAckError] = useState<string | null>(null);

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

  // 审查列表 + 有效审查明细（刷新页面后据此继续逐条签认，不重复发起审查）
  useEffect(() => {
    let cancelled = false;
    if (!caseId || !scenarioId) {
      setSummaries([]);
      setReview(null);
      setCurrentHashes(null);
      return;
    }
    setGovLoading(true);
    api
      .listGovernanceReviews(caseId, scenarioId)
      .then(async (listing) => {
        if (cancelled) return;
        setSummaries(listing.reviews);
        setCurrentHashes(listing.currentHashes);
        const active = listing.reviews.find((item) => !item.isStale);
        if (!active) {
          setReview(null);
          setGovError(null);
          return;
        }
        const full = await api.getGovernanceReview(active.reviewId);
        if (cancelled) return;
        setReview(full);
        setGovError(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setReview(null);
        setGovError(errorText(error));
      })
      .finally(() => {
        if (!cancelled) setGovLoading(false);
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

  const refreshListing = async () => {
    if (!caseId || !scenarioId) return;
    const listing = await api.listGovernanceReviews(caseId, scenarioId);
    setSummaries(listing.reviews);
    setCurrentHashes(listing.currentHashes);
  };

  const handleCreateReview = async () => {
    if (!caseId || !scenarioId) return;
    setReviewBusy(true);
    setGovError(null);
    try {
      const created = await api.createGovernanceReview(caseId, scenarioId, {});
      setReview(created);
      await refreshListing();
      pushToast('已发起治理审查（离线确定性模式，不调用外部模型）', 'ok');
    } catch (error) {
      setGovError(errorText(error));
    } finally {
      setReviewBusy(false);
    }
  };

  const handleOpenReview = async (reviewId: string) => {
    setGovError(null);
    try {
      setReview(await api.getGovernanceReview(reviewId));
    } catch (error) {
      setGovError(errorText(error));
    }
  };

  const handleAcknowledge = async (payload: AcknowledgePayload) => {
    if (!review) return;
    setAckBusy(true);
    setAckError(null);
    try {
      const updated = await api.acknowledgeFinding(review.reviewId, payload);
      setReview(updated);
      setAckOpen(false);
      await refreshListing();
      pushToast(
        updated.gateStatus === 'cleared' ? '必答项已全部签认，治理门控放行' : '已记录回应与签认',
        'ok',
      );
    } catch (error) {
      setAckError(errorText(error));
      if (error instanceof ApiError && error.errorCode === 'REVIEW_STALE') {
        await refreshListing();
      }
    } finally {
      setAckBusy(false);
    }
  };

  const activeSummary = summaries.find((item) => !item.isStale) ?? null;
  const staleCount = summaries.filter((item) => item.isStale).length;
  const banner = gateBannerText({
    hasReview: summaries.length > 0,
    gateStatus: activeSummary?.gateStatus ?? summaries[0]?.gateStatus ?? null,
    isStale: summaries.length > 0 && !activeSummary,
    mandatoryCount: activeSummary?.mandatoryCount ?? 0,
    acknowledgedCount: activeSummary?.acknowledgedCount ?? 0,
  });
  const isViewingActive = Boolean(review && activeSummary && review.reviewId === activeSummary.reviewId);
  const canAcknowledge = Boolean(review && isViewingActive && !review.isStale);
  const cleared = activeSummary?.gateStatus === 'cleared';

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
      title="治理审查与签认"
      width="standard"
      lead="四模块独立审查、必答门控与逐条人工签认；确定性规则门禁与回执审计流水保留在本页下方"
    >
      {/* ============================ 门控状态横幅 ============================ */}
      <div className={`gate-banner ${banner.tone}`}>
        <div>
          <div className="gate-title">{banner.title}</div>
          <div className="gate-detail">{banner.detail}</div>
          {staleCount > 0 && activeSummary ? (
            <div className="gate-detail">{`另有 ${staleCount} 条历史审查因布局变更已过期，可在审查历史中查看。`}</div>
          ) : null}
        </div>
        <div className="gate-actions">
          {activeSummary ? null : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={reviewBusy || govLoading}
              onClick={() => void handleCreateReview()}
            >
              {reviewBusy ? '发起中…' : summaries.length > 0 ? '重新发起审查' : '发起治理审查'}
            </button>
          )}
          <button type="button" className="btn" onClick={exportHtml}>
            {cleared ? '导出评审报告（含签认附录）' : '导出评审报告（未签认）'}
          </button>
        </div>
      </div>

      {govError ? (
        <div className="panel-card">
          <div style={{ color: 'var(--color-bad)', fontSize: 12 }}>{govError}</div>
        </div>
      ) : null}

      {/* ============================ 四模块审查与签认台 ============================ */}
      {review ? (
        <div className="panel-card">
          <h3>{`四模块独立审查（${review.reviewMode === 'llm_assisted' ? '模型辅助' : '离线确定性'}）`}</h3>
          <p className="panel-lead">
            {isEngineering
              ? `审查编号 ${review.reviewId} · 绑定回执 ${review.receiptId} · 发起时间 ${review.createdAt}`
              : `发起时间 ${review.createdAt} · 审查标识与绑定回执见下方工程视角`}
            {isViewingActive ? '' : ' · 当前展示的是历史审查，签认入口仅对有效审查开放'}
          </p>
          <div className="stat-mini-grid">
            <div className="stat-mini">
              <div className="l">主力工艺总距</div>
              <div className="v num">{`${review.summary.tvdActualPr.toLocaleString('zh-CN', { maximumFractionDigits: 2 })} m`}</div>
            </div>
            <div className="stat-mini">
              <div className="l">年化运行成本</div>
              <div className="v num">{`${review.summary.annualOpex.toLocaleString('zh-CN', { maximumFractionDigits: 0 })} 元`}</div>
            </div>
            <div className="stat-mini">
              <div className="l">硬约束违约 / 预警</div>
              <div className="v num">{`${review.summary.hardGateViolations} / ${review.summary.warningViolations}`}</div>
            </div>
            <div className="stat-mini">
              <div className="l">不可达 / 冲突</div>
              <div className="v num">{`${review.summary.unreachableFlows} / ${review.summary.crossingConflicts}`}</div>
            </div>
          </div>

          <div className="module-grid" style={{ marginTop: 12 }}>
            {MODULE_ORDER.filter((key) => review.modules[key]).map((key) => {
              const module = review.modules[key];
              const mandatory = module.isMandatory;
              return (
                <div key={key} className={`module-card ${mandatory ? 'mandatory' : 'reference'}`}>
                  <div className="module-card-head">
                    <h3>{governanceModuleLabel(key)}</h3>
                    <span className={`mini-pill ${mandatory ? 'pill-bad' : 'pill-muted'}`}>
                      {mandatory ? `必答 · ${module.findings.length} 条` : `参考 · ${module.findings.length} 条`}
                    </span>
                  </div>
                  <p className="page-note" style={{ marginTop: 0 }}>
                    {MODULE_HINT[key] ?? ''}
                  </p>
                  {module.findings.length === 0 ? (
                    <p className="page-note">本模块没有条目。</p>
                  ) : (
                    module.findings.map((finding) => (
                      <FindingCard
                        key={finding.findingId}
                        finding={finding}
                        toBusiness={toBusiness}
                        isEngineering={isEngineering}
                        canAcknowledge={canAcknowledge}
                        onAcknowledge={() => {
                          setAckTarget(finding);
                          setAckError(null);
                          setAckOpen(true);
                        }}
                      />
                    ))
                  )}
                </div>
              );
            })}
          </div>

          <details className="tech-fold" open={isEngineering}>
            <summary>工程视角：审查标识与绑定摘要</summary>
            <div className="code-block">
              <div>{`reviewId: ${review.reviewId}`}</div>
              <div>{`receiptId: ${review.receiptId}`}</div>
              <div>{`reviewMode: ${review.reviewMode}`}</div>
              <div>{`gateStatus: ${review.gateStatus}（isStale=${review.isStale}）`}</div>
              <div>{`boundHashes.anchorSha256: ${review.boundHashes.anchorSha256 ?? 'null'}`}</div>
              <div>{`boundHashes.assumptionsSha256: ${review.boundHashes.assumptionsSha256 ?? 'null'}`}</div>
              <div>{`boundHashes.layout2dViewSha256: ${review.boundHashes.layout2dViewSha256 ?? 'null'}`}</div>
              {currentHashes ? (
                <div>{`currentHashes.layout2dViewSha256: ${currentHashes.layout2dViewSha256 ?? 'null'}`}</div>
              ) : null}
              <div>{`mandatoryFindingIds: ${review.mandatoryFindingIds.join(', ')}`}</div>
              <div>{`llm: mode=${review.llm.mode} used=${review.llm.used}`}</div>
            </div>
          </details>
        </div>
      ) : (
        <div className="panel-card">
          <p className="panel-lead">
            {govLoading
              ? '正在读取治理审查…'
              : summaries.length > 0
                ? '当前情景的审查均已过期，请重新发起治理审查后再逐条签认。'
                : '当前情景尚未发起治理审查。发起后将在此展示四模块条目与逐条签认入口。'}
          </p>
        </div>
      )}

      {/* ============================ 审查历史 ============================ */}
      {summaries.length > 0 ? (
        <div className="panel-card">
          <h3>审查历史</h3>
          <p className="page-note">点击行可查看该轮审查的四模块条目；过期审查仅供追溯，不能继续签认。</p>
          <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>发起时间</th>
                <th>门控状态</th>
                <th className="r">必答进度</th>
                <th>模块条目数</th>
                <th>有效期</th>
                {isEngineering ? <th>审查编号</th> : null}
              </tr>
            </thead>
            <tbody>
              {summaries.map((item) => (
                <tr
                  key={item.reviewId}
                  className="clickable-row"
                  onClick={() => void handleOpenReview(item.reviewId)}
                >
                  <td className="num">{item.createdAt}</td>
                  <td>
                    <span
                      className={`mini-pill ${
                        item.gateStatus === 'cleared'
                          ? 'pill-ok'
                          : item.gateStatus === 'stale'
                            ? 'pill-bad'
                            : 'pill-warn'
                      }`}
                    >
                      {gateStatusLabel(item.gateStatus)}
                    </span>
                  </td>
                  <td className="r num">{`${item.acknowledgedCount} / ${item.mandatoryCount}`}</td>
                  <td>
                    {MODULE_ORDER.filter((key) => item.moduleFindingCounts[key] !== undefined)
                      .map((key) => `${governanceModuleLabel(key)} ${item.moduleFindingCounts[key]}`)
                      .join('、')}
                  </td>
                  <td>
                    <span className={`mini-pill ${item.isStale ? 'pill-bad' : 'pill-ok'}`}>
                      {item.isStale ? '已过期' : '有效'}
                    </span>
                  </td>
                  {isEngineering ? <td className="mono">{item.reviewId}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      ) : null}

      {/* ============================ 确定性规则门禁（阶段 2 既有） ============================ */}
      {/* 硬约束阻断与不可达断路两块窄面板并排，窄屏（< 1200px）折回单列 */}
      <div className="panel-grid-2">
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
        <div className="table-scroll">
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
        </div>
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

      <AcknowledgeDialog
        open={ackOpen}
        onOpenChange={setAckOpen}
        finding={ackTarget}
        busy={ackBusy}
        error={ackError}
        onSubmit={(payload) => void handleAcknowledge(payload)}
      />
    </PageShell>
  );
}

function FindingCard({
  finding,
  toBusiness,
  isEngineering,
  canAcknowledge,
  onAcknowledge,
}: {
  finding: GovernanceFinding;
  toBusiness: (text: string) => string;
  isEngineering: boolean;
  canAcknowledge: boolean;
  onAcknowledge: () => void;
}) {
  const ack = finding.acknowledgment;
  const evidenceRows = finding.evidence
    .map((item) => evidenceText(item, { business: !isEngineering }))
    .filter((row): row is string => row !== null);
  return (
    <div className={`finding-card${ack ? ' acked' : ''}`}>
      <div className="finding-head">
        <div className="finding-title">{toBusiness(finding.title)}</div>
        <span className={`mini-pill ${finding.isMandatory ? 'pill-bad' : 'pill-muted'}`}>
          {finding.isMandatory ? '必答' : '参考'}
        </span>
      </div>
      {finding.severity ? (
        <p className="page-note" style={{ marginTop: 0 }}>
          {`严重度：${severityLabel(finding.severity)}`}
        </p>
      ) : null}
      {finding.applicability ? (
        <p className="page-note" style={{ marginTop: 0 }}>
          {finding.applicability}
        </p>
      ) : null}
      <div className="tri-part">
        <div className="k">触发原因</div>
        <div className="v">{toBusiness(finding.businessExplanation.trigger)}</div>
        <div className="k">系统处置</div>
        <div className="v">{toBusiness(finding.businessExplanation.systemAction)}</div>
        <div className="k">车间处理</div>
        <div className="v">{toBusiness(finding.businessExplanation.shopfloorHandling)}</div>
      </div>
      {evidenceRows.length > 0 ? (
        <ul className="evidence-list">
          {evidenceRows.map((row, index) => (
            <li key={index}>{row}</li>
          ))}
        </ul>
      ) : null}
      {finding.reference ? <p className="page-note">{`依据：${finding.reference}`}</p> : null}
      {ack ? (
        <div className="ack-box">
          <div>{`处置动作：${ack.actionLabel || ackActionLabel(ack.action)}`}</div>
          <div>{`回应理由：${ack.rationale}`}</div>
          <div>{`签认人：${ack.signerName} · ${ack.acknowledgedAt}`}</div>
        </div>
      ) : null}
      {finding.isMandatory ? (
        <div className="finding-foot">
          <button
            type="button"
            className="btn btn-sm"
            disabled={!canAcknowledge}
            onClick={onAcknowledge}
            title={canAcknowledge ? undefined : '仅当前有效审查可签认'}
          >
            {ack ? '修改回应' : '填写回应与签认'}
          </button>
        </div>
      ) : null}
      {isEngineering ? (
        <details className="tech-fold">
          <summary>工程视角：原始编号与枚举</summary>
          <div className="code-block">
            <div>{`findingId: ${finding.findingId}`}</div>
            <div>{`module: ${finding.module}`}</div>
            {finding.ruleCode ? <div>{`ruleCode: ${finding.ruleCode}`}</div> : null}
            {finding.severity ? <div>{`severity: ${finding.severity}`}</div> : null}
            {finding.category ? <div>{`category: ${finding.category}`}</div> : null}
            {finding.cardId ? <div>{`cardId: ${finding.cardId}`}</div> : null}
            <div>{`businessExplanation（原文）: ${finding.businessExplanation.trigger}`}</div>
          </div>
        </details>
      ) : null}
    </div>
  );
}
