import { AlertCircle, ArrowLeftRight } from 'lucide-react';
import { useState } from 'react';

import { useWorkbench } from '../store/useWorkbench';
import { countReceiptViolations, fmt, hoursByTransportMode, kpiDistanceSub } from '../utils/labels';

interface KpiCardProps {
  label: string;
  value: string;
  unit: string;
  sub: string;
  subTone?: 'pos' | 'neg' | null;
  tone: 'ok' | 'warn' | 'bad';
  onClick?: () => void;
  actionLabel?: string;
  title?: string;
  badge?: string;
}

function KpiCard({
  label,
  value,
  unit,
  sub,
  subTone,
  tone,
  onClick,
  actionLabel,
  title,
  badge,
}: KpiCardProps) {
  return (
    <div
      className={`kpi-card ${tone}${onClick ? ' clickable' : ''}`}
      onClick={onClick}
      title={title}
      style={onClick ? { cursor: 'pointer' } : undefined}
    >
      <div className="kpi-label">
        {label}
        {badge ? <span className="kpi-badge">{badge}</span> : null}
      </div>
      <div className="kpi-value-row">
        <span className="kpi-val num">{value}</span>
        <span className="kpi-unit">{unit}</span>
      </div>
      <div className={`kpi-sub num${subTone ? ` ${subTone}` : ''}`}>{sub}</div>
      {onClick && actionLabel ? (
        <button type="button" className="kpi-swap-btn" aria-label={actionLabel} title={actionLabel}>
          <ArrowLeftRight size={11} />
        </button>
      ) : null}
    </div>
  );
}

export function KpiOverlay() {
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const isPreview = useWorkbench((s) => s.isPreview);
  const previewPending = useWorkbench((s) => s.previewPending);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const setDiagOpen = useWorkbench((s) => s.setDiagOpen);
  const [showCostAsMain, setShowCostAsMain] = useState(false);

  if (!evaluation) return null;

  const { metrics } = evaluation.receipt;
  const counts = countReceiptViolations(evaluation.receipt);
  const hardCount = counts.hardGateViolations;
  const warnCount = counts.warningViolations;
  const unreachableCount = counts.unreachableFlows;

  const row = comparison?.scenarios.find((item) => item.scenarioId === scenarioId);
  const delta = row?.deltaVsBaseline ?? null;
  const previewNote = isPreview ? '草稿预览（未落盘）' : null;

  const distanceSub = kpiDistanceSub({
    previewNote,
    baselineScenarioId: comparison?.baselineScenarioId,
    scenarioId,
    deltaTvdActualPrPct: delta?.tvdActualPrPct ?? null,
  });
  const distanceTone =
    distanceSub.startsWith('较基线') && delta && delta.tvdActualPrPct !== null
      ? delta.tvdActualPrPct <= 0
        ? 'pos'
        : 'neg'
      : null;

  // 第 3 张卡：默认主值「日总搬运工时」，点击卡片在工时与年化成本之间互换主/副展示。
  // 工时为回执 handlingHoursByEquipment 的展示归并（按搬运方式分组），不做任何工时估算。
  const totalHours = Object.values(metrics.handlingHoursByEquipment).reduce(
    (sum, value) => sum + value,
    0,
  );
  const hoursByMode = hoursByTransportMode(
    metrics.handlingHoursByEquipment,
    caseDetail?.anchors.handlingEquipmentProfiles,
  );
  const hoursBreakdown = [
    `叉车 ${fmt(hoursByMode.forklift, 2)}`,
    `手推车 ${fmt(hoursByMode.manualCart, 2)}`,
    hoursByMode.other > 0 ? `其他 ${fmt(hoursByMode.other, 2)}` : null,
  ]
    .filter(Boolean)
    .join(' · ');
  const incompleteNote = unreachableCount > 0 ? '存在断路流线，成本口径不完整' : '';
  const hoursSub = `${hoursBreakdown} · 年化成本 ${fmt(metrics.annualOpex, 0)} 元`;
  const costSub = `日总搬运工时 ${fmt(totalHours, 2)} h/日 · ${hoursBreakdown}`;
  const savingNote =
    !previewNote && unreachableCount === 0 && delta && delta.annualOpexSaving !== null
      ? `较基线节约 ${fmt(delta.annualOpexSaving, 0)} 元/年`
      : null;

  const complianceTone =
    hardCount > 0 || unreachableCount > 0 ? 'bad' : warnCount > 0 ? 'warn' : 'ok';
  const totalIssues = hardCount + warnCount + unreachableCount;

  return (
    <div className="kpi-overlay">
      <div className="kpi-cards">
        <KpiCard
          label="实际搬运总距离（工艺路线）"
          value={fmt(metrics.tvdActualPr, 1)}
          unit="m/日"
          sub={previewPending ? '重算中…' : distanceSub}
          subTone={distanceTone}
          tone="ok"
        />
        <KpiCard
          label="通道利用效率"
          value={fmt(metrics.aisleEffectivenessPrPct, 2)}
          unit="%"
          sub={`直线参考 ${fmt(metrics.tvdEuclidPr, 0)} m/日`}
          tone="ok"
        />
        <KpiCard
          label={showCostAsMain ? '年化运行成本' : '日总搬运工时'}
          value={showCostAsMain ? fmt(metrics.annualOpex, 0) : fmt(totalHours, 2)}
          unit={showCostAsMain ? '元/年' : 'h/日'}
          sub={showCostAsMain ? costSub : hoursSub}
          tone={unreachableCount > 0 ? 'warn' : 'ok'}
          badge={incompleteNote ? '成本口径不完整' : undefined}
          onClick={() => setShowCostAsMain((value) => !value)}
          actionLabel={showCostAsMain ? '切换为日总搬运工时' : '切换为年化运行成本'}
          title={[incompleteNote, savingNote, '点击卡片切换主/副展示'].filter(Boolean).join('；')}
        />
        <KpiCard
          label="硬阻断与断路"
          value={String(hardCount + unreachableCount)}
          unit="条"
          sub={`硬约束 ${hardCount} 条 · 预警 ${warnCount} 条 · 断路 ${unreachableCount} 条`}
          tone={complianceTone}
        />
      </div>
      <div className="kpi-spacer" />
      <button type="button" className="diag-btn" onClick={() => setDiagOpen(true)}>
        <AlertCircle size={15} />
        <span>诊断与合规</span>
        <span className={`diag-count${totalIssues === 0 ? ' ok' : ''}`}>{totalIssues}</span>
      </button>
    </div>
  );
}
