import * as Tabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

import type { FlowEvaluation } from '../api/types';
import { findFlowSpec, findRole, useWorkbench } from '../store/useWorkbench';
import {
  authorityLabel,
  categoryLabel,
  fmt,
  modeLabel,
  NODE_TYPE_LABEL,
  OBSTACLE_TYPE_LABEL,
  portTypeLabel,
  QUICK_EDGE_WIDTHS,
  reasonLabel,
  roleSpaceStyle,
  scenarioTypeLabel,
  temporalLabel,
  FLOW_TYPE_LABEL,
} from '../utils/labels';

function KV({ rows }: { rows: Array<[string, ReactNode]> }) {
  return (
    <div className="kv-grid">
      {rows.map(([key, value]) => (
        <div key={key} style={{ display: 'contents' }}>
          <div className="kv-k">{key}</div>
          <div className="kv-v">{value}</div>
        </div>
      ))}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="insp-section">
      <div className="insp-section-title">
        <span>{title}</span>
      </div>
      {children}
    </div>
  );
}

/** 工程页签折叠块：业务视角默认折叠，避免直出回执编号、情景 ID、分视图哈希与英文枚举 */
function TechFold({ children }: { children: ReactNode }) {
  const viewMode = useWorkbench((s) => s.viewMode);
  return (
    <details className="tech-fold" open={viewMode === 'engineering'}>
      <summary>工程原始标识（业务视角默认折叠）</summary>
      {children}
    </details>
  );
}

function FlowList({ flows, title }: { flows: FlowEvaluation[]; title: string }) {
  const select = useWorkbench((s) => s.select);
  const setHoverFlowId = useWorkbench((s) => s.setHoverFlowId);
  if (flows.length === 0) {
    return (
      <Section title={title}>
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>暂无相关流线</div>
      </Section>
    );
  }
  return (
    <Section title={title}>
      {flows.map((flow) => (
        <div
          key={flow.flowId}
          className="list-card"
          onMouseEnter={() => setHoverFlowId(flow.flowId)}
          onMouseLeave={() => setHoverFlowId(null)}
          onClick={() => select({ type: 'flow', id: flow.flowId })}
        >
          <div className="t">
            <span>{flow.displayName}</span>
            <span className={`mini-pill ${flow.reachable ? 'pill-ok' : 'pill-bad'}`}>
              {flow.reachable ? '可达' : '断路'}
            </span>
          </div>
          <div className="m">
            {`${flow.fromRoleName} → ${flow.toRoleName} · ${modeLabel(flow.transportMode)} · 强度 ${fmt(flow.intensity, 1)}`}
          </div>
        </div>
      ))}
    </Section>
  );
}

