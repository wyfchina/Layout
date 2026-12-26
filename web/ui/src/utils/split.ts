/**
 * 左右分栏宽度调节（前端体验补丁：流线与热力分析同屏联动）。
 *
 * 纯函数，无 DOM 依赖：把指针位置换算成左侧栏宽度百分比，并夹在可操作区间内，
 * 保证「放大某一边面积」时另一侧仍留有最小可用宽度。
 */

/** 左栏宽度下限（%）：再窄表格就无法阅读 */
export const SPLIT_MIN_PCT = 24;
/** 左栏宽度上限（%）：再宽右侧预览就失去意义 */
export const SPLIT_MAX_PCT = 76;
/** 默认左栏宽度（%），与补丁前的 48% / 52% 分栏保持一致 */
export const SPLIT_DEFAULT_PCT = 48;
/** 键盘微调步长（%） */
export const SPLIT_KEY_STEP_PCT = 2;

/** 夹取左栏宽度百分比；非法输入回落到默认值 */
export function clampSplitPercent(value: number): number {
  if (!Number.isFinite(value)) return SPLIT_DEFAULT_PCT;
  const clamped = Math.min(SPLIT_MAX_PCT, Math.max(SPLIT_MIN_PCT, value));
  return Math.round(clamped * 10) / 10;
}

/** 由指针横坐标求左栏宽度百分比；容器宽度不可用时回落默认值 */
export function splitPercentFromClientX(
  hostLeft: number,
  hostWidth: number,
  clientX: number,
): number {
  if (!Number.isFinite(hostWidth) || hostWidth <= 0) return SPLIT_DEFAULT_PCT;
  return clampSplitPercent(((clientX - hostLeft) / hostWidth) * 100);
}

/** 键盘微调：左右方向键按步长移动，其余键不动 */
export function splitPercentFromKey(current: number, key: string): number | null {
  if (key === 'ArrowLeft') return clampSplitPercent(current - SPLIT_KEY_STEP_PCT);
  if (key === 'ArrowRight') return clampSplitPercent(current + SPLIT_KEY_STEP_PCT);
  if (key === 'Home') return SPLIT_MIN_PCT;
  if (key === 'End') return SPLIT_MAX_PCT;
  return null;
}

/** 分栏宽度持久化键（浏览器 localStorage） */
export const SPLIT_STORAGE_KEY = 'layout.flows.leftPct';

/** 存储最小接口：由调用方注入（通常是 window.localStorage），本文件不直接触碰 DOM */
export type SplitStorage = Pick<Storage, 'getItem' | 'setItem'>;

/**
 * 读取上次保存的左栏宽度（%）。
 * 无记录、非法值、存储不可用（隐私模式 / 配额 / 沙箱）时一律回落默认值，不抛错。
 */
export function readSplitPercent(storage: SplitStorage | null | undefined): number {
  if (!storage) return SPLIT_DEFAULT_PCT;
  try {
    const raw = storage.getItem(SPLIT_STORAGE_KEY);
    if (raw === null || raw.trim() === '') return SPLIT_DEFAULT_PCT;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? clampSplitPercent(parsed) : SPLIT_DEFAULT_PCT;
  } catch {
    return SPLIT_DEFAULT_PCT;
  }
}

/** 保存左栏宽度（%）；存储不可用时静默忽略，不影响当前会话内的拖拽调节 */
export function writeSplitPercent(
  storage: SplitStorage | null | undefined,
  value: number,
): void {
  if (!storage) return;
  try {
    storage.setItem(SPLIT_STORAGE_KEY, String(clampSplitPercent(value)));
  } catch {
    /* 存储不可用：忽略 */
  }
}
