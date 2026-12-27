import { api, ApiError, isAbortError } from '../api/client';
import type {
  AisleEdge,
  AnchorFlowSpec,
  AnchorRole,
  BackgroundLayer,
  CaseDetail,
  CaseSummary,
  ComparisonPayload,
  EvaluationPayload,
  FeasibilityCell,
  FeasibilityMapResponse,
  FlowElementRequest,
  Layout2D,
  Point,
  ScenarioPayload,
  SolverOptView,
  StationElementRequest,
} from '../api/types';
import {
  flipEdgeDirection,
  recomputeConnectedEdgeLengths,
  removeAisleEdge,
  removeAisleNode,
} from '../utils/aisleEditing';
import {
  distance,
  snapToGrid,
  type Viewport,
} from '../utils/coords';
import { exportCanvasSvgFile } from '../utils/exportSvg';
import { canSaveState } from '../utils/saveGuard';
import { snapToastText } from '../utils/stage5b';
import { create } from 'zustand';

export type NavKey = 'canvas' | 'flows' | 'ledger' | 'compare' | 'governance' | 'optimize';
export type ViewMode = 'business' | 'engineering';
export type Tool = 'select' | 'pan' | 'ruler' | 'corridor';
export type RouteMode = 'actual' | 'euclid' | 'both';
export type SelectionType = 'role' | 'edge' | 'flow' | 'obstacle' | 'node' | 'pair';
export type ToastKind = 'info' | 'ok' | 'warn' | 'bad';

export interface Selection {
  type: SelectionType;
  id: string;
  /** 仅 type === 'pair'（阶段 5A-2 起止对聚光灯）有效：起点工位 */
  fromRoleId?: string;
  /** 仅 type === 'pair'（阶段 5A-2 起止对聚光灯）有效：终点工位 */
  toRoleId?: string;
}

export interface Layers {
  /** 底图垫图层（阶段 4A-2）：画布最底层，仅视觉描图，不参与几何与寻路 */
  background: boolean;
  floor: boolean;
  obstacles: boolean;
  aisles: boolean;
  aisleLoad: boolean;
  stations: boolean;
  flows: boolean;
  heatmap: boolean;
  heatmapMode: 'abs' | 'delta';
  violations: boolean;
}

/** 顶栏案例切换菜单触发的案例级弹窗（阶段 4A-2）；deleteScenario 为情景级删除确认 */
export type CaseDialog = 'new' | 'import' | 'delete' | 'deleteScenario' | null;

/** 通道节点属性编辑补丁（草稿态） */
export interface AisleNodePatch {
  label?: string;
  nodeType?: string;
  x?: number;
  y?: number;
}

/** 通道段属性编辑补丁（草稿态）；flipDirection 表示对调起止节点 */
export interface AisleEdgePatch {
  label?: string;
  widthM?: number;
  /** 传 null 表示取消限高（Schema 中 heightLimitM 为可选） */
  heightLimitM?: number | null;
  lengthM?: number;
  costMultiplier?: number;
  oneWay?: boolean;
  allowedModes?: string[];
  flipDirection?: boolean;
}

export interface Toast {
  id: number;
  message: string;
  kind: ToastKind;
}

export interface ElementDialogState {
  kind: 'station' | 'flow';
  point: Point;
  presetRoleId?: string;
}

export type PlaceKind = 'station' | 'flow' | 'wall' | 'no_go_zone' | 'node';

export interface WorkbenchState {
  nav: NavKey;
  viewMode: ViewMode;
  tool: Tool;
  routeMode: RouteMode;
  modeFilter: string;
  layers: Layers;
  selection: Selection | null;
  hoverFlowId: string | null;
  inspTab: string;
  inspectorCollapsed: boolean;
  drawerOpen: boolean;
  drawerTab: 'flows' | 'compare';
  diagOpen: boolean;
  paletteOpen: boolean;
  layerPopoverOpen: boolean;
  vp: Viewport;
  fitTick: number;
  rulerPts: Point[];
  cursor: Point | null;

  cases: CaseSummary[];
  caseId: string | null;
  caseDetail: CaseDetail | null;
  scenarioId: string | null;
  scenario: ScenarioPayload | null;
  layout: Layout2D | null;
  evaluation: EvaluationPayload | null;
  comparison: ComparisonPayload | null;

  isPreview: boolean;
  previewPending: boolean;
  previewError: string | null;
  dirty: boolean;
  saving: boolean;
  /** 元素异步增删（新增 / 删除工位与流线、克隆情景）进行中 */
  mutating: boolean;
  savedAt: string | null;
  history: Layout2D[];
  future: Layout2D[];
  changedRoleIds: string[];
  /**
   * 阶段 5A-2：当前情景载入或最近一次保存成功时的布局与评估快照，
   * 供「拖拽即时算账卡片」的「对比上次保存」基准使用（草稿切换 / 保存成功后同步刷新）。
   */
  savedLayoutSnapshot: Layout2D | null;
  savedEvaluationSnapshot: EvaluationPayload | null;

  loading: boolean;
  error: string | null;
  toasts: Toast[];
  elementDialog: ElementDialogState | null;
  pendingCorridorFrom: string | null;
  pendingPlace: PlaceKind | null;
  cloneOpen: boolean;
  pendingDelete: Selection | null;
  helpOpen: boolean;
  /** 底图上传 / 两点校准弹窗（阶段 4A-2） */
  floorplanOpen: boolean;
  /** DXF 四步导入向导弹窗（阶段 4C-2；只读基准亦可打开，产出只落工作区未批准草稿） */
  dxfImportOpen: boolean;
  /** 分层 DXF 工程导出弹窗（阶段 5A-2；只读导出，不写盘） */
  dxfExportOpen: boolean;
  /** 案例级弹窗：新建 / 导入 / 删除确认（阶段 4A-2） */
  caseDialog: CaseDialog;

  /* ---------------- 阶段 5B-2：本次运行求解设置内存覆写（不入撤回栈、不落盘） ---------------- */
  /** 自动候选槽位等装配出的本次运行求解设置覆写；null = 不覆写 */
  solverOptOverride: SolverOptView | null;
  /** 覆写来源说明（业务视角徽标文案，如「自动候选槽位 12 个」） */
  solverOptOverrideNote: string | null;

  /* ---------------- 阶段 5B-2：可行域运行态（纯内存，不入撤回栈、不落盘） ---------------- */
  /** 可行域图层开关（默认关闭） */
  feasibilityEnabled: boolean;
  /** 栅格步长（m），缺省 1.0，候选见 utils/stage5b.ts::FEASIBILITY_GRID_STEPS */
  feasibilityGridStepM: number;
  /** 无解时允许旋转搜索（0/90/180/270） */
  feasibilityAllowRotation: boolean;
  /** #45 回执（切换选中工位 / 取消选中 / 切换情景时清空） */
  feasibilityData: FeasibilityMapResponse | null;
  feasibilityLoading: boolean;
  feasibilityError: string | null;
  /** 光标命中的栅格（悬停浮条用） */
  hoveredFeasibilityCell: FeasibilityCell | null;

