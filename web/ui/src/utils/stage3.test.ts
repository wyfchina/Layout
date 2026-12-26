import { describe, expect, it } from 'vitest';

import type { Layout2D } from '../api/types';
import {
  TECH_WARNING_TOKENS,
  ackActionLabel,
  barPercent,
  businessText,
  businessWarningText,
  capacitySourceLabel,
  conflictTypeLabel,
  countReceiptViolations,
  edgeDisplayName,
  evidenceText,
  gateBannerText,
  gateStatusLabel,
  governanceModuleLabel,
  gradeTone,
  jobStatusLabel,
  kpiDistanceSub,
  parseMultipliers,
  peakFactorSourceLabel,
  warningsSummaryText,
} from './labels';
import { canSaveState } from './saveGuard';

describe('阶段 3B 中文标签映射', () => {
  it('任务状态、门控状态、处置动作与模块名均给出中文口径', () => {
    expect(jobStatusLabel('running')).toBe('求解中');
    expect(jobStatusLabel('failed')).toBe('未找到可行解');
    expect(jobStatusLabel(null)).toBe('—');
    expect(gateStatusLabel('cleared')).toBe('已签认放行');
    expect(gateStatusLabel(undefined)).toBe('未审查');
    expect(ackActionLabel('waive_with_evidence')).toBe('凭依据豁免');
    expect(ackActionLabel('unknown_action')).toBe('unknown_action');
    expect(governanceModuleLabel('adversarial')).toBe('对抗式前提证伪');
  });

  it('冲突类型、容量口径与尖峰系数来源给出中文口径', () => {
    expect(conflictTypeLabel('mixed_traffic')).toBe('人车混行');
    expect(conflictTypeLabel('counter_flow')).toBe('双向对冲');
    expect(capacitySourceLabel('default_reference')).toBe('按净宽默认参考');
    expect(capacitySourceLabel('des_sim')).toBe('仿真视图给定');
    expect(peakFactorSourceLabel('assumptions.json:conceptualPeakFactor')).toBe(
      '概念性高峰尖峰系数（未批准假设）',
    );
    expect(peakFactorSourceLabel('request_override')).toBe('本次请求显式覆盖');
  });
});

describe('阶段 3B 分级与进度条', () => {
  it('拥堵与负荷分级映射到语义色调', () => {
    expect(gradeTone('green')).toBe('ok');
    expect(gradeTone('normal')).toBe('ok');
    expect(gradeTone('amber')).toBe('warn');
    expect(gradeTone('approaching')).toBe('warn');
    expect(gradeTone('red')).toBe('bad');
    expect(gradeTone('over')).toBe('bad');
    expect(gradeTone('unknown')).toBe('muted');
    expect(gradeTone(null)).toBe('muted');
  });

  it('进度条宽度裁剪到 0–100，缺失值按 0 处理', () => {
    expect(barPercent(0.59375)).toBeCloseTo(59.375, 6);
    expect(barPercent(1.4)).toBe(100);
    expect(barPercent(-0.2)).toBe(0);
    expect(barPercent(null)).toBe(0);
    expect(barPercent(undefined, 0)).toBe(0);
    expect(barPercent(2, 4)).toBe(50);
  });
});

describe('阶段 3B 产量倍率解析', () => {
  it('支持逗号、中文逗号与空格分隔，去重并升序', () => {
    expect(parseMultipliers('1.5, 0.8，1.0  1.2')).toEqual({
      values: [0.8, 1, 1.2, 1.5],
      error: null,
    });
    expect(parseMultipliers('1.0,1.0')).toEqual({ values: [1], error: null });
  });

  it('非法输入返回中文错误且不返回数值', () => {
    expect(parseMultipliers('')).toEqual({ values: [], error: '请至少填写一个产量倍率' });
    expect(parseMultipliers('0.8,abc').error).toContain('abc');
    expect(parseMultipliers('0').error).toContain('0');
    expect(parseMultipliers('-1').error).toContain('-1');
    const tooMany = Array.from({ length: 9 }, (_, i) => String(i + 1)).join(',');
    expect(parseMultipliers(tooMany).error).toBe('倍率最多 8 档');
  });
});