function OverviewPanel() {
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenario = useWorkbench((s) => s.scenario);
  const layout = useWorkbench((s) => s.layout);
  const evaluation = useWorkbench((s) => s.evaluation);
  const isPreview = useWorkbench((s) => s.isPreview);
  const dirty = useWorkbench((s) => s.dirty);
  const savedAt = useWorkbench((s) => s.savedAt);
  const viewMode = useWorkbench((s) => s.viewMode);

  const meta = scenario?.scenarioMeta;
  const metrics = evaluation?.receipt.metrics;
  const equipments = caseDetail?.anchors.handlingEquipmentProfiles ?? [];

  // 业务视角只显示设备中文名；工程视角附原始设备 id
  const equipmentLabel = (equipmentId: string): string => {
    const found = equipments.find((item) => item.id === equipmentId);
    if (!found) return equipmentId;
    return viewMode === 'engineering' ? `${found.displayName}（${equipmentId}）` : found.displayName;
  };

  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="案例与情景">
          <KV
            rows={[
              ['案例', String(caseDetail?.caseMeta.caseName ?? caseDetail?.caseMeta.caseId ?? '—')],
              ['情景', meta?.scenarioName ?? '—'],
              ['情景类型', scenarioTypeLabel(meta?.scenarioType)],
              ['权威状态', authorityLabel(meta?.authorityStatus)],
              ['时间组', temporalLabel(meta?.temporalGroup)],
              [
                '数据来源',
                scenario
                  ? scenario.isReadOnly
                    ? '冻结基准（只读）'
                    : '草稿工作区（可写）'
                  : '—',
              ],
            ]}
          />
        </Section>
        <Section title="布局元素统计">
          <div className="stat-mini-grid">
            <div className="stat-mini">
              <div className="l">工位</div>
              <div className="v num">{layout?.placements.length ?? 0}</div>
            </div>
            <div className="stat-mini">
              <div className="l">流线</div>
              <div className="v num">{evaluation?.flows.length ?? 0}</div>
            </div>
            <div className="stat-mini">
              <div className="l">通道节点</div>
              <div className="v num">{layout?.aisleGraph.nodes.length ?? 0}</div>
            </div>
            <div className="stat-mini">
              <div className="l">走廊</div>
              <div className="v num">{layout?.aisleGraph.edges.length ?? 0}</div>
            </div>
            <div className="stat-mini">
              <div className="l">障碍</div>
              <div className="v num">{layout?.obstacles.length ?? 0}</div>
            </div>
            <div className="stat-mini">
              <div className="l">不可达流线</div>
              <div className="v num">{evaluation?.receipt.unreachableFlows.length ?? 0}</div>
            </div>
          </div>
        </Section>
        <Section title="草稿状态">
          <KV
            rows={[
              ['当前数据', isPreview ? '草稿预览（未落盘）' : '已落盘回执'],
              ['未保存改动', dirty ? '有' : '无'],
              ['最近保存', savedAt ? new Date(savedAt).toLocaleString('zh-CN') : '—'],
            ]}
          />
        </Section>
      </Tabs.Content>

      <Tabs.Content value="metrics" className="inspector-body">
        {metrics ? (
          <>
            <Section title="搬运距离（后端回执）">
              <KV
                rows={[
                  ['实际总距 · 工艺', `${fmt(metrics.tvdActualPr, 1)} m/日`],
                  ['直线总距 · 工艺', `${fmt(metrics.tvdEuclidPr, 1)} m/日`],
                  ['实际总距 · 频次', `${fmt(metrics.tvdActualFt, 1)} m/日`],
                  ['实际总距 · 主观', `${fmt(metrics.tvdActualSu, 1)} m/日`],
                ]}
              />
            </Section>
            <Section title="通道有效性">
              <KV
                rows={[
                  ['工艺路线', `${fmt(metrics.aisleEffectivenessPrPct, 2)}%`],
                  ['起止频次', `${fmt(metrics.aisleEffectivenessFtPct, 2)}%`],
                  ['主观关系', `${fmt(metrics.aisleEffectivenessSuPct, 2)}%`],
                ]}
              />
            </Section>
            <Section title="搬运工时与车队">
              <KV
                rows={[
                  ...Object.entries(metrics.handlingHoursByEquipment).map(
                    ([key, value]) =>
                      [`工时 · ${equipmentLabel(key)}`, `${fmt(value, 2)} h`] as [string, ReactNode],
                  ),
                  ...Object.entries(metrics.requiredFleetByEquipment).map(
                    ([key, value]) =>
                      [`车队 · ${equipmentLabel(key)}`, `${fmt(value, 2)} 台`] as [string, ReactNode],
                  ),
                ]}
              />
            </Section>
            <Section title="年化运行成本">
              <KV rows={[['年化 OPEX', `${fmt(metrics.annualOpex, 2)} 元/年`]]} />
            </Section>
          </>
        ) : (
          <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>暂无评估结果</div>
        )}
      </Tabs.Content>

      <Tabs.Content value="eng" className="inspector-body">
        {evaluation ? (
          <TechFold>
            <Section title="回执标识">
              <KV
                rows={[
                  ['回执编号', <span className="mono">{evaluation.receipt.receiptId}</span>],
                  ['引擎版本', <span className="mono">{evaluation.receipt.engineVersion}</span>],
                  ['计算时间', <span className="mono">{evaluation.receipt.computedAt}</span>],
                  ['情景 ID', <span className="mono">{scenario?.scenarioId ?? '—'}</span>],
                  ['数据来源', <span className="mono">{scenario?.source ?? '—'}</span>],
                ]}
              />
            </Section>
            <Section title="分视图 SHA-256">
              <div className="code-block">
                {Object.entries(evaluation.receipt.inputHashes).map(([key, value]) => (
                  <div key={key}>
                    {key}: {value ?? 'null'}
                  </div>
                ))}
              </div>
            </Section>
          </TechFold>
        ) : null}
      </Tabs.Content>
    </>
  );
}