  bootstrap: () => Promise<void>;
  selectCase: (caseId: string) => Promise<void>;
  selectScenario: (scenarioId: string) => Promise<void>;
  refreshCase: () => Promise<void>;
  refreshComparison: () => Promise<void>;
  /** 只刷新情景视图（如保存 solver_opt 后），不覆盖画布草稿布局与预览评估 */
  refreshScenarioViews: () => Promise<void>;

  setNav: (nav: NavKey) => void;
  setViewMode: (mode: ViewMode) => void;
  setTool: (tool: Tool) => void;
  setRouteMode: (mode: RouteMode) => void;
  setModeFilter: (filter: string) => void;
  toggleLayer: (key: keyof Layers) => void;
  /** 显式设置图层开关（联动预览按选中对象自动开启图层时使用，避免 toggle 的取反语义） */
  setLayer: <K extends keyof Layers>(key: K, value: Layers[K]) => void;
  setHeatmapMode: (mode: 'abs' | 'delta') => void;
  select: (selection: Selection | null) => void;
  setHoverFlowId: (flowId: string | null) => void;
  setInspTab: (tab: string) => void;
  toggleInspector: () => void;
  setDrawerOpen: (open: boolean) => void;
  setDrawerTab: (tab: 'flows' | 'compare') => void;
  setDiagOpen: (open: boolean) => void;
  setPaletteOpen: (open: boolean) => void;
  setLayerPopoverOpen: (open: boolean) => void;
  setViewport: (vp: Viewport) => void;
  requestFit: () => void;
  setCursor: (point: Point | null) => void;
  addRulerPoint: (point: Point) => void;
  clearRuler: () => void;

  pushToast: (message: string, kind?: ToastKind) => void;
  dismissToast: (id: number) => void;

  pushHistory: () => void;
  moveRole: (roleId: string, x: number, y: number, snap: boolean) => void;
  setRolePosition: (roleId: string, x: number, y: number) => void;
  rotateRole: (roleId: string) => void;
  toggleRoleLock: (roleId: string) => void;
  undo: () => void;
  redo: () => void;
  save: () => Promise<boolean>;

  cloneScenario: (newScenarioId: string, scenarioName: string, description?: string) => Promise<void>;
  openElementDialog: (dialog: ElementDialogState | null) => void;
  setPendingPlace: (kind: PlaceKind | null) => void;
  placeElement: (kind: PlaceKind, point: Point) => void;
  setCloneOpen: (open: boolean) => void;
  addStation: (request: StationElementRequest) => Promise<void>;
  addFlow: (request: FlowElementRequest) => Promise<void>;
  addObstacle: (point: Point, obstacleType: 'wall' | 'no_go_zone') => void;
  addNode: (point: Point) => void;
  addCorridor: (fromNodeId: string, toNodeId: string) => void;
  setPendingCorridorFrom: (nodeId: string | null) => void;
  toggleEdgeOneWay: (edgeId: string) => void;
  setEdgeWidth: (edgeId: string, widthM: number) => void;
  setHelpOpen: (open: boolean) => void;
  requestDelete: (selection?: Selection | null) => void;
  cancelDelete: () => void;
  confirmDelete: () => Promise<void>;
  deleteRole: (roleId: string) => Promise<void>;
  deleteFlow: (flowId: string) => Promise<void>;
  exportHtml: () => void;
  exportCanvasSvg: () => void;

  /* ---------------- 阶段 4A-2：底图垫图 / 走廊骨架编辑 / 案例级动作 ---------------- */
  setFloorplanOpen: (open: boolean) => void;
  setDxfImportOpen: (open: boolean) => void;
  setDxfExportOpen: (open: boolean) => void;
  setCaseDialog: (dialog: CaseDialog) => void;
  /** 应用底图垫图层（含两点校准结果），压入撤回栈并重算 */
  setBackgroundLayer: (layer: BackgroundLayer) => void;
  /** 调整底图透明度（0–1） */
  setBackgroundOpacity: (opacity: number) => void;
  /** 移除底图垫图层 */
  clearBackgroundLayer: () => void;
  /** 拖动通道节点：实时更新坐标并重算相连走廊长度（不压栈，由拖拽起点压栈） */
  moveAisleNode: (nodeId: string, x: number, y: number, snap: boolean) => void;
  /** 通道节点属性编辑（压栈 + 重算） */
  updateAisleNode: (nodeId: string, patch: AisleNodePatch) => void;
  /** 删除通道节点并同步清理相连走廊（不留悬空引用） */
  deleteAisleNode: (nodeId: string) => void;
  /** 通道段属性编辑（名称/净宽/限高/长度/代价倍率/单双向/通行方式/方向翻转） */
  updateAisleEdge: (edgeId: string, patch: AisleEdgePatch) => void;
  /** 删除单条走廊 */
  deleteAisleEdge: (edgeId: string) => void;
  /** 刷新案例列表并切入指定案例（新建 / 导入落盘后调用） */
  refreshCasesAndSelect: (caseId: string) => Promise<void>;
  /** 删除当前自建工作区案例，成功后自动切回基准案例 */
  deleteCurrentWorkspaceCase: () => Promise<void>;
  /** 删除当前工作区草稿情景，成功后自动切到同案例剩余情景；失败返回 false（已弹错误提示） */
  deleteCurrentWorkspaceScenario: () => Promise<boolean>;

  /* ---------------- 阶段 5B-2：本次运行求解设置内存覆写 ---------------- */
  /** 设置 / 清除本次运行求解设置内存覆写（传 null 即清除；不写入情景、不入撤回栈） */
  setSolverOptOverride: (view: SolverOptView | null, note?: string | null) => void;

  /* ---------------- 阶段 5B-2：可行域运行态 ---------------- */
  /** 开关可行域图层（缺省取反）；关闭即清空内存回执 */
  toggleFeasibility: (enabled?: boolean) => void;
  setFeasibilityGridStepM: (stepM: number) => void;
  setFeasibilityAllowRotation: (allow: boolean) => void;
  setHoveredFeasibilityCell: (cell: FeasibilityCell | null) => void;
  /** 防抖刷新 #45（开关开启且选中工位时才有意义；内部取消过期请求） */
  refreshFeasibility: () => void;
  /** 吸附选中工位至最近可行位（走既有可撤回路径 + 150 ms 防抖试算） */
  snapSelectedRoleToFeasible: () => void;
}

const DEBOUNCE_MS = 150;

let evaluateTimer: ReturnType<typeof setTimeout> | null = null;
let evaluateController: AbortController | null = null;
let toastSeq = 1;

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function round3(value: number): number {
  return Math.round(value * 1000) / 1000;
}

/**
 * 阶段 5A-2：记录「对比上次保存」基准快照。
 * 深拷贝，避免被后续草稿拖拽 / 旋转污染；仅在载入情景、保存成功或元素增删落盘后刷新。
 */
function snapshotPair(
  layout: Layout2D | null,
  evaluation: EvaluationPayload | null,
): Pick<WorkbenchState, 'savedLayoutSnapshot' | 'savedEvaluationSnapshot'> {
  return {
    savedLayoutSnapshot: layout ? clone(layout) : null,
    savedEvaluationSnapshot: evaluation ? clone(evaluation) : null,
  };
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const firstIssue = error.issues[0];
    return firstIssue ? `${error.message}（${firstIssue.code}：${firstIssue.message}）` : error.message;
  }
  if (error instanceof Error) return error.message;
  return '未知错误';
}