describe('阶段 3B 治理证据与门控横幅', () => {
  it('证据项按中文单位展示，整数不带小数', () => {
    expect(evidenceText({ label: '实测值', value: 4218.7259, unit: 'm' })).toBe('实测值：4,218.73 m');
    expect(evidenceText({ label: '回收期', value: 14.83, unit: 'year' })).toBe('回收期：14.83 年');
    expect(evidenceText({ label: '条数', value: 5, unit: 'count' })).toBe('条数：5 个');
    expect(evidenceText({ label: '口径', value: 'des_sim', unit: 'enum' })).toBe('口径：des_sim');
  });

  it('业务视角翻译内部键名与枚举并隐藏纯工程口径行，工程视角保留原文', () => {
    const business = { business: true };
    expect(evidenceText({ label: '审批状态', value: 'candidate_not_approved', unit: 'enum' }, business)).toBe(
      '审批状态：候选未批准',
    );
    expect(evidenceText({ label: '审批状态', value: 'approved', unit: 'enum' }, business)).toBe('审批状态：已批准');
    expect(evidenceText({ label: '检查范围', value: 'anchors.materialFlowSpecs', unit: 'enum' }, business)).toBe(
      '检查范围：主锚点物料流线清单',
    );
    expect(evidenceText({ label: '仿真视图', value: 'views/des_sim.json', unit: 'enum' }, business)).toBe(
      '仿真视图：离散事件仿真视图',
    );
    // 纯工程口径行（假设键名）与未登记的内部标识在业务视角隐藏
    expect(evidenceText({ label: '假设键名', value: 'conceptualRelocationCapex', unit: 'enum' }, business)).toBeNull();
    expect(evidenceText({ label: '口径', value: 'des_sim', unit: 'enum' }, business)).toBeNull();
    // 中文值与数值证据不受影响
    expect(evidenceText({ label: '视图状态', value: '缺失', unit: 'enum' }, business)).toBe('视图状态：缺失');
    expect(evidenceText({ label: '实测值', value: 4218.7259, unit: 'm' }, business)).toBe('实测值：4,218.73 m');
    // 工程视角原样输出，供实施与审计核对
    const engineering = { business: false };
    expect(evidenceText({ label: '审批状态', value: 'candidate_not_approved', unit: 'enum' }, engineering)).toBe(
      '审批状态：candidate_not_approved',
    );
    expect(evidenceText({ label: '假设键名', value: 'conceptualRelocationCapex', unit: 'enum' }, engineering)).toBe(
      '假设键名：conceptualRelocationCapex',
    );
  });

  it('门控横幅覆盖未审查 / 待签认 / 已放行 / 已过期四种状态', () => {
    const none = gateBannerText({
      hasReview: false,
      gateStatus: null,
      isStale: false,
      mandatoryCount: 0,
      acknowledgedCount: 0,
    });
    expect(none.tone).toBe('muted');
    expect(none.title).toBe('未审查');

    const pending = gateBannerText({
      hasReview: true,
      gateStatus: 'pending',
      isStale: false,
      mandatoryCount: 5,
      acknowledgedCount: 2,
    });
    expect(pending.tone).toBe('warn');
    expect(pending.title).toBe('待逐条回应必答项（2/5）');

    const cleared = gateBannerText({
      hasReview: true,
      gateStatus: 'cleared',
      isStale: false,
      mandatoryCount: 5,
      acknowledgedCount: 5,
    });
    expect(cleared.tone).toBe('ok');
    expect(cleared.title).toBe('已签认放行');

    const stale = gateBannerText({
      hasReview: true,
      gateStatus: 'pending',
      isStale: true,
      mandatoryCount: 5,
      acknowledgedCount: 5,
    });
    expect(stale.tone).toBe('bad');
    expect(stale.title).toContain('旧签认已过期');
  });
});

