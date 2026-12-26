/**
 * 阶段 4B-2 前端纯函数单测：求解后端中文标签、fallbackReason 脱敏、
 * 最优性间隙百分比格式化、回传告警中文映射、回传表单组装与文件前置校验。
 */

import { describe, expect, it } from 'vitest';

import type { SolverCapabilities } from '../api/types';
import {
  bestBoundText,
  buildHexalyImportForm,
  fallbackReasonText,
  HEXALY_MAX_BYTES,
  importWarningTitle,
  mipBackendLabel,
  mipGapText,
  primaryProvenRound,
  readPathLabel,
  solverBackendLabel,
  solverCapabilityBadge,
  validateHexalyFile,
} from './stage4b';

describe('求解后端与回退原因（业务视角脱敏）', () => {
  it('后端枚举一律映射为中文标签，不直出英文标识', () => {
    expect(solverBackendLabel('gurobi')).toBe('Gurobi 商业求解器');
    expect(solverBackendLabel('ortools_cp_sat')).toBe('内置开源求解器');
    expect(solverBackendLabel('ortools_cp_sat_fallback')).toBe('内置开源求解器（自动回退）');
    expect(solverBackendLabel(null)).toBe('—');
    // 未登记的后端不得原样漏出英文枚举
    expect(solverBackendLabel('some_unknown_backend')).toBe('内置求解器');
    expect(solverBackendLabel('some_unknown_backend')).not.toContain('_');
  });

  it('求解后端三选一给出中文标签', () => {
    expect(mipBackendLabel('auto')).toBe('自动优先（推荐）');
    expect(mipBackendLabel('gurobi')).toBe('Gurobi');
    expect(mipBackendLabel('ortools')).toBe('内置开源求解器');
    expect(mipBackendLabel(null)).toBe('—');
  });

  it('fallbackReason 给出友好中文，且绝不直出英文原因码', () => {
    expect(fallbackReasonText(null)).toBeNull();
    expect(fallbackReasonText('GUROBI_LICENSE_ERROR')).toBe(
      '当前环境未检测到可用商业授权，已自动回退至内置开源求解器。',
    );
    expect(fallbackReasonText('GUROBI_NOT_INSTALLED')).toContain('内置开源求解器');
    expect(fallbackReasonText('EXPLICIT_ORTOOLS')).toBe('已按您的选择使用内置开源求解器。');
    expect(fallbackReasonText('GUROBI_RUNTIME_ERROR:SomeError')).toContain('运行异常');
    for (const reason of [
      'GUROBI_LICENSE_ERROR',
      'GUROBI_NOT_INSTALLED',
      'EXPLICIT_ORTOOLS',
      'GUROBI_RUNTIME_ERROR:SomeError',
      'GUROBI_UNAVAILABLE',
      'SOMETHING_ELSE',
    ]) {
      const text = fallbackReasonText(reason) ?? '';
      expect(text).not.toMatch(/[A-Z_]{4,}/);
    }
  });

  it('能力徽标：有授权给出版本号，无授权给出内置求解器说明', () => {
    const withGurobi: SolverCapabilities = {
      cpSat: { available: true },
      gurobi: { available: true, version: '12.0.0', reason: null },
      localSearch: { available: true },
      hexalyExcelExport: { available: true },
    };
    expect(solverCapabilityBadge(withGurobi)).toEqual({
      tone: 'ok',
      text: '精确整数求解：Gurobi 12.0.0 可用',
    });

    const withoutGurobi: SolverCapabilities = {
      cpSat: { available: true },
      gurobi: { available: false, version: null, reason: 'GUROBI_NOT_INSTALLED' },
      localSearch: { available: true },
      hexalyExcelExport: { available: true },
    };
    const badge = solverCapabilityBadge(withoutGurobi);
    expect(badge.tone).toBe('muted');
    expect(badge.text).toBe('精确整数求解：自动使用内置开源求解器');
    expect(badge.text).not.toContain('GUROBI');

    expect(solverCapabilityBadge(null).tone).toBe('muted');
  });
});