function nextDraftId(existing: string[], prefix: string): string {
  let max = 0;
  for (const id of existing) {
    if (!id.startsWith(prefix)) continue;
    const suffix = Number.parseInt(id.slice(prefix.length), 10);
    if (Number.isFinite(suffix) && suffix > max) max = suffix;
  }
  return `${prefix}${String(max + 1).padStart(2, '0')}`;
}

/**
 * 走廊净宽快捷切换时同步通行方式：窄于叉车最小净宽（2.5 m）的走廊仅允许手推车与人行，
 * 与基准 e-door（1.8 m → manual_cart + pedestrian）的既有口径一致。
 */
function modesForWidth(widthM: number): string[] {
  return widthM < 2.5
    ? ['manual_cart', 'pedestrian']
    : ['forklift', 'agv', 'manual_cart', 'pedestrian'];
}

/** 草稿编辑统一守卫：只读基准一律拦截并给出中文引导 */
function guardWritable(state: WorkbenchState): boolean {
  if (state.scenario?.isReadOnly) {
    state.pushToast('只读基准不可编辑，请先克隆为草稿或新建案例', 'warn');
    return false;
  }
  return true;
}

function scheduleEvaluate(
  get: () => WorkbenchState,
  set: (partial: Partial<WorkbenchState>) => void,
): void {
  if (evaluateTimer) clearTimeout(evaluateTimer);
  evaluateTimer = setTimeout(() => {
    void runEvaluate(get, set);
  }, DEBOUNCE_MS);
}

async function runEvaluate(
  get: () => WorkbenchState,
  set: (partial: Partial<WorkbenchState>) => void,
): Promise<void> {
  const { caseId, scenarioId, layout, changedRoleIds } = get();
  if (!caseId || !scenarioId || !layout) return;
  evaluateController?.abort();
  const controller = new AbortController();
  evaluateController = controller;
  set({ previewPending: true });
  try {
    const preview = await api.evaluateDraft(
      caseId,
      scenarioId,
      { layout2dDraft: layout, changedRoleIds },
      controller.signal,
    );
    if (evaluateController !== controller) return;
    set({
      evaluation: preview,
      isPreview: true,
      previewPending: false,
      previewError: null,
    });
  } catch (error) {
    if (isAbortError(error)) return;
    set({ previewPending: false, previewError: errorMessage(error) });
  }
}

/* ---------------- 阶段 5B-2：可行域（#45）防抖刷新 ---------------- */

const FEASIBILITY_DEBOUNCE_MS = 220;

let feasibilityTimer: ReturnType<typeof setTimeout> | null = null;
let feasibilityController: AbortController | null = null;

/**
 * 可行域防抖刷新：拖拽期间 layout 持续变化，只在停手 220 ms 后才真正请求 #45；
 * 开关关闭、未选中工位或缺少案例 / 情景时清空内存回执（纯内存，不落盘）。
 */
function scheduleFeasibility(
  get: () => WorkbenchState,
  set: (partial: Partial<WorkbenchState>) => void,
): void {
  if (feasibilityTimer) clearTimeout(feasibilityTimer);
  feasibilityTimer = setTimeout(() => {
    void runFeasibility(get, set);
  }, FEASIBILITY_DEBOUNCE_MS);
}

async function runFeasibility(
  get: () => WorkbenchState,
  set: (partial: Partial<WorkbenchState>) => void,
): Promise<void> {
  const state = get();
  const roleId = state.selection?.type === 'role' ? state.selection.id : null;
  const {
    caseId,
    scenarioId,
    layout,
    feasibilityEnabled,
    feasibilityGridStepM,
    feasibilityAllowRotation,
  } = state;
  if (!feasibilityEnabled || !roleId || !caseId || !scenarioId) {
    feasibilityController?.abort();
    feasibilityController = null;
    set({
      feasibilityData: null,
      feasibilityLoading: false,
      feasibilityError: null,
      hoveredFeasibilityCell: null,
    });
    return;
  }
  feasibilityController?.abort();
  const controller = new AbortController();
  feasibilityController = controller;
  set({ feasibilityLoading: true, feasibilityError: null });
  try {
    const data = await api.feasibilityMap(
      caseId,
      scenarioId,
      {
        roleId,
        gridStepM: feasibilityGridStepM,
        allowRotationSearch: feasibilityAllowRotation,
        ...(layout ? { layout2dDraft: layout } : {}),
      },
      controller.signal,
    );
    // 过期请求一律丢弃，避免旧栅格覆盖新结果
    if (feasibilityController !== controller) return;
    set({ feasibilityData: data, feasibilityLoading: false, feasibilityError: null });
  } catch (error) {
    if (isAbortError(error)) return;
    set({ feasibilityData: null, feasibilityLoading: false, feasibilityError: errorMessage(error) });
  }
}

/**
 * 保存前置守卫：保存按钮、Ctrl+S 与 save() 入口共用同一口径。
 * 只读基准、无未保存改动、保存中或元素异步增删期间一律返回 false（安静返回，不发 PUT）。
 */
export function canSave(state: WorkbenchState): boolean {
  return canSaveState({
    caseId: state.caseId,
    scenarioId: state.scenarioId,
    hasLayout: Boolean(state.layout),
    isReadOnly: state.scenario?.isReadOnly ?? true,
    dirty: state.dirty,
    saving: state.saving,
    mutating: state.mutating,
  });
}

/** 实际落盘（内部自动保存与用户保存共用）；调用方负责前置守卫 */
async function persistLayout(
  get: () => WorkbenchState,
  set: (partial: Partial<WorkbenchState>) => void,
): Promise<boolean> {
  const { caseId, scenarioId, layout } = get();
  if (!caseId || !scenarioId || !layout) return false;
  set({ saving: true });
  try {
    await api.saveLayout(caseId, scenarioId, layout);
    const scenario = await api.getScenario(caseId, scenarioId);
    const nextLayout = (scenario.views.layout_2d ?? null) as Layout2D | null;
    set({
      scenario,
      layout: nextLayout,
      evaluation: scenario.evaluation,
      isPreview: false,
      previewError: null,
      dirty: false,
      saving: false,
      history: [],
      future: [],
      savedAt: new Date().toISOString(),
      ...snapshotPair(nextLayout, scenario.evaluation),
    });
    await get().refreshComparison();
    get().pushToast('已保存草稿布局并写入计算回执', 'ok');
    return true;
  } catch (error) {
    set({ saving: false });
    get().pushToast(`保存失败：${errorMessage(error)}`, 'bad');
    return false;
  }
}

