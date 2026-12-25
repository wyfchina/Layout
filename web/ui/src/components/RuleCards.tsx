/**
 * 违约 / 断路三段式卡片（业务视角中文 + 工程视角折叠块）。
 * 诊断抽屉与「合规与安全审查」模块页共用，避免两处口径漂移。
 */

import type { CaseDetail, UnreachableFlow, Violation } from '../api/types';
import { findRole, useWorkbench } from '../store/useWorkbench';
import {
  businessText,
  fmt,
  reasonLabel,
  severityLabel,
  violationLabel,
  violationUnit,
} from '../utils/labels';

/** 业务视角正文用中文名称替代内部编号；原文保留在工程折叠块 */
export function useBusinessText() {
  const layout = useWorkbench((s) => s.layout);
  const flows = useWorkbench((s) => s.evaluation?.flows ?? null);
  return (text: string) => businessText(text, { layout, flows });
}

interface ViolationCardProps {
  violation: Violation;
  caseDetail: CaseDetail | null;
  techOpen: boolean;
}

export function ViolationCard({ violation, caseDetail, techOpen }: ViolationCardProps) {
  const toBusiness = useBusinessText();
  const roles = violation.affectedRoles ?? [];
  const roleNames = roles
    .map((ref) => findRole(caseDetail, ref.id)?.displayName ?? ref.id)
    .join('、');
  const isHard = violation.severity === 'hard_gate';
  const unit = violationUnit(violation.violationType);
  const measured = violation.measuredValueM === null ? '—' : fmt(violation.measuredValueM, 2);
  const required = violation.requiredValueM === null ? '—' : fmt(violation.requiredValueM, 2);
  const raw = violation.businessExplanation;
  const trigger = toBusiness(raw.trigger);
  const systemAction = toBusiness(raw.systemAction);
  const shopfloorHandling = toBusiness(raw.shopfloorHandling);
  const masked =
    trigger !== raw.trigger ||
    systemAction !== raw.systemAction ||
    shopfloorHandling !== raw.shopfloorHandling;

  return (
    <div className={`rule-card${isHard ? '' : ' warning'}`}>
      <div className="rule-card-head">
        <span>{violationLabel(violation.violationType)}</span>
        <span className={`mini-pill ${isHard ? 'pill-bad' : 'pill-warn'}`}>
          {severityLabel(violation.severity)}
        </span>
      </div>
      <div className="tri-part">
        <div className="k">涉及工位</div>
        <div className="v">{roleNames || '—'}</div>
        <div className="k">实测 / 要求</div>
        <div className="v num">{`${measured} ${unit} / ${required} ${unit}`}</div>
        <div className="k">触发原因</div>
        <div className="v">{trigger}</div>
        <div className="k">系统处置</div>
        <div className="v">{systemAction}</div>
        <div className="k">车间处理</div>
        <div className="v">{shopfloorHandling}</div>
      </div>
      <details className="tech-fold" open={techOpen}>
        <summary>工程视角：原始编号与枚举</summary>
        <div className="code-block">
          <div>{`violationType: ${violation.violationType}`}</div>
          <div>{`severity: ${violation.severity}`}</div>
          <div>{`measuredValueM: ${violation.measuredValueM ?? 'null'}（单位 ${unit}）`}</div>
          <div>{`requiredValueM: ${violation.requiredValueM ?? 'null'}`}</div>
          <div>
            {`affectedRoles: ${roles.map((ref) => `${ref.kind}/${ref.id}@${ref.revision}`).join(', ')}`}
          </div>
          {violation.ruleRef ? (
            <div>
              {`ruleRef: ${violation.ruleRef.kind}/${violation.ruleRef.id}@${violation.ruleRef.revision}`}
            </div>
          ) : null}
          {masked ? <div>{`businessExplanation（原文）: ${raw.trigger}`}</div> : null}
        </div>
      </details>
    </div>
  );
}

interface UnreachableCardProps {
  item: UnreachableFlow;
  flowName?: string;
  techOpen: boolean;
  onLocate?: () => void;
}

export function UnreachableCard({ item, flowName, techOpen, onLocate }: UnreachableCardProps) {
  const toBusiness = useBusinessText();
  const raw = item.businessExplanation;
  const trigger = toBusiness(raw.trigger);
  const systemAction = toBusiness(raw.systemAction);
  const shopfloorHandling = toBusiness(raw.shopfloorHandling);
  const masked =
    trigger !== raw.trigger ||
    systemAction !== raw.systemAction ||
    shopfloorHandling !== raw.shopfloorHandling;

  return (
    <div className="rule-card">
      <div className="rule-card-head">
        <span>{flowName ?? '搬运流线'}</span>
        <span className="mini-pill pill-bad">路径不可达</span>
      </div>
      <div className="tri-part">
        <div className="k">断路原因</div>
        <div className="v">{reasonLabel(item.reasonCode)}</div>
        <div className="k">触发原因</div>
        <div className="v">{trigger}</div>
        <div className="k">系统处置</div>
        <div className="v">{systemAction}</div>
        <div className="k">车间处理</div>
        <div className="v">{shopfloorHandling}</div>
      </div>
      {onLocate ? (
        <div className="chip-row" style={{ marginTop: 8, marginBottom: 0 }}>
          <button type="button" className="chip" onClick={onLocate}>
            在画布中定位
          </button>
        </div>
      ) : null}
      <details className="tech-fold" open={techOpen}>
        <summary>工程视角：原始编号与枚举</summary>
        <div className="code-block">
          <div>{`flowRef: ${item.flowRef.kind}/${item.flowRef.id}@${item.flowRef.revision}`}</div>
          <div>{`reasonCode: ${item.reasonCode}`}</div>
          {masked ? (
            <div>{`businessExplanation（原文）: ${raw.trigger} ｜ ${raw.systemAction}`}</div>
          ) : null}
        </div>
      </details>
    </div>
  );
}