function RolePanel({ roleId }: { roleId: string }) {
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const layout = useWorkbench((s) => s.layout);
  const evaluation = useWorkbench((s) => s.evaluation);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const viewMode = useWorkbench((s) => s.viewMode);
  const setRolePosition = useWorkbench((s) => s.setRolePosition);
  const rotateRole = useWorkbench((s) => s.rotateRole);
  const toggleRoleLock = useWorkbench((s) => s.toggleRoleLock);

  const role = findRole(caseDetail, roleId);
  const placement = layout?.placements.find((item) => item.targetRef.id === roleId);
  const style = roleSpaceStyle(role);
  const heat = evaluation?.heatmapSummary.find((entry) => entry.roleId === roleId);
  const related = (evaluation?.flows ?? []).filter(
    (flow) => flow.fromRoleId === roleId || flow.toRoleId === roleId,
  );
  const editable = !isReadOnly && !placement?.isLocked;

  if (!placement) {
    return (
      <Tabs.Content value="basic" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>未找到该工位</div>
      </Tabs.Content>
    );
  }

  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="工位属性">
          <KV
            rows={[
              ['名称', role?.displayName ?? roleId],
              ['空间类别', style.label],
              ['朝向', `${fmt(placement.rotationDeg, 0)}°`],
              ['端口数', String(placement.ioPorts.length)],
              ['位置锁定', placement.isLocked ? '已锁定' : '未锁定'],
            ]}
          />
        </Section>
        <Section title="位置（米）">
          <div className="form-row">
            <div className="field">
              <label htmlFor="role-pos-x">X 坐标</label>
              <input
                id="role-pos-x"
                type="number"
                step={0.5}
                className="num"
                disabled={!editable}
                key={`x-${roleId}-${placement.posX}`}
                defaultValue={placement.posX}
                onBlur={(event) => {
                  const next = Number.parseFloat(event.target.value);
                  if (Number.isFinite(next) && next !== placement.posX) {
                    setRolePosition(roleId, next, placement.posY);
                  }
                }}
              />
            </div>
            <div className="field">
              <label htmlFor="role-pos-y">Y 坐标</label>
              <input
                id="role-pos-y"
                type="number"
                step={0.5}
                className="num"
                disabled={!editable}
                key={`y-${roleId}-${placement.posY}`}
                defaultValue={placement.posY}
                onBlur={(event) => {
                  const next = Number.parseFloat(event.target.value);
                  if (Number.isFinite(next) && next !== placement.posY) {
                    setRolePosition(roleId, placement.posX, next);
                  }
                }}
              />
            </div>
          </div>
          <div className="chip-row">
            <button
              type="button"
              className="chip"
              disabled={!editable}
              onClick={() => rotateRole(roleId)}
            >
              旋转 90°
            </button>
            <button
              type="button"
              className="chip"
              disabled={isReadOnly}
              onClick={() => toggleRoleLock(roleId)}
            >
              {placement.isLocked ? '解锁位置' : '锁定位置'}
            </button>
          </div>
          {isReadOnly ? (
            <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
              只读基准不可编辑，克隆为草稿后可拖动与旋转。
            </div>
          ) : null}
        </Section>
        <Section title="端口">
          {placement.ioPorts.map((port, index) => (
            <div className="list-card" key={port.portId} style={{ cursor: 'default' }}>
              <div className="t">
                <span className={viewMode === 'engineering' ? 'mono' : undefined}>
                  {viewMode === 'engineering' ? port.portId : `端口 ${index + 1}`}
                </span>
                <span className="mini-pill pill-muted">
                  {viewMode === 'engineering' ? port.portType : portTypeLabel(port.portType)}
                </span>
              </div>
              <div className="m num">
                {`局部坐标 (${fmt(port.localX, 2)}, ${fmt(port.localY, 2)}) · 法向 ${fmt(port.normalAngleDeg, 0)}°`}
              </div>
            </div>
          ))}
        </Section>
      </Tabs.Content>

      <Tabs.Content value="metrics" className="inspector-body">
        <Section title="搬运强度（后端回执）">
          {heat ? (
            <KV
              rows={[
                ['出站强度', fmt(heat.outboundIntensity, 2)],
                ['入站强度', fmt(heat.inboundIntensity, 2)],
                ['总强度', fmt(heat.totalIntensity, 2)],
                ...Object.entries(heat.byCategory).map(
                  ([key, value]) => [`按类别 · ${categoryLabel(key)}`, fmt(value, 2)] as [string, ReactNode],
                ),
              ]}
            />
          ) : (
            <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>该工位无搬运强度记录</div>
          )}
        </Section>
        <FlowList flows={related} title={`相关流线（${related.length}）`} />
      </Tabs.Content>

      <Tabs.Content value="eng" className="inspector-body">
        <TechFold>
          <Section title="主锚点标识">
            <KV
              rows={[
                ['角色 ID', <span className="mono">{roleId}</span>],
                ['角色编码', <span className="mono">{role?.roleCode ?? '—'}</span>],
                ['spaceClass', <span className="mono">{role?.spaceClass ?? '—'}</span>],
                ['权威状态', <span className="mono">{role?.authorityStatus ?? '—'}</span>],
                ['时间组', <span className="mono">{role?.temporalGroup ?? '—'}</span>],
                [
                  '能力标签',
                  <span className="mono">{(role?.capabilityTags ?? []).join(', ') || '—'}</span>,
                ],
              ]}
            />
          </Section>
          <Section title="轮廓与端口原始数据">
            <div className="code-block">
              <div>{`footprint 顶点数: ${placement.footprintPolygon.length}`}</div>
              <div>{`targetRef: ${placement.targetRef.kind}/${placement.targetRef.id}@${placement.targetRef.revision}`}</div>
              <div>
                {`ports: ${placement.ioPorts
                  .map((port) => `${port.portId}(${port.portType})`)
                  .join(', ')}`}
              </div>
            </div>
          </Section>
        </TechFold>
      </Tabs.Content>
    </>
  );
}

