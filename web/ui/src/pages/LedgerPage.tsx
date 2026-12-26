import * as Tabs from '@radix-ui/react-tabs';
import { Fragment, type ReactNode } from 'react';

import { findRole, useWorkbench } from '../store/useWorkbench';
import {
  assumptionLabel,
  authorityLabel,
  capabilityLabel,
  distanceBasisLabel,
  fmt,
  materialClassLabel,
  modeLabel,
  roleSpaceStyle,
  ruleCategoryLabel,
  severityLabel,
  temporalLabel,
} from '../utils/labels';
import { PageShell } from './PageShell';

interface DocCardProps {
  title: string;
  badge?: ReactNode;
  rows: Array<[string, ReactNode]>;
  raw: unknown;
  isEngineering: boolean;
}

/** 中文单据卡片：业务视角只给中文键值，工程视角可展开规范字段与原始 JSON */
function DocCard({ title, badge, rows, raw, isEngineering }: DocCardProps) {
  return (
    <div className="doc-card">
      <div className="doc-card-title">
        <span>{title}</span>
        {badge}
      </div>
      <div className="kv-grid">
        {rows.map(([key, value]) => (
          <Fragment key={key}>
            <div className="kv-k">{key}</div>
            <div className="kv-v">{value}</div>
          </Fragment>
        ))}
      </div>
      {isEngineering ? (
        <details className="tech-fold">
          <summary>工程视角：规范字段与原始 JSON</summary>
          <div className="code-block">{JSON.stringify(raw, null, 2)}</div>
        </details>
      ) : null}
    </div>
  );
}

const TAB_ITEMS = [
  { key: 'roles', label: '工位' },
  { key: 'materials', label: '物料' },
  { key: 'equipment', label: '搬运设备' },
  { key: 'rules', label: '安全间距规则' },
  { key: 'assumptions', label: '未批准假设' },
];

