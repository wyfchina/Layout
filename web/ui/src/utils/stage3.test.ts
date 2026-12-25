import { describe, expect, it } from 'vitest';

import {
  ackActionLabel,
  barPercent,
  capacitySourceLabel,
  conflictTypeLabel,
  evidenceText,
  gateBannerText,
  gateStatusLabel,
  governanceModuleLabel,
  gradeTone,
  jobStatusLabel,
  parseMultipliers,
  peakFactorSourceLabel,
} from './labels';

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