function FlowPanel({ flowId }: { flowId: string }) {
  const evaluation = useWorkbench((s) => s.evaluation);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const flow = evaluation?.flows.find((item) => item.flowId === flowId);
  const spec = findFlowSpec(caseDetail, flowId);

  if (!flow) {
    return (
      <Tabs.Content value="basic" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>未找到该流线</div>
      </Tabs.Content>
    );
  }

  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="流线属性">
          <KV
            rows={[
              ['名称', flow.displayName],
              ['流线类型', FLOW_TYPE_LABEL[flow.flowType] ?? flow.flowType],
              ['统计类别', categoryLabel(flow.category)],
              ['起点工位', flow.fromRoleName],
              ['终点工位', flow.toRoleName],
              ['搬运设备', flow.equipmentName ?? '—'],
              ['搬运方式', modeLabel(flow.transportMode)],
              ['强度', fmt(flow.intensity, 2)],
            ]}
          />
        </Section>
        <Section title="可达性">
          <KV
            rows={[
              [
                '状态',
                <span className={`mini-pill ${flow.reachable ? 'pill-ok' : 'pill-bad'}`}>
                  {flow.reachable ? '可达' : '路径不可达'}
                </span>,
              ],
              ['断路原因', flow.reachable ? '—' : reasonLabel(flow.reasonCode)],
            ]}
          />
        </Section>
      </Tabs.Content>

      <Tabs.Content value="metrics" className="inspector-body">
        <Section title="距离与时间（后端回执）">
          <KV
            rows={[
              ['直线距离', `${fmt(flow.euclidDistanceM, 2)} m`],
              ['实际避障距离', flow.reachable ? `${fmt(flow.actualDistanceM, 2)} m` : '—'],
              ['单趟用时', flow.reachable ? `${fmt(flow.tripTimeSec, 1)} 秒` : '—'],
              ['起点接入段', `${fmt(flow.accessStartM, 2)} m`],
              ['终点接入段', `${fmt(flow.accessEndM, 2)} m`],
            ]}
          />
        </Section>
      </Tabs.Content>

      <Tabs.Content value="eng" className="inspector-body">
        <TechFold>
          <Section title="流线标识">
            <KV
              rows={[
                ['流线 ID', <span className="mono">{flow.flowId}</span>],
                ['流线编码', <span className="mono">{flow.flowCode}</span>],
                ['flowType', <span className="mono">{flow.flowType}</span>],
                ['category', <span className="mono">{flow.category}</span>],
                ['reasonCode', <span className="mono">{flow.reasonCode ?? 'null'}</span>],
                ['起点端口', <span className="mono">{spec?.fromPortId ?? '自动回退'}</span>],
                ['终点端口', <span className="mono">{spec?.toPortId ?? '自动回退'}</span>],
              ]}
            />
          </Section>
          <Section title="路径原始数据">
            <div className="code-block">
              <div>{`nodePath: ${(flow.nodePath ?? []).join(' → ') || '—'}`}</div>
              <div>{`edgePath: ${(flow.edgePath ?? []).join(' → ') || '—'}`}</div>
              <div>{`sourceRefs: ${flow.sourceRefs.map((ref) => `${ref.kind}/${ref.id}@${ref.revision}`).join(', ')}`}</div>
            </div>
          </Section>
        </TechFold>
      </Tabs.Content>
    </>
  );
}