export function LedgerPage() {
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const viewMode = useWorkbench((s) => s.viewMode);
  const isEngineering = viewMode === 'engineering';

  const anchors = caseDetail?.anchors;
  const roles = anchors?.manufacturingRoles ?? [];
  const materials = anchors?.materialDefinitions ?? [];
  const equipment = anchors?.handlingEquipmentProfiles ?? [];
  const rules = anchors?.spatialConstraintRules ?? [];
  const assumptions = caseDetail?.assumptions?.assumptions ?? [];

  const roleName = (id: string | undefined): string =>
    (id ? findRole(caseDetail, id)?.displayName : undefined) ?? id ?? '—';

  return (
    <PageShell
      title="基础数据台账"
      width="standard"
      lead="案例主锚点与未批准假设的只读台账；业务视角呈中文单据，工程视角可展开规范字段与原始 JSON"
    >
      <Tabs.Root defaultValue="roles">
        <Tabs.List className="page-tabs" aria-label="台账分页签">
          {TAB_ITEMS.map((item) => (
            <Tabs.Trigger key={item.key} value={item.key} className="page-tab">
              {item.label}
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        <Tabs.Content value="roles">
          <div className="grid-2">
            {roles.map((role) => (
              <DocCard
                key={role.id}
                title={role.displayName}
                badge={
                  <span className="mini-pill pill-muted">
                    {authorityLabel(role.authorityStatus)}
                  </span>
                }
                isEngineering={isEngineering}
                raw={role}
                rows={[
                  ['空间类型', roleSpaceStyle(role).label],
                  ['能力标签', role.capabilityTags?.map(capabilityLabel).join('、') || '—'],
                  ['权威状态', authorityLabel(role.authorityStatus)],
                  ['时间组', temporalLabel(role.temporalGroup)],
                ]}
              />
            ))}
          </div>
          <p className="page-note">本页只读；主锚点修改需在案例包内按契约变更流程进行。</p>
        </Tabs.Content>

        <Tabs.Content value="materials">
          {materials.length === 0 ? (
            <p className="page-note">当前案例没有物料主数据。</p>
          ) : (
            <div className="grid-2">
              {materials.map((material) => (
                <DocCard
                  key={material.id}
                  title={material.displayName}
                  badge={
                    <span className="mini-pill pill-muted">
                      {materialClassLabel(material.materialClass)}
                    </span>
                  }
                  isEngineering={isEngineering}
                  raw={material}
                  rows={[
                    ['物料类别', materialClassLabel(material.materialClass)],
                    [
                      '计划产量',
                      material.plannedVolumePerPeriod === undefined
                        ? '—'
                        : `${fmt(material.plannedVolumePerPeriod, 0)} ${material.periodUnit ?? ''}`,
                    ],
                    [
                      '单件重量',
                      material.unitWeightKg === undefined ? '—' : `${fmt(material.unitWeightKg, 2)} kg`,
                    ],
                    [
                      '主观权重',
                      material.subjectiveWeight === undefined
                        ? '—'
                        : fmt(material.subjectiveWeight, 2),
                    ],
                    ['权威状态', authorityLabel(material.authorityStatus)],
                  ]}
                />
              ))}
            </div>
          )}
        </Tabs.Content>

        <Tabs.Content value="equipment">
          <div className="grid-2">
            {equipment.map((item) => (
              <DocCard
                key={item.id}
                title={item.displayName}
                badge={<span className="mini-pill pill-primary">{modeLabel(item.transportMode)}</span>}
                isEngineering={isEngineering}
                raw={item}
                rows={[
                  ['搬运方式', modeLabel(item.transportMode)],
                  [
                    '额定速度',
                    item.ratedSpeedMps === undefined ? '—' : `${fmt(item.ratedSpeedMps, 2)} m/s`,
                  ],
                  [
                    '默认载量',
                    item.defaultUnitLoad === undefined ? '—' : fmt(item.defaultUnitLoad, 1),
                  ],
                  [
                    '最小净宽 / 净高',
                    `${item.clearanceWidthM === undefined ? '—' : `${fmt(item.clearanceWidthM, 2)} m`} / ${
                      item.clearanceHeightM === undefined ? '—' : `${fmt(item.clearanceHeightM, 2)} m`
                    }`,
                  ],
                  [
                    '转弯半径',
                    item.turningRadiusM === undefined ? '—' : `${fmt(item.turningRadiusM, 2)} m`,
                  ],
                  ['可用台数', item.fleetAvailableQty === undefined ? '—' : `${item.fleetAvailableQty} 台`],
                  [
                    '成本模型',
                    item.costModel
                      ? `购置 ${fmt(item.costModel.capitalCost ?? null, 0)} 元 · 能耗 ${fmt(
                          item.costModel.energyCostPerHr ?? null,
                          0,
                        )} 元/h · 人工 ${fmt(item.costModel.laborCostPerHr ?? null, 0)} 元/h`
                      : '—',
                  ],
                  ['权威状态', authorityLabel(item.authorityStatus)],
                ]}
              />
            ))}
          </div>
        </Tabs.Content>

        <Tabs.Content value="rules">
          {rules.length === 0 ? (
            <p className="page-note">当前案例没有安全间距规则。</p>
          ) : (
            <div className="grid-2">
              {rules.map((rule) => (
                <DocCard
                  key={rule.id}
                  title={rule.displayName}
                  badge={
                    <span
                      className={`mini-pill ${rule.severity === 'hard_gate' ? 'pill-bad' : 'pill-warn'}`}
                    >
                      {severityLabel(rule.severity)}
                    </span>
                  }
                  isEngineering={isEngineering}
                  raw={rule}
                  rows={[
                    ['规则类别', ruleCategoryLabel(rule.ruleCategory)],
                    ['涉及工位', `${roleName(rule.roleARef?.id)} ↔ ${roleName(rule.roleBRef?.id)}`],
                    ['量测基准', distanceBasisLabel(rule.distanceBasis)],
                    [
                      '最小净距',
                      rule.minDistanceM === undefined ? '—' : `${fmt(rule.minDistanceM, 2)} m`,
                    ],
                    ['权威状态', authorityLabel(rule.authorityStatus)],
                    ['触发原因', rule.businessExplanation?.trigger ?? '—'],
                    ['系统处置', rule.businessExplanation?.systemAction ?? '—'],
                    ['车间处理', rule.businessExplanation?.shopfloorHandling ?? '—'],
                  ]}
                />
              ))}
            </div>
          )}
        </Tabs.Content>

        <Tabs.Content value="assumptions">
          <div className="rule-card warning">
            <div className="rule-card-head">
              <span>未批准假设</span>
              <span className="mini-pill pill-warn">仅作参考测算</span>
            </div>
            <div className="tri-part">
              <div className="k">口径说明</div>
              <div className="v">
                以下参数均为未批准规划假设，仅用于概念性测算，不得作为投资或实施依据。
              </div>
            </div>
          </div>
          <div className="grid-2">
            {assumptions.map((item, index) => (
              <DocCard
                key={item.assumptionId ?? `${item.assumptionKey}-${index}`}
                title={assumptionLabel(item.assumptionKey)}
                badge={<span className="mini-pill pill-warn">未批准假设</span>}
                isEngineering={isEngineering}
                raw={item}
                rows={[
                  ['取值', `${typeof item.value === 'number' ? fmt(item.value, 2) : (item.value ?? '—')} ${item.unit ?? ''}`],
                  ['权威状态', authorityLabel(item.authorityStatus)],
                  ['时间组', temporalLabel(item.temporalGroup)],
                  ['测算理由', item.rationale ?? '—'],
                ]}
              />
            ))}
          </div>
          <p className="page-note">
            基于未批准假设的回收期与节约额仅作参考测算；工程视角可查看假设键名与权威状态原始值。
          </p>
        </Tabs.Content>
      </Tabs.Root>
    </PageShell>
  );
}