describe('第三方审计 P1-01：KPI 基线副文案判定', () => {
  it('对比表尚未包含该行时绝不返回「当前情景为对比基线」', () => {
    const sub = kpiDistanceSub({
      previewNote: null,
      baselineScenarioId: 's01_baseline',
      scenarioId: 's01_baseline-opt-1',
      deltaTvdActualPrPct: null,
    });
    expect(sub).toBe('对比结果更新中');
    expect(sub).not.toBe('当前情景为对比基线');
  });

  it('仅在 baselineScenarioId === scenarioId 时返回「当前情景为对比基线」', () => {
    expect(
      kpiDistanceSub({
        previewNote: null,
        baselineScenarioId: 's01_baseline',
        scenarioId: 's01_baseline',
        deltaTvdActualPrPct: null,
      }),
    ).toBe('当前情景为对比基线');
    expect(
      kpiDistanceSub({
        previewNote: null,
        baselineScenarioId: null,
        scenarioId: 's01_baseline',
        deltaTvdActualPrPct: null,
      }),
    ).toBe('对比结果更新中');
  });

  it('预览提示优先；对比行有值时给出「较基线 ±X%」', () => {
    expect(
      kpiDistanceSub({
        previewNote: '草稿预览（未落盘）',
        baselineScenarioId: 's01_baseline',
        scenarioId: 's01_baseline',
        deltaTvdActualPrPct: -27.76,
      }),
    ).toBe('草稿预览（未落盘）');
    const delta = kpiDistanceSub({
      previewNote: null,
      baselineScenarioId: 's01_baseline',
      scenarioId: 's01_baseline-opt-1',
      deltaTvdActualPrPct: -27.76,
    });
    expect(delta.startsWith('较基线')).toBe(true);
    expect(delta).toContain('27.76');
  });
});

describe('第三方审计 P1-02：业务视角提示脱敏', () => {
  const ctx = {
    roleNameById: { 'role-cnc-02': 'CNC 铣削 2 号', 'role-asm-01': '总装 1 号' },
    slotLabelById: { 'slot-e-n2': '候选位置 2' },
    equipmentNameById: { 'eqp-forklift-01': '叉车 1 号' },
    flows: [{ flowId: 'flow-pr-02a', displayName: '主轴件工艺路线' }],
  };

  const RAW = [
    '静态排除：role-cnc-02 → slot-e-n2 @ 90°（旋转后外包框宽度超出槽位 maxWidthM）。',
    '静态排除：role-cnc-02 → slot-e-n2 @ 0°（旋转后外包框长度超出槽位 maxLengthM）。',
    '静态排除：role-asm-01 → slot-e-n2 @ 0°（工位能力标签与槽位 allowedCapabilities 无交集）。',
    '静态排除：role-cnc-02 → slot-e-n2 @ 180°（违反 hard_gate 净距规则 rule-safe-01（对固定工位 role-asm-01））。',
    '规则 rule-safe-02 的目标槽位未在平面图中放置，已跳过净距校验。',
    '基于未批准假设：尖峰系数 1.35 取自 assumptions.json 的 conceptualPeakFactor（authorityStatus=candidate_not_approved），待实测班次到发曲线确认。',
    '情景缺少 views/des_sim.json：已回退到 case.yaml 的 periodWorkHours、assumptions.json 的 conceptualPeakFactor 与按净宽给出的默认参考通行能力。',
    'des_sim.json 的 shiftCalendar 无有效班次工时，已回退到 case.yaml 的 periodWorkHours。',
    '设备 eqp-forklift-09 未在主锚点中登记，已忽略。',
  ];

  it('业务视角输出对全部审计技术标识命中为 0', () => {
    for (const raw of RAW) {
      const out = businessWarningText(raw, ctx);
      for (const token of TECH_WARNING_TOKENS) {
        expect(out).not.toContain(token);
      }
    }
  });

  it('业务视角改写为中文业务表述并保留工位 / 槽位中文名', () => {
    const width = businessWarningText(RAW[0], ctx);
    expect(width).toContain('「CNC 铣削 2 号」');
    expect(width).toContain('候选位置 2');
    expect(width).toContain('旋转后占地宽度超出该位置允许的宽度');

    const gate = businessWarningText(RAW[3], ctx);
    expect(gate).toContain('违反安全净距硬性规则');
    expect(gate).toContain('「总装 1 号」');

    const note = businessWarningText(RAW[5], ctx);
    expect(note).toContain('概念性高峰尖峰系数');
    expect(note).toContain('审批状态：候选未批准');

    const missingView = businessWarningText(RAW[6], ctx);
    expect(missingView).toContain('高峰仿真视图');
    expect(missingView).toContain('周期工时');
  });

  it('未登记的内部 id 兜底为中文口径，不泄漏英文标识', () => {
    const out = businessWarningText('静态排除：role-zzz-99 → slot-x-01 @ 0°（外轮廓越出厂房边界）。', ctx);
    expect(out).not.toContain('role-');
    expect(out).not.toContain('slot-');
    expect(out).toContain('某工位');
    expect(out).toContain('某候选位置');
  });

  it('折叠摘要区分静态排除与其他提示', () => {
    expect(warningsSummaryText(['静态排除：a', '静态排除：b'])).toContain('已自动排除 2 项');
    expect(warningsSummaryText(['其他提示'])).toContain('共 1 条提示');
    expect(warningsSummaryText(['静态排除：a', '其他提示'])).toContain('另有 1 条其他提示');
    expect(warningsSummaryText([])).toBe('无提示');
  });
});