function EdgePanel({ edgeId }: { edgeId: string }) {
  const layout = useWorkbench((s) => s.layout);
  const evaluation = useWorkbench((s) => s.evaluation);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const toggleEdgeOneWay = useWorkbench((s) => s.toggleEdgeOneWay);
  const setEdgeWidth = useWorkbench((s) => s.setEdgeWidth);
  const edge = layout?.aisleGraph.edges.find((item) => item.edgeId === edgeId);
  const load = evaluation?.edgeLoads.find((item) => item.edgeId === edgeId);

  if (!edge) {
    return (
      <Tabs.Content value="basic" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>未找到该通道段</div>
      </Tabs.Content>
    );
  }

  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="通道段属性">
          <KV
            rows={[
              ['名称', edge.label ?? '走廊'],
              ['长度', `${fmt(edge.lengthM, 2)} m`],
              ['净宽', `${fmt(edge.widthM, 2)} m`],
              ['通行方向', edge.oneWay ? '单行' : '双向'],
              ['允许方式', edge.allowedModes.map((mode) => modeLabel(mode)).join('、')],
              ['限高', edge.heightLimitM ? `${fmt(edge.heightLimitM, 2)} m` : '—'],
            ]}
          />
        </Section>
        <Section title="草稿操作">
          <div className="chip-row">
            <button
              type="button"
              className="chip"
              disabled={isReadOnly}
              onClick={() => toggleEdgeOneWay(edgeId)}
            >
              切换单行 / 双向
            </button>
          </div>
          <div className="chip-row">
            {QUICK_EDGE_WIDTHS.map((width) => (
              <button
                key={width}
                type="button"
                className={`chip${edge.widthM === width ? ' active' : ''}`}
                disabled={isReadOnly}
                onClick={() => setEdgeWidth(edgeId, width)}
              >
                {`净宽 ${width.toFixed(1)} m`}
              </button>
            ))}
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
            窄于 2.5 m（叉车最小净宽）的走廊仅允许手推车与人行；切换后自动重算。
          </div>
          {isReadOnly ? (
            <div style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
              只读基准不可编辑。
            </div>
          ) : null}
        </Section>
      </Tabs.Content>

      <Tabs.Content value="metrics" className="inspector-body">
        <Section title="通道负荷（后端回执）">
          {load ? (
            <KV
              rows={[
                ['总车次', fmt(load.totalTrips, 1)],
                ...Object.entries(load.tripsByTransportMode).map(
                  ([mode, trips]) => [`按方式 · ${modeLabel(mode)}`, fmt(trips, 1)] as [string, ReactNode],
                ),
                ['涉及流线', `${load.flowIds.length} 条`],
              ]}
            />
          ) : (
            <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>该通道段暂无流量</div>
          )}
        </Section>
      </Tabs.Content>

      <Tabs.Content value="eng" className="inspector-body">
        <TechFold>
          <Section title="通道段标识">
            <KV
              rows={[
                ['边 ID', <span className="mono">{edge.edgeId}</span>],
                ['起点节点', <span className="mono">{edge.fromNodeId}</span>],
                ['终点节点', <span className="mono">{edge.toNodeId}</span>],
                ['costMultiplier', <span className="mono">{edge.costMultiplier}</span>],
                ['allowedModes', <span className="mono">{edge.allowedModes.join(', ')}</span>],
              ]}
            />
          </Section>
        </TechFold>
      </Tabs.Content>
    </>
  );
}

