/**
 * 保存前置守卫（纯函数，便于 vitest 直接覆盖）。
 * 保存按钮、Ctrl+S 快捷键与 store 的 save() 入口共用同一口径：
 * 只读基准、无未保存改动、保存中或元素异步增删期间，一律不发出 `PUT /views/layout_2d`。
 */

export interface SaveGuardInput {
  caseId: string | null | undefined;
  scenarioId: string | null | undefined;
  hasLayout: boolean;
  /** 情景是否只读基准（缺失情景时按只读处理） */
  isReadOnly: boolean;
  dirty: boolean;
  saving: boolean;
  /** 元素异步增删（新增工位 / 流线、删除、克隆）进行中 */
  mutating: boolean;
}

export function canSaveState(input: SaveGuardInput): boolean {
  return Boolean(
    input.caseId &&
      input.scenarioId &&
      input.hasLayout &&
      !input.isReadOnly &&
      input.dirty &&
      !input.saving &&
      !input.mutating,
  );
}
