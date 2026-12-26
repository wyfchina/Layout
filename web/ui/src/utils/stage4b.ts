/**
 * 阶段 4B-2 前端纯函数：求解后端中文标签、回退原因脱敏、最优性间隙格式化、
 * 回传告警中文映射、回传表单组装与文件前置校验。
 * 全部为纯函数（便于 vitest 直接覆盖）；工程视角一律保留原文供实施与审计核对。
 */

import type { HexalyImportWarning, MipBackend, SolverCapabilities, SolverStatsRound } from '../api/types';

/** #18 求解后端三选一 → 中文标签 */
export const MIP_BACKEND_LABEL: Record<MipBackend, string> = {
  auto: '自动优先（推荐）',
  gurobi: 'Gurobi',
  ortools: '内置开源求解器',
};

export function mipBackendLabel(backend: MipBackend | null | undefined): string {
  if (!backend) return '—';
  return MIP_BACKEND_LABEL[backend] ?? backend;
}

/** solverStats.backend → 业务视角中文标签（工程视角另行显示原始枚举） */
export const SOLVER_BACKEND_LABEL: Record<string, string> = {
  gurobi: 'Gurobi 商业求解器',
  ortools_cp_sat: '内置开源求解器',
  ortools_cp_sat_fallback: '内置开源求解器（自动回退）',
  tabu_search: '禁忌搜索（内置）',
  simulated_annealing: '模拟退火（内置）',
};

export function solverBackendLabel(backend: string | null | undefined): string {
  if (!backend) return '—';
  return SOLVER_BACKEND_LABEL[backend] ?? '内置求解器';
}

/**
 * solverStats.fallbackReason → 业务视角友好中文（工程视角显示原始枚举）。
 * 未登记的原因码一律给出通用回退说明，绝不直出英文枚举。
 */
export function fallbackReasonText(reason: string | null | undefined): string | null {
  if (!reason) return null;
  if (reason === 'EXPLICIT_ORTOOLS') return '已按您的选择使用内置开源求解器。';
  if (reason === 'GUROBI_NOT_INSTALLED' || reason === 'GUROBI_LICENSE_ERROR') {
    return '当前环境未检测到可用商业授权，已自动回退至内置开源求解器。';
  }
  if (reason === 'GUROBI_UNAVAILABLE') {
    return '当前环境未检测到可用商业授权，已自动回退至内置开源求解器。';
  }
  if (reason.startsWith('GUROBI_RUNTIME_ERROR')) {
    return '商业求解器运行异常，已自动回退至内置开源求解器。';
  }
  return '当前环境未检测到可用商业授权，已自动回退至内置开源求解器。';
}

/** 最优性间隙（0–1 比例）→ 中文百分比；0 视为已证最优 */
export function mipGapText(gap: number | null | undefined): string {
  if (gap === null || gap === undefined || Number.isNaN(gap)) return '—';
  const pct = gap * 100;
  const text = `${pct.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
  return Math.abs(gap) <= 1e-9 ? `${text}（已证最优）` : text;
}

/** 理论下界格式化（缺失返回破折号，不做任何二次推算） */
export function bestBoundText(bound: number | null | undefined): string {
  if (bound === null || bound === undefined || Number.isNaN(bound)) return '—';
  return bound.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function isNumeric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * 求解质量取轮次：按正序取第一个含数值型 bestBound 或 mipGap 的轮次。
 * 即第 1 轮全局无排除割的轮次（不取后续加割轮次），用于证明最优性。
 */
export function primaryProvenRound(
  rounds: SolverStatsRound[] | null | undefined,
): SolverStatsRound | null {
  if (!rounds || rounds.length === 0) return null;
  return rounds.find((item) => isNumeric(item.bestBound) || isNumeric(item.mipGap)) ?? null;
}

/** #35 能力探测 → 能力状态徽标文案与色调 */
export function solverCapabilityBadge(caps: SolverCapabilities | null): {
  tone: 'ok' | 'muted';
  text: string;
} {
  const gurobi = caps?.gurobi;
  if (gurobi?.available) {
    return {
      tone: 'ok',
      text: `精确整数求解：Gurobi ${gurobi.version ?? ''} 可用`.replace('  ', ' ').trim(),
    };
  }
  return { tone: 'muted', text: '精确整数求解：自动使用内置开源求解器' };
}

/** #37 回传告警码 → 业务视角中文标题（工程视角保留原始 code） */
export const IMPORT_WARNING_LABEL: Record<string, string> = {
  SOURCE_HASH_MISMATCH: '来源指纹不一致',
};

export function importWarningTitle(warning: HexalyImportWarning): string {
  return IMPORT_WARNING_LABEL[warning.code] ?? '回传提示';
}

/** #37 readPath → 业务视角中文说明 */
export const READ_PATH_LABEL: Record<string, string> = {
  import_table: '回传导入表',
  decision_cells: '决策格（自动兜底）',
};

export function readPathLabel(readPath: string | null | undefined): string {
  if (!readPath) return '—';
  return READ_PATH_LABEL[readPath] ?? '回传工作簿';
}

/** 回传文件大小上限（与后端 10 MB 门禁一致） */
export const HEXALY_MAX_BYTES = 10 * 1024 * 1024;

/** 回传文件前置校验：仅 .xlsx 且 ≤ 10 MB；返回中文错误或 null */
export function validateHexalyFile(file: { name: string; size: number } | null): string | null {
  if (!file) return '请先选择要回传的 .xlsx 工作簿。';
  if (!/\.xlsx$/i.test(file.name)) return '仅支持 .xlsx 工作簿（.xls / .csv 无法回传）。';
  if (file.size > HEXALY_MAX_BYTES) return '文件超过 10 MB 上限，请确认导出的是 6 页签求解工作簿。';
  return null;
}

export interface HexalyImportFormOptions {
  file: File;
  dryRun: boolean;
  newScenarioId?: string | null;
  scenarioName?: string | null;
  /** 借用配置：对象或已序列化的 JSON 字符串；为空则不附带该字段（沿用情景自带 solver_opt） */
  solverOptOverride?: unknown;
}

/**
 * #37 回传表单组装：file / dryRun / newScenarioId? / scenarioName? / solverOptOverride?。
 * solverOptOverride 仅在非空时附带（JSON 字符串），避免覆盖情景自带的 solver_opt。
 */
export function buildHexalyImportForm(options: HexalyImportFormOptions): FormData {
  const form = new FormData();
  form.append('file', options.file);
  form.append('dryRun', options.dryRun ? 'true' : 'false');
  if (options.newScenarioId) form.append('newScenarioId', options.newScenarioId);
  if (options.scenarioName) form.append('scenarioName', options.scenarioName);
  if (options.solverOptOverride !== undefined && options.solverOptOverride !== null) {
    const text =
      typeof options.solverOptOverride === 'string'
        ? options.solverOptOverride
        : JSON.stringify(options.solverOptOverride);
    if (text.trim()) form.append('solverOptOverride', text);
  }
  return form;
}