function NodePanel({ nodeId }: { nodeId: string }) {
  const layout = useWorkbench((s) => s.layout);
  const node = layout?.aisleGraph.nodes.find((item) => item.nodeId === nodeId);
  if (!node) {
    return (
      <Tabs.Content value="basic" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>未找到该通道节点</div>
      </Tabs.Content>
    );
  }
  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="通道节点属性">
          <KV
            rows={[
              ['名称', node.label ?? '通道节点'],
              ['节点类型', node.nodeType ? NODE_TYPE_LABEL[node.nodeType] ?? node.nodeType : '—'],
              ['X 坐标', `${fmt(node.x, 2)} m`],
              ['Y 坐标', `${fmt(node.y, 2)} m`],
            ]}
          />
        </Section>
      </Tabs.Content>
      <Tabs.Content value="metrics" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>
          节点本身不承载指标，请查看相连通道段的负荷。
        </div>
      </Tabs.Content>
      <Tabs.Content value="eng" className="inspector-body">
        <TechFold>
          <Section title="节点标识">
            <KV
              rows={[
                ['节点 ID', <span className="mono">{node.nodeId}</span>],
                ['nodeType', <span className="mono">{node.nodeType ?? 'null'}</span>],
                ['floorIndex', <span className="mono">{node.floorIndex ?? 'null'}</span>],
              ]}
            />
          </Section>
        </TechFold>
      </Tabs.Content>
    </>
  );
}