export const useWorkbench = create<WorkbenchState>()((set, get) => ({
  nav: 'canvas',
  viewMode: 'business',
  tool: 'select',
  routeMode: 'actual',
  modeFilter: 'all',
  layers: {
    background: true,
    floor: true,
    obstacles: true,
    aisles: true,
    aisleLoad: false,
    stations: true,
    flows: true,
    heatmap: false,
    heatmapMode: 'abs',
    violations: true,
  },
  selection: null,
  hoverFlowId: null,
  inspTab: 'basic',
  inspectorCollapsed: false,
  drawerOpen: false,
  drawerTab: 'flows',
  diagOpen: false,
  paletteOpen: false,
  layerPopoverOpen: false,
  vp: { originX: 80, originY: 460, scale: 18 },
  fitTick: 0,
  rulerPts: [],
  cursor: null,

  cases: [],
  caseId: null,
  caseDetail: null,
  scenarioId: null,
  scenario: null,
  layout: null,
  evaluation: null,
  comparison: null,

  isPreview: false,
  previewPending: false,
  previewError: null,
  dirty: false,
  saving: false,
  mutating: false,
  savedAt: null,
  history: [],
  future: [],
  changedRoleIds: [],
  savedLayoutSnapshot: null,
  savedEvaluationSnapshot: null,

  loading: false,
  error: null,
  toasts: [],
  elementDialog: null,
  pendingCorridorFrom: null,
  pendingPlace: null,
  cloneOpen: false,
  pendingDelete: null,
  helpOpen: false,
  floorplanOpen: false,
  dxfImportOpen: false,
  dxfExportOpen: false,
  caseDialog: null,
  solverOptOverride: null,
  solverOptOverrideNote: null,
  feasibilityEnabled: false,
  feasibilityGridStepM: 1.0,
  feasibilityAllowRotation: false,
  feasibilityData: null,
  feasibilityLoading: false,
  feasibilityError: null,
  hoveredFeasibilityCell: null,

  async bootstrap() {
    set({ loading: true, error: null });
    try {
      const cases = await api.listCases();
      set({ cases });
      if (cases.length === 0) {
        set({ loading: false, error: '未发现任何案例包' });
        return;
      }
      await get().selectCase(cases[0].caseId);
    } catch (error) {
      set({ loading: false, error: errorMessage(error) });
    }
  },

  async selectCase(caseId) {
    set({ loading: true, error: null, caseId });
    try {
      const detail = await api.getCase(caseId);
      set({ caseDetail: detail });
      await get().refreshComparison();
      const first = detail.scenarios[0];
      if (first) {
        await get().selectScenario(first.scenarioId);
      } else {
        set({
          loading: false,
          scenario: null,
          scenarioId: null,
          layout: null,
          evaluation: null,
          savedLayoutSnapshot: null,
          savedEvaluationSnapshot: null,
        });
      }
    } catch (error) {
      set({ loading: false, error: errorMessage(error) });
    }
  },

  async selectScenario(scenarioId) {
    const { caseId } = get();
    if (!caseId) return;
    set({ loading: true, error: null });
    try {
      const scenario = await api.getScenario(caseId, scenarioId);
      const layout = (scenario.views.layout_2d ?? null) as Layout2D | null;
      set({
        scenario,
        scenarioId,
        layout,
        evaluation: scenario.evaluation,
        isPreview: false,
        previewError: null,
        dirty: false,
        history: [],
        future: [],
        changedRoleIds: [],
        selection: null,
        hoverFlowId: null,
        rulerPts: [],
        pendingCorridorFrom: null,
        pendingPlace: null,
        pendingDelete: null,
        loading: false,
        fitTick: get().fitTick + 1,
        ...snapshotPair(layout, scenario.evaluation),
        // 阶段 5B-2：本次运行求解设置内存覆写随情景切换失效（不跨情景泄漏）
        solverOptOverride: null,
        solverOptOverrideNote: null,
        feasibilityData: null,
        hoveredFeasibilityCell: null,
        feasibilityError: null,
        feasibilityLoading: false,
      });
    } catch (error) {
      set({ loading: false, error: errorMessage(error) });
    }
  },

  async refreshCase() {
    const { caseId } = get();
    if (!caseId) return;
    const detail = await api.getCase(caseId);
    const cases = await api.listCases();
    set({ caseDetail: detail, cases });
  },

  async refreshComparison() {
    const { caseId } = get();
    if (!caseId) return;
    try {
      const comparison = await api.compare(caseId);
      set({ comparison });
    } catch (error) {
      set({ comparison: null });
      get().pushToast(`多方案对比加载失败：${errorMessage(error)}`, 'warn');
    }
  },

  async refreshScenarioViews() {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    try {
      const scenario = await api.getScenario(caseId, scenarioId);
      set({ scenario });
    } catch (error) {
      get().pushToast(`情景视图刷新失败：${errorMessage(error)}`, 'warn');
    }
  },

  setNav: (nav) => set({ nav }),
  setViewMode: (viewMode) => set({ viewMode }),
  // 切换工具即退出放置模式，避免放置模式与连走廊/测量/平移互相抢占点击
  setTool: (tool) => set({ tool, pendingCorridorFrom: null, pendingPlace: null }),
  setRouteMode: (routeMode) => set({ routeMode }),
  setModeFilter: (modeFilter) => set({ modeFilter }),
  toggleLayer: (key) =>
    set((state) => ({ layers: { ...state.layers, [key]: !state.layers[key] } })),
  setLayer: (key, value) =>
    set((state) => ({ layers: { ...state.layers, [key]: value } as Layers })),
  setHeatmapMode: (mode) => set((state) => ({ layers: { ...state.layers, heatmapMode: mode } })),
  select: (selection) =>
    set((state) => {
      // 阶段 5B-2：切换选中工位或取消选中即清空可行域内存回执，避免跨工位误读
      const roleId = selection?.type === 'role' ? selection.id : null;
      const keep = roleId !== null && state.feasibilityData?.roleId === roleId;
      return {
        selection,
        inspTab: 'basic',
        ...(keep
          ? {}
          : { feasibilityData: null, hoveredFeasibilityCell: null, feasibilityError: null }),
      };
    }),
  setHoverFlowId: (hoverFlowId) => set({ hoverFlowId }),
  setInspTab: (inspTab) => set({ inspTab }),
  toggleInspector: () => set((state) => ({ inspectorCollapsed: !state.inspectorCollapsed })),
  setDrawerOpen: (drawerOpen) => set({ drawerOpen }),
  setDrawerTab: (drawerTab) => set({ drawerTab }),
  setDiagOpen: (diagOpen) => set({ diagOpen }),
  setPaletteOpen: (paletteOpen) => set({ paletteOpen }),
  setLayerPopoverOpen: (layerPopoverOpen) => set({ layerPopoverOpen }),
  setViewport: (vp) => set({ vp }),
  requestFit: () => set((state) => ({ fitTick: state.fitTick + 1 })),
  setCursor: (cursor) => set({ cursor }),
  addRulerPoint: (point) =>
    set((state) => ({ rulerPts: state.rulerPts.length >= 2 ? [point] : [...state.rulerPts, point] })),
  clearRuler: () => set({ rulerPts: [] }),

  pushToast: (message, kind = 'info') => {
    const id = toastSeq;
    toastSeq += 1;
    set((state) => {
      // 阶段 5A–6A 审计 P2-05：同文案同类去重替换，队列最多保留 2 条，避免 3+ 条纵向堆叠遮挡弹窗
      const deduped = state.toasts.filter(
        (item) => !(item.message === message && item.kind === kind),
      );
      return { toasts: [...deduped.slice(-1), { id, message, kind }] };
    });
  },
  dismissToast: (id) => set((state) => ({ toasts: state.toasts.filter((t) => t.id !== id) })),

  pushHistory() {
    const { layout, history } = get();
    if (!layout) return;
    set({ history: [...history.slice(-49), clone(layout)], future: [] });
  },

  moveRole(roleId, x, y, snap) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const placement = next.placements.find((p) => p.targetRef.id === roleId);
    if (!placement || placement.isLocked) return;
    placement.posX = snap ? snapToGrid(x) : round3(x);
    placement.posY = snap ? snapToGrid(y) : round3(y);
    set({ layout: next, dirty: true, changedRoleIds: [roleId] });
    scheduleEvaluate(get, set);
  },

  setRolePosition(roleId, x, y) {
    const { layout } = get();
    if (!layout) return;
    const placement = layout.placements.find((p) => p.targetRef.id === roleId);
    if (!placement || placement.isLocked) return;
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    get().pushHistory();
    get().moveRole(roleId, x, y, false);
  },

  rotateRole(roleId) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const placement = next.placements.find((p) => p.targetRef.id === roleId);
    if (!placement || placement.isLocked) return;
    get().pushHistory();
    placement.rotationDeg = (((placement.rotationDeg || 0) + 90) % 360 + 360) % 360;
    set({ layout: next, dirty: true, changedRoleIds: [roleId] });
    scheduleEvaluate(get, set);
  },

  toggleRoleLock(roleId) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const placement = next.placements.find((p) => p.targetRef.id === roleId);
    if (!placement) return;
    get().pushHistory();
    placement.isLocked = !placement.isLocked;
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  undo() {
    const { history, future, layout } = get();
    if (history.length === 0 || !layout) return;
    const previous = history[history.length - 1];
    set({
      layout: previous,
      history: history.slice(0, -1),
      future: [clone(layout), ...future],
      dirty: true,
    });
    scheduleEvaluate(get, set);
  },

  redo() {
    const { history, future, layout } = get();
    if (future.length === 0 || !layout) return;
    const [next, ...rest] = future;
    set({
      layout: next,
      history: [...history, clone(layout)],
      future: rest,
      dirty: true,
    });
    scheduleEvaluate(get, set);
  },

  async save() {
    if (!canSave(get())) return false;
    return persistLayout(get, set);
  },

  async cloneScenario(newScenarioId, scenarioName, description) {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    set({ loading: true, mutating: true });
    try {
      const created = await api.cloneScenario(caseId, scenarioId, {
        newScenarioId,
        scenarioName,
        description,
      });
      await get().refreshCase();
      await get().selectScenario(created.scenarioId);
      await get().refreshComparison();
      get().pushToast('已克隆为可写草稿（候选未批准 · 推演建议）', 'ok');
    } catch (error) {
      set({ loading: false });
      get().pushToast(`克隆失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  openElementDialog: (elementDialog) => set({ elementDialog }),

  setPendingPlace: (pendingPlace) => set({ pendingPlace }),

  setCloneOpen: (cloneOpen) => set({ cloneOpen }),

  placeElement(kind, point) {
    const state = get();
    if (state.scenario?.isReadOnly) {
      state.pushToast('只读基准不可新增元素，请先克隆为草稿', 'warn');
      state.setCloneOpen(true);
      return;
    }
    switch (kind) {
      case 'station':
        set({ elementDialog: { kind: 'station', point }, pendingPlace: null });
        break;
      case 'flow':
        set({ elementDialog: { kind: 'flow', point }, pendingPlace: null });
        break;
      case 'wall':
        state.addObstacle(point, 'wall');
        set({ pendingPlace: null });
        break;
      case 'no_go_zone':
        state.addObstacle(point, 'no_go_zone');
        set({ pendingPlace: null });
        break;
      case 'node':
        state.addNode(point);
        set({ pendingPlace: null });
        break;
      default:
        set({ pendingPlace: null });
    }
  },

  async addStation(request) {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    set({ mutating: true });
    try {
      if (get().dirty) {
        const saved = await persistLayout(get, set);
        if (!saved) return;
      }
      const created = await api.addStation(caseId, scenarioId, request);
      await get().refreshCase();
      const scenario = await api.getScenario(caseId, scenarioId);
      const nextLayout = (scenario.views.layout_2d ?? null) as Layout2D | null;
      set({
        scenario,
        layout: nextLayout,
        evaluation: scenario.evaluation,
        isPreview: false,
        dirty: false,
        history: [],
        future: [],
        selection: { type: 'role', id: created.roleId },
        elementDialog: null,
        ...snapshotPair(nextLayout, scenario.evaluation),
      });
      await get().refreshComparison();
      get().pushToast('已新增草稿工位并重算评估', 'ok');
    } catch (error) {
      get().pushToast(`新增工位失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  async addFlow(request) {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    set({ mutating: true });
    try {
      if (get().dirty) {
        const saved = await persistLayout(get, set);
        if (!saved) return;
      }
      const created = await api.addFlow(caseId, scenarioId, request);
      await get().refreshCase();
      const scenario = await api.getScenario(caseId, scenarioId);
      const nextLayout = (scenario.views.layout_2d ?? null) as Layout2D | null;
      set({
        scenario,
        layout: nextLayout,
        evaluation: scenario.evaluation,
        isPreview: false,
        dirty: false,
        history: [],
        future: [],
        selection: { type: 'flow', id: created.flowId },
        elementDialog: null,
        ...snapshotPair(nextLayout, scenario.evaluation),
      });
      await get().refreshComparison();
      get().pushToast('已新增草稿流线并重算评估', 'ok');
    } catch (error) {
      get().pushToast(`新增流线失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  addObstacle(point, obstacleType) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const id = nextDraftId(
      next.obstacles.map((o) => o.obstacleId),
      'obs-draft-',
    );
    const isNoGo = obstacleType === 'no_go_zone';
    const halfW = isNoGo ? 1.5 : 0.5;
    const halfH = isNoGo ? 1.5 : 2;
    const cx = snapToGrid(point.x);
    const cy = snapToGrid(point.y);
    next.obstacles.push({
      obstacleId: id,
      displayName: isNoGo ? '草稿禁行区' : '草稿隔墙',
      obstacleType,
      polygon: [
        { x: round3(cx - halfW), y: round3(cy - halfH) },
        { x: round3(cx + halfW), y: round3(cy - halfH) },
        { x: round3(cx + halfW), y: round3(cy + halfH) },
        { x: round3(cx - halfW), y: round3(cy + halfH) },
      ],
      heightM: isNoGo ? 0 : 4.5,
      // 禁行区同样属于不可穿越障碍集合（docs/metrics-and-routing-spec.md §4.1）
      blocksRouting: true,
    });
    get().pushHistory();
    set({ layout: next, dirty: true, selection: { type: 'obstacle', id } });
    scheduleEvaluate(get, set);
  },

  addNode(point) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const id = nextDraftId(
      next.aisleGraph.nodes.map((n) => n.nodeId),
      'n-draft-',
    );
    next.aisleGraph.nodes.push({
      nodeId: id,
      label: '草稿节点',
      x: snapToGrid(point.x),
      y: snapToGrid(point.y),
      nodeType: 'waypoint',
    });
    get().pushHistory();
    set({ layout: next, dirty: true, selection: { type: 'node', id } });
    scheduleEvaluate(get, set);
  },

  addCorridor(fromNodeId, toNodeId) {
    const { layout } = get();
    if (!layout || fromNodeId === toNodeId) return;
    const next = clone(layout);
    const from = next.aisleGraph.nodes.find((n) => n.nodeId === fromNodeId);
    const to = next.aisleGraph.nodes.find((n) => n.nodeId === toNodeId);
    if (!from || !to) return;
    const duplicated = next.aisleGraph.edges.some(
      (e) =>
        (e.fromNodeId === fromNodeId && e.toNodeId === toNodeId) ||
        (e.fromNodeId === toNodeId && e.toNodeId === fromNodeId),
    );
    if (duplicated) {
      get().pushToast('这两个节点之间已存在走廊', 'warn');
      return;
    }
    const id = nextDraftId(
      next.aisleGraph.edges.map((e) => e.edgeId),
      'e-draft-',
    );
    next.aisleGraph.edges.push({
      edgeId: id,
      label: '草稿走廊',
      fromNodeId,
      toNodeId,
      lengthM: round3(distance({ x: from.x, y: from.y }, { x: to.x, y: to.y })),
      widthM: 3,
      allowedModes: ['forklift', 'agv', 'manual_cart', 'pedestrian'],
      oneWay: false,
      costMultiplier: 1,
    });
    get().pushHistory();
    set({ layout: next, dirty: true, selection: { type: 'edge', id }, pendingCorridorFrom: null });
    scheduleEvaluate(get, set);
  },

  setPendingCorridorFrom: (pendingCorridorFrom) => set({ pendingCorridorFrom }),

  setHelpOpen: (helpOpen) => set({ helpOpen }),

  toggleEdgeOneWay(edgeId) {
    const { layout } = get();
    if (!layout) return;
    const next = clone(layout);
    const edge = next.aisleGraph.edges.find((e) => e.edgeId === edgeId);
    if (!edge) return;
    get().pushHistory();
    edge.oneWay = !edge.oneWay;
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  setEdgeWidth(edgeId, widthM) {
    const { layout } = get();
    if (!layout || !Number.isFinite(widthM) || widthM <= 0) return;
    const next = clone(layout);
    const edge = next.aisleGraph.edges.find((e) => e.edgeId === edgeId);
    if (!edge || edge.widthM === widthM) return;
    get().pushHistory();
    edge.widthM = round3(widthM);
    edge.allowedModes = modesForWidth(edge.widthM);
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  requestDelete(selection) {
    const state = get();
    const target = selection ?? state.selection;
    if (!target) return;
    if (target.type === 'pair') {
      state.pushToast('起止工位对聚光灯不支持删除，请先选中具体工位或流线', 'warn');
      return;
    }
    if (state.scenario?.isReadOnly) {
      state.pushToast('只读基准不可删除元素，请先克隆为草稿', 'warn');
      state.setCloneOpen(true);
      return;
    }
    set({ pendingDelete: target });
  },

  cancelDelete: () => set({ pendingDelete: null }),

  async confirmDelete() {
    const { pendingDelete, layout } = get();
    if (!pendingDelete) return;
    if (pendingDelete.type === 'role') {
      await get().deleteRole(pendingDelete.id);
      return;
    }
    if (pendingDelete.type === 'flow') {
      await get().deleteFlow(pendingDelete.id);
      return;
    }
    if (!layout) {
      set({ pendingDelete: null });
      return;
    }
    const next = clone(layout);
    if (pendingDelete.type === 'obstacle') {
      next.obstacles = next.obstacles.filter((o) => o.obstacleId !== pendingDelete.id);
    } else if (pendingDelete.type === 'edge') {
      next.aisleGraph.edges = next.aisleGraph.edges.filter((e) => e.edgeId !== pendingDelete.id);
    } else if (pendingDelete.type === 'node') {
      next.aisleGraph.nodes = next.aisleGraph.nodes.filter((n) => n.nodeId !== pendingDelete.id);
      next.aisleGraph.edges = next.aisleGraph.edges.filter(
        (e) => e.fromNodeId !== pendingDelete.id && e.toNodeId !== pendingDelete.id,
      );
    }
    get().pushHistory();
    set({ layout: next, dirty: true, selection: null, pendingDelete: null });
    scheduleEvaluate(get, set);
    get().pushToast('已删除元素并重算评估', 'ok');
  },

  async deleteRole(roleId) {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    set({ mutating: true });
    try {
      if (get().dirty) {
        const saved = await persistLayout(get, set);
        if (!saved) return;
      }
      await api.deleteStation(caseId, scenarioId, roleId);
      await get().refreshCase();
      const scenario = await api.getScenario(caseId, scenarioId);
      const nextLayout = (scenario.views.layout_2d ?? null) as Layout2D | null;
      set({
        scenario,
        layout: nextLayout,
        evaluation: scenario.evaluation,
        isPreview: false,
        previewError: null,
        dirty: false,
        history: [],
        future: [],
        selection: null,
        pendingDelete: null,
        ...snapshotPair(nextLayout, scenario.evaluation),
      });
      await get().refreshComparison();
      get().pushToast('已移除工位并重算评估', 'ok');
    } catch (error) {
      set({ pendingDelete: null });
      get().pushToast(`移除工位失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  async deleteFlow(flowId) {
    const { caseId, scenarioId } = get();
    if (!caseId || !scenarioId) return;
    set({ mutating: true });
    try {
      if (get().dirty) {
        const saved = await persistLayout(get, set);
        if (!saved) return;
      }
      await api.deleteFlow(caseId, scenarioId, flowId);
      await get().refreshCase();
      const scenario = await api.getScenario(caseId, scenarioId);
      const nextLayout = (scenario.views.layout_2d ?? null) as Layout2D | null;
      set({
        scenario,
        layout: nextLayout,
        evaluation: scenario.evaluation,
        isPreview: false,
        previewError: null,
        dirty: false,
        history: [],
        future: [],
        selection: null,
        pendingDelete: null,
        ...snapshotPair(nextLayout, scenario.evaluation),
      });
      await get().refreshComparison();
      get().pushToast('已移除流线并重算评估', 'ok');
    } catch (error) {
      set({ pendingDelete: null });
      get().pushToast(`移除流线失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  exportHtml() {
    const { caseId } = get();
    if (!caseId) return;
    const anchor = document.createElement('a');
    anchor.href = api.exportHtmlUrl(caseId);
    anchor.download = `${caseId}-comparison.html`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    get().pushToast('正在导出多方案对比 HTML 报告', 'info');
  },

  exportCanvasSvg() {
    const { caseId, scenarioId } = get();
    const result = exportCanvasSvgFile(`${caseId ?? 'layout'}-${scenarioId ?? 'canvas'}.svg`);
    if (!result.ok) {
      get().pushToast(result.message ?? '导出失败', 'warn');
      return;
    }
    get().pushToast('已导出当前画布矢量图（SVG）', 'ok');
  },

  /* ---------------- 阶段 4A-2：底图垫图 ---------------- */

  setFloorplanOpen: (floorplanOpen) => set({ floorplanOpen }),

  /* ---------------- 阶段 4C-2：DXF 四步导入向导 ---------------- */

  setDxfImportOpen: (dxfImportOpen) => set({ dxfImportOpen }),

  /* ---------------- 阶段 5A-2：分层 DXF 工程导出弹窗 ---------------- */

  setDxfExportOpen: (dxfExportOpen) => set({ dxfExportOpen }),

  setCaseDialog: (caseDialog) => set({ caseDialog }),

  setBackgroundLayer(layer) {
    const state = get();
    if (!state.layout || !guardWritable(state)) return;
    state.pushHistory();
    const next = clone(state.layout);
    next.backgroundLayer = {
      sourceUri: layer.sourceUri,
      calibrationPoints: [
        { ...layer.calibrationPoints[0] },
        { ...layer.calibrationPoints[1] },
      ],
      opacity: layer.opacity ?? 0.35,
    };
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  setBackgroundOpacity(opacity) {
    const state = get();
    const background = state.layout?.backgroundLayer;
    if (!state.layout || !background || !guardWritable(state)) return;
    if (!Number.isFinite(opacity)) return;
    const clamped = Math.min(1, Math.max(0, round3(opacity)));
    if ((background.opacity ?? 0.35) === clamped) return;
    state.pushHistory();
    const next = clone(state.layout);
    if (!next.backgroundLayer) return;
    next.backgroundLayer.opacity = clamped;
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  clearBackgroundLayer() {
    const state = get();
    if (!state.layout?.backgroundLayer || !guardWritable(state)) return;
    state.pushHistory();
    const next = clone(state.layout);
    delete next.backgroundLayer;
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
    state.pushToast('已移除底图垫图', 'ok');
  },

  /* ---------------- 阶段 4A-2：走廊骨架编辑 ---------------- */

  moveAisleNode(nodeId, x, y, snap) {
    const { layout } = get();
    if (!layout || !Number.isFinite(x) || !Number.isFinite(y)) return;
    const node = layout.aisleGraph.nodes.find((item) => item.nodeId === nodeId);
    if (!node) return;
    const nextX = snap ? snapToGrid(x) : round3(x);
    const nextY = snap ? snapToGrid(y) : round3(y);
    if (node.x === nextX && node.y === nextY) return;
    const moved = clone(layout);
    const target = moved.aisleGraph.nodes.find((item) => item.nodeId === nodeId);
    if (!target) return;
    target.x = nextX;
    target.y = nextY;
    // 相邻走廊长度按两端节点当前坐标重算（冻结 Schema 无“锁定长度”字段，故全部重算）
    set({ layout: recomputeConnectedEdgeLengths(moved, nodeId), dirty: true });
    scheduleEvaluate(get, set);
  },

  updateAisleNode(nodeId, patch) {
    const state = get();
    const current = state.layout?.aisleGraph.nodes.find((item) => item.nodeId === nodeId);
    if (!state.layout || !current || !guardWritable(state)) return;
    const nextNode = { ...current };
    if (patch.label !== undefined) nextNode.label = patch.label;
    if (patch.nodeType !== undefined) nextNode.nodeType = patch.nodeType;
    if (patch.x !== undefined && Number.isFinite(patch.x)) nextNode.x = round3(patch.x);
    if (patch.y !== undefined && Number.isFinite(patch.y)) nextNode.y = round3(patch.y);
    if (JSON.stringify(nextNode) === JSON.stringify(current)) return;
    state.pushHistory();
    const next = clone(state.layout);
    const target = next.aisleGraph.nodes.find((item) => item.nodeId === nodeId);
    if (!target) return;
    Object.assign(target, nextNode);
    const coordsChanged = patch.x !== undefined || patch.y !== undefined;
    set({
      layout: coordsChanged ? recomputeConnectedEdgeLengths(next, nodeId) : next,
      dirty: true,
    });
    scheduleEvaluate(get, set);
  },

  deleteAisleNode(nodeId) {
    const state = get();
    if (!state.layout || !guardWritable(state)) return;
    if (!state.layout.aisleGraph.nodes.some((item) => item.nodeId === nodeId)) return;
    state.pushHistory();
    const { layout: next, removedEdgeCount } = removeAisleNode(state.layout, nodeId);
    set({ layout: next, dirty: true, selection: null, pendingDelete: null });
    scheduleEvaluate(get, set);
    state.pushToast(
      removedEdgeCount > 0
        ? `已删除节点并同步移除 ${removedEdgeCount} 条相连走廊`
        : '已删除通道节点',
      'ok',
    );
  },

  updateAisleEdge(edgeId, patch) {
    const state = get();
    const edge = state.layout?.aisleGraph.edges.find((item) => item.edgeId === edgeId);
    if (!state.layout || !edge || !guardWritable(state)) return;
    const nextEdge: AisleEdge = { ...edge };
    if (patch.label !== undefined) nextEdge.label = patch.label;
    if (patch.widthM !== undefined) {
      if (!Number.isFinite(patch.widthM) || patch.widthM <= 0) {
        state.pushToast('净宽必须为大于 0 的数值', 'warn');
        return;
      }
      nextEdge.widthM = round3(patch.widthM);
    }
    if (patch.heightLimitM !== undefined) {
      if (patch.heightLimitM === null) {
        delete nextEdge.heightLimitM;
      } else if (!Number.isFinite(patch.heightLimitM) || patch.heightLimitM <= 0) {
        state.pushToast('限高必须为大于 0 的数值，留空表示不限高', 'warn');
        return;
      } else {
        nextEdge.heightLimitM = round3(patch.heightLimitM);
      }
    }
    if (patch.lengthM !== undefined) {
      if (!Number.isFinite(patch.lengthM) || patch.lengthM < 0) {
        state.pushToast('长度必须为不小于 0 的数值', 'warn');
        return;
      }
      nextEdge.lengthM = round3(patch.lengthM);
    }
    if (patch.costMultiplier !== undefined) {
      if (!Number.isFinite(patch.costMultiplier) || patch.costMultiplier <= 0) {
        state.pushToast('代价倍率必须为大于 0 的数值', 'warn');
        return;
      }
      nextEdge.costMultiplier = round3(patch.costMultiplier);
    }
    if (patch.oneWay !== undefined) nextEdge.oneWay = patch.oneWay;
    if (patch.allowedModes !== undefined) {
      if (patch.allowedModes.length === 0) {
        state.pushToast('至少保留 1 种允许通行方式', 'warn');
        return;
      }
      nextEdge.allowedModes = [...patch.allowedModes];
    }
    const finalEdge = patch.flipDirection ? flipEdgeDirection(nextEdge) : nextEdge;
    if (JSON.stringify(finalEdge) === JSON.stringify(edge)) return;
    state.pushHistory();
    const next = clone(state.layout);
    const target = next.aisleGraph.edges.find((item) => item.edgeId === edgeId);
    if (!target) return;
    // 先清空再赋值，确保 heightLimitM 被取消时不会残留旧值
    for (const key of Object.keys(target) as Array<keyof AisleEdge>) {
      if (!(key in finalEdge)) delete target[key];
    }
    Object.assign(target, finalEdge);
    set({ layout: next, dirty: true });
    scheduleEvaluate(get, set);
  },

  deleteAisleEdge(edgeId) {
    const state = get();
    if (!state.layout || !guardWritable(state)) return;
    if (!state.layout.aisleGraph.edges.some((item) => item.edgeId === edgeId)) return;
    state.pushHistory();
    set({
      layout: removeAisleEdge(state.layout, edgeId),
      dirty: true,
      selection: null,
      pendingDelete: null,
    });
    scheduleEvaluate(get, set);
    state.pushToast('已删除走廊并重算评估', 'ok');
  },

  /* ---------------- 阶段 4A-2：案例级动作 ---------------- */

  async refreshCasesAndSelect(caseId) {
    set({ mutating: true });
    try {
      const cases = await api.listCases();
      set({ cases });
      await get().selectCase(caseId);
    } catch (error) {
      set({ loading: false });
      get().pushToast(`刷新案例列表失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  async deleteCurrentWorkspaceCase() {
    const { caseId, cases } = get();
    if (!caseId) return;
    const target = cases.find((item) => item.caseId === caseId);
    if (!target || target.source !== 'workspace' || target.isReadOnly) {
      get().pushToast('仅可删除自建的工作区案例（只读基准与示例不可删除）', 'warn');
      return;
    }
    set({ mutating: true, loading: true });
    try {
      await api.deleteCase(caseId);
      const list = await api.listCases();
      set({ cases: list });
      const fallback = list.find((item) => item.source === 'benchmark') ?? list[0];
      if (fallback) {
        await get().selectCase(fallback.caseId);
        get().pushToast(`已删除自建案例「${target.caseName}」，已切回「${fallback.caseName}」`, 'ok');
      } else {
        set({
          caseId: null,
          caseDetail: null,
          scenario: null,
          scenarioId: null,
          layout: null,
          evaluation: null,
          comparison: null,
          loading: false,
          savedLayoutSnapshot: null,
          savedEvaluationSnapshot: null,
        });
      }
    } catch (error) {
      set({ loading: false });
      get().pushToast(`删除案例失败：${errorMessage(error)}`, 'bad');
    } finally {
      set({ mutating: false });
    }
  },

  async deleteCurrentWorkspaceScenario() {
    const { caseId, scenarioId, scenario } = get();
    if (!caseId || !scenarioId) return false;
    if (!scenario || scenario.isReadOnly) {
      get().pushToast('仅可删除工作区草稿情景（只读基准与示例不可删除）', 'warn');
      return false;
    }
    const name = scenario.scenarioMeta.scenarioName ?? scenarioId;
    set({ mutating: true });
    try {
      const result = await api.deleteScenario(caseId, scenarioId);
      const detail = await api.getCase(caseId);
      const cases = await api.listCases();
      set({ caseDetail: detail, cases });
      const fallbackId = result.remainingScenarioIds[0] ?? detail.scenarios[0]?.scenarioId ?? null;
      if (fallbackId) {
        await get().selectScenario(fallbackId);
        await get().refreshComparison();
        const fallbackName =
          detail.scenarios.find((item) => item.scenarioId === fallbackId)?.scenarioName ?? fallbackId;
        get().pushToast(`已删除草稿情景「${name}」，已切到「${fallbackName}」`, 'ok');
      } else {
        set({
          scenario: null,
          scenarioId: null,
          layout: null,
          evaluation: null,
          comparison: null,
          savedLayoutSnapshot: null,
          savedEvaluationSnapshot: null,
        });
        get().pushToast(`已删除草稿情景「${name}」`, 'ok');
      }
      return true;
    } catch (error) {
      get().pushToast(`删除情景失败：${errorMessage(error)}`, 'bad');
      return false;
    } finally {
      set({ mutating: false });
    }
  },

  /* ---------------- 阶段 5B-2：本次运行求解设置内存覆写 ---------------- */

  setSolverOptOverride(view, note = null) {
    // 纯内存：不入撤回栈、不落盘；切换情景时统一清空（见 selectScenario）
    set({ solverOptOverride: view, solverOptOverrideNote: view ? note : null });
  },

  /* ---------------- 阶段 5B-2：可行域运行态 ---------------- */

  toggleFeasibility(enabled) {
    const next = enabled ?? !get().feasibilityEnabled;
    set({
      feasibilityEnabled: next,
      ...(next
        ? {}
        : {
            feasibilityData: null,
            hoveredFeasibilityCell: null,
            feasibilityError: null,
            feasibilityLoading: false,
          }),
    });
    if (next) scheduleFeasibility(get, set);
  },

  setFeasibilityGridStepM(stepM) {
    if (!Number.isFinite(stepM) || stepM <= 0) return;
    set({ feasibilityGridStepM: stepM });
    scheduleFeasibility(get, set);
  },

  setFeasibilityAllowRotation(allow) {
    set({ feasibilityAllowRotation: allow });
    scheduleFeasibility(get, set);
  },

  setHoveredFeasibilityCell: (cell) => set({ hoveredFeasibilityCell: cell }),

  refreshFeasibility() {
    scheduleFeasibility(get, set);
  },

  snapSelectedRoleToFeasible() {
    const state = get();
    const { feasibilityData, selection, layout } = state;
    const roleId = selection?.type === 'role' ? selection.id : null;
    if (!roleId || !layout || !feasibilityData || feasibilityData.roleId !== roleId) return;
    const nearest = feasibilityData.nearestFeasible;
    if (!nearest) {
      state.pushToast('当前位置附近没有可行位，无法吸附', 'warn');
      return;
    }
    if (state.scenario?.isReadOnly ?? true) {
      state.pushToast('只读基准不可编辑：克隆为草稿后可执行吸附', 'warn');
      return;
    }
    const next = clone(layout);
    const placement = next.placements.find((item) => item.targetRef.id === roleId);
    if (!placement) return;
    if (placement.isLocked) {
      state.pushToast('该工位已锁定，解锁后才可吸附', 'warn');
      return;
    }
    // 走既有可撤回路径：先压栈，再改坐标 / 旋转，最后复用 150 ms 防抖试算（Ctrl+Z 可撤回）
    state.pushHistory();
    placement.posX = round3(nearest.posX);
    placement.posY = round3(nearest.posY);
    placement.rotationDeg = (((nearest.rotationDeg || 0) % 360) + 360) % 360;
    set({ layout: next, dirty: true, changedRoleIds: [roleId], hoveredFeasibilityCell: null });
    scheduleEvaluate(get, set);
    state.pushToast(snapToastText(nearest), 'ok');
  },
}));

/** 常用查表（组件内禁止再各自遍历主锚点） */
export function findRole(detail: CaseDetail | null, roleId: string): AnchorRole | undefined {
  return detail?.anchors.manufacturingRoles.find((role) => role.id === roleId);
}

export function findFlowSpec(detail: CaseDetail | null, flowId: string): AnchorFlowSpec | undefined {
  return detail?.anchors.materialFlowSpecs.find((spec) => spec.id === flowId);
}