describe('第三方审计 P2-01/02：保存前置守卫', () => {
  const base = {
    caseId: 'bm_mfg_wh_01',
    scenarioId: 's01_baseline-opt-1',
    hasLayout: true,
    isReadOnly: false,
    dirty: true,
    saving: false,
    mutating: false,
  };

  it('条件齐备时允许保存', () => {
    expect(canSaveState(base)).toBe(true);
  });

  it('只读基准、无未保存改动、保存中、元素增删中均不可保存', () => {
    expect(canSaveState({ ...base, isReadOnly: true })).toBe(false);
    expect(canSaveState({ ...base, dirty: false })).toBe(false);
    expect(canSaveState({ ...base, saving: true })).toBe(false);
    expect(canSaveState({ ...base, mutating: true })).toBe(false);
    expect(canSaveState({ ...base, hasLayout: false })).toBe(false);
    expect(canSaveState({ ...base, caseId: null })).toBe(false);
    expect(canSaveState({ ...base, scenarioId: null })).toBe(false);
  });
});

function makeEdgeLayout(): Layout2D {
  return {
    viewDomain: 'layout_2d',
    schemaVersion: '1.0.0',
    coordinateSystem: {
      unit: 'm',
      handedness: 'right',
      rotationPositive: 'ccw',
      originLabel: '厂房左下角',
    },
    floorBoundary: [
      { x: 0, y: 0 },
      { x: 40, y: 0 },
      { x: 40, y: 24 },
      { x: 0, y: 24 },
    ],
    obstacles: [],
    placements: [],
    aisleGraph: {
      nodes: [
        { nodeId: 'n1', label: '西门', x: 2, y: 12, nodeType: 'door' },
        { nodeId: 'n2', label: '中段交叉口', x: 20, y: 12, nodeType: 'intersection' },
        { nodeId: 'n3', label: '东门', x: 38, y: 12, nodeType: 'door' },
        { nodeId: 'n4', x: 30, y: 4, nodeType: 'door' },
        { nodeId: 'n5', x: 34, y: 4, nodeType: 'door' },
      ],
      edges: [
        {
          edgeId: 'e1',
          label: '西段主通道',
          fromNodeId: 'n1',
          toNodeId: 'n2',
          lengthM: 18,
          widthM: 3,
          allowedModes: ['forklift'],
          oneWay: false,
          costMultiplier: 1,
        },
        {
          edgeId: 'e2',
          fromNodeId: 'n2',
          toNodeId: 'n3',
          lengthM: 18,
          widthM: 3,
          allowedModes: ['forklift'],
          oneWay: false,
          costMultiplier: 1,
        },
        {
          edgeId: 'e3',
          fromNodeId: 'n4',
          toNodeId: 'n5',
          lengthM: 4,
          widthM: 2,
          allowedModes: ['manual_cart'],
          oneWay: false,
          costMultiplier: 1,
        },
        {
          edgeId: 'e4',
          label: 'aisle_x',
          fromNodeId: 'n4',
          toNodeId: 'n5',
          lengthM: 4,
          widthM: 2,
          allowedModes: ['manual_cart'],
          oneWay: false,
          costMultiplier: 1,
        },
      ],
    },
  };
}