function ObstaclePanel({ obstacleId }: { obstacleId: string }) {
  const layout = useWorkbench((s) => s.layout);
  const obstacle = layout?.obstacles.find((item) => item.obstacleId === obstacleId);
  if (!obstacle) {
    return (
      <Tabs.Content value="basic" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>未找到该障碍</div>
      </Tabs.Content>
    );
  }
  return (
    <>
      <Tabs.Content value="basic" className="inspector-body">
        <Section title="障碍属性">
          <KV
            rows={[
              ['名称', obstacle.displayName],
              [
                '类型',
                OBSTACLE_TYPE_LABEL[obstacle.obstacleType] ?? obstacle.obstacleType,
              ],
              ['阻断搬运路径', obstacle.blocksRouting ? '是' : '否'],
              ['高度', obstacle.heightM === undefined ? '—' : `${fmt(obstacle.heightM, 2)} m`],
              ['轮廓顶点数', String(obstacle.polygon.length)],
            ]}
          />
        </Section>
      </Tabs.Content>
      <Tabs.Content value="metrics" className="inspector-body">
        <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>
          障碍物不承载指标；阻断影响体现在流线可达性与违约清单中。
        </div>
      </Tabs.Content>
      <Tabs.Content value="eng" className="inspector-body">
        <TechFold>
          <Section title="障碍标识">
            <KV
              rows={[
                ['障碍 ID', <span className="mono">{obstacle.obstacleId}</span>],
                ['obstacleType', <span className="mono">{obstacle.obstacleType}</span>],
                ['blocksRouting', <span className="mono">{String(obstacle.blocksRouting)}</span>],
              ]}
            />
          </Section>
          <Section title="轮廓坐标">
            <div className="code-block">
              {obstacle.polygon.map((point, index) => (
                <div key={index}>{`(${point.x}, ${point.y})`}</div>
              ))}
            </div>
          </Section>
        </TechFold>
      </Tabs.Content>
    </>
  );
}

export function Inspector() {
  const selection = useWorkbench((s) => s.selection);
  const inspTab = useWorkbench((s) => s.inspTab);
  const setInspTab = useWorkbench((s) => s.setInspTab);
  const inspectorCollapsed = useWorkbench((s) => s.inspectorCollapsed);
  const select = useWorkbench((s) => s.select);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const viewMode = useWorkbench((s) => s.viewMode);

  if (inspectorCollapsed) return null;

  // 业务视角副标题只显示中文元素类型；工程视角显示原始 id
  const subFor = (typeLabel: string, id: string): string =>
    viewMode === 'engineering' ? id : typeLabel;

  let title = '情景概览';
  let sub = '未选中元素';
  if (selection?.type === 'role') {
    const role = findRole(caseDetail, selection.id);
    title = role?.displayName ?? selection.id;
    sub = subFor('工位', selection.id);
  } else if (selection?.type === 'flow') {
    title = '流线详情';
    sub = subFor('流线', selection.id);
  } else if (selection?.type === 'edge') {
    title = '通道段详情';
    sub = subFor('通道段', selection.id);
  } else if (selection?.type === 'node') {
    title = '通道节点详情';
    sub = subFor('通道节点', selection.id);
  } else if (selection?.type === 'obstacle') {
    title = '障碍详情';
    sub = subFor('障碍', selection.id);
  }

  return (
    <aside className="inspector">
      <div className="inspector-head">
        <div style={{ minWidth: 0 }}>
          <div className="inspector-title">{title}</div>
          <div className="inspector-sub">{sub}</div>
        </div>
        {selection ? (
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => select(null)}
          >
            取消选中
          </button>
        ) : null}
      </div>

      <Tabs.Root
        value={inspTab}
        onValueChange={setInspTab}
        style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}
      >
        <Tabs.List className="inspector-tabs">
          <Tabs.Trigger
            value="basic"
            className={`insp-tab${inspTab === 'basic' ? ' active' : ''}`}
          >
            基础
          </Tabs.Trigger>
          <Tabs.Trigger
            value="metrics"
            className={`insp-tab${inspTab === 'metrics' ? ' active' : ''}`}
          >
            指标
          </Tabs.Trigger>
          <Tabs.Trigger value="eng" className={`insp-tab${inspTab === 'eng' ? ' active' : ''}`}>
            工程
          </Tabs.Trigger>
        </Tabs.List>

        {!selection ? <OverviewPanel /> : null}
        {selection?.type === 'role' ? <RolePanel roleId={selection.id} /> : null}
        {selection?.type === 'flow' ? <FlowPanel flowId={selection.id} /> : null}
        {selection?.type === 'edge' ? <EdgePanel edgeId={selection.id} /> : null}
        {selection?.type === 'node' ? <NodePanel nodeId={selection.id} /> : null}
        {selection?.type === 'obstacle' ? <ObstaclePanel obstacleId={selection.id} /> : null}
      </Tabs.Root>
    </aside>
  );
}