describe('最优性间隙与理论下界格式化', () => {
  it('间隙为 0 时标注已证最优，其余按百分比展示', () => {
    expect(mipGapText(0)).toBe('0.00%（已证最优）');
    expect(mipGapText(0.0125)).toBe('1.25%');
    expect(mipGapText(null)).toBe('—');
    expect(mipGapText(undefined)).toBe('—');
    expect(mipGapText(Number.NaN)).toBe('—');
  });

  it('理论下界缺失时显示破折号，不做任何二次推算', () => {
    expect(bestBoundText(3160)).toBe('3,160.00');
    expect(bestBoundText(null)).toBe('—');
    expect(bestBoundText(undefined)).toBe('—');
  });

  it('求解质量取第 1 轮全局最优，不取后续加割轮次（防回归）', () => {
    const rounds = [
      { round: 1, bestBound: 4129.507, mipGap: 0.0015 },
      { round: 2, bestBound: 4462.174, mipGap: 0.0742 },
      { round: 3, bestBound: 5196.475, mipGap: 0.2038 },
    ];
    const proven = primaryProvenRound(rounds);
    expect(proven?.bestBound).toBe(4129.507);
    expect(proven?.bestBound).not.toBe(5196.475);
    expect(proven?.round).toBe(1);
  });
});

describe('回传告警与读值路径中文映射', () => {
  it('SOURCE_HASH_MISMATCH 映射为中文标题，未登记告警码不直出英文', () => {
    expect(importWarningTitle({ code: 'SOURCE_HASH_MISMATCH', message: 'x' })).toBe('来源指纹不一致');
    expect(importWarningTitle({ code: 'OTHER_CODE', message: 'x' })).toBe('回传提示');
  });

  it('读值路径映射为中文说明', () => {
    expect(readPathLabel('import_table')).toBe('回传导入表');
    expect(readPathLabel('decision_cells')).toBe('决策格（自动兜底）');
    expect(readPathLabel(null)).toBe('—');
  });
});

describe('回传文件前置校验', () => {
  it('仅接受 .xlsx 且不超过 10 MB', () => {
    expect(validateHexalyFile(null)).toContain('请先选择');
    expect(validateHexalyFile({ name: 'plan.xls', size: 1024 })).toContain('.xlsx');
    expect(validateHexalyFile({ name: 'plan.csv', size: 1024 })).toContain('.xlsx');
    expect(validateHexalyFile({ name: 'plan.xlsx', size: HEXALY_MAX_BYTES + 1 })).toContain('10 MB');
    expect(validateHexalyFile({ name: 'plan.XLSX', size: 19441 })).toBeNull();
  });
});

describe('回传表单组装（solverOptOverride 仅在借用配置时附带）', () => {
  const file = new File([new Uint8Array([1, 2, 3])], 'plan.xlsx', {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });

  it('预检模式只带 file 与 dryRun，不附带草稿字段', () => {
    const form = buildHexalyImportForm({ file, dryRun: true });
    expect(form.get('dryRun')).toBe('true');
    expect(form.get('file')).toBeInstanceOf(File);
    expect(form.get('newScenarioId')).toBeNull();
    expect(form.get('scenarioName')).toBeNull();
    expect(form.get('solverOptOverride')).toBeNull();
  });

  it('落盘模式附带草稿编号与名称', () => {
    const form = buildHexalyImportForm({
      file,
      dryRun: false,
      newScenarioId: 's01_baseline-hexaly',
      scenarioName: 's01（Excel 回传）',
    });
    expect(form.get('dryRun')).toBe('false');
    expect(form.get('newScenarioId')).toBe('s01_baseline-hexaly');
    expect(form.get('scenarioName')).toBe('s01（Excel 回传）');
  });

  it('借用配置时把求解视图序列化为 JSON 字符串', () => {
    const override = { viewDomain: 'solver_opt', solverMethod: 'qap_cp_sat' };
    const form = buildHexalyImportForm({ file, dryRun: true, solverOptOverride: override });
    expect(form.get('solverOptOverride')).toBe(JSON.stringify(override));
    expect(JSON.parse(String(form.get('solverOptOverride')))).toEqual(override);
  });

  it('空串 / null / undefined 一律不附带该字段（沿用情景自带 solver_opt）', () => {
    expect(buildHexalyImportForm({ file, dryRun: true, solverOptOverride: '   ' }).get('solverOptOverride')).toBeNull();
    expect(buildHexalyImportForm({ file, dryRun: true, solverOptOverride: null }).get('solverOptOverride')).toBeNull();
    expect(buildHexalyImportForm({ file, dryRun: true }).get('solverOptOverride')).toBeNull();
  });
});