describe('第三方审计 P1-01：回执违约三值计数纯函数', () => {
  it('hard_gate / 非 hard_gate / 不可达流线三项分别统计，与主画布逐位一致', () => {
    const counts = countReceiptViolations({
      violations: [
        { severity: 'hard_gate' },
        { severity: 'warning' },
        { severity: 'hard_gate' },
        { severity: 'info' },
      ],
      unreachableFlows: [{ flowId: 'f1' }, { flowId: 'f2' }],
    });
    expect(counts.hardGateViolations).toBe(2);
    expect(counts.warningViolations).toBe(2);
    expect(counts.unreachableFlows).toBe(2);
  });

  it('空回执与缺失字段一律按 0 处理', () => {
    expect(countReceiptViolations(null)).toEqual({
      hardGateViolations: 0,
      warningViolations: 0,
      unreachableFlows: 0,
    });
    expect(countReceiptViolations({})).toEqual({
      hardGateViolations: 0,
      warningViolations: 0,
      unreachableFlows: 0,
    });
    expect(countReceiptViolations({ violations: [], unreachableFlows: [] })).toEqual({
      hardGateViolations: 0,
      warningViolations: 0,
      unreachableFlows: 0,
    });
  });
});

describe('第三方审计 P1-02：通道段业务可读名称', () => {
  const layout = makeEdgeLayout();

  it('优先边中文 label，无 label 时用两端节点中文 label 组合', () => {
    expect(edgeDisplayName(layout, 'e1')).toBe('西段主通道');
    expect(edgeDisplayName(layout, 'e2')).toBe('中段交叉口—东门 走廊段');
  });

  it('纯 ASCII label 不作为业务名，回退到通道列表稳定序号', () => {
    expect(edgeDisplayName(layout, 'e3')).toBe('通道段 #3');
    expect(edgeDisplayName(layout, 'e4')).toBe('通道段 #4');
  });

  it('未知边与空布局回退「未命名走廊」，绝不暴露内部编号', () => {
    expect(edgeDisplayName(layout, 'e-unknown')).toBe('未命名走廊');
    expect(edgeDisplayName(null, 'e1')).toBe('未命名走廊');
    for (const edgeId of ['e1', 'e2', 'e3', 'e4']) {
      expect(edgeDisplayName(layout, edgeId)).not.toMatch(/^e-/);
    }
  });
});

describe('第三方审计 P1-03：业务视角残余通道编号与搬运枚举兜底', () => {
  it('旧历史审查记录中的 e-* 与英文搬运枚举在业务视角 0 泄漏', () => {
    const out = businessText('通道 e2 高负荷，混行 forklift / manual_cart。', {
      layout: makeEdgeLayout(),
    });
    expect(out).not.toContain('e2');
    expect(out).not.toContain('forklift');
    expect(out).not.toContain('manual_cart');
    expect(out).toContain('中段交叉口—东门 走廊段');
    expect(out).toContain('叉车');
    expect(out).toContain('手推车');
  });

  it('独立枚举词照常中文化，ID 内嵌片段绝不误改写', () => {
    const out = businessText('设备 eqp-forklift-09 未登记；混行 forklift / manual_cart。', {});
    expect(out).toContain('eqp-forklift-09');
    expect(out).toContain('叉车');
    expect(out).toContain('手推车');
    expect(out).not.toMatch(/(^|[^A-Za-z0-9_-])(forklift|manual_cart)(?![A-Za-z0-9_-])/);
  });
});
