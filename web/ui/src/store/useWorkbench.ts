import { api, ApiError, isAbortError } from '../api/client';
import type {
  AnchorFlowSpec,
  AnchorRole,
  CaseDetail,
  CaseSummary,
  ComparisonPayload,
  EvaluationPayload,
  FlowElementRequest,
  Layout2D,
  Point,
  ScenarioPayload,
  StationElementRequest,
} from '../api/types';
import {
  distance,
  snapToGrid,
  type Viewport,
} from '../utils/coords';
import { exportCanvasSvgFile } from '../utils/exportSvg';
import { canSaveState } from '../utils/saveGuard';
import { create } from 'zustand';

export type NavKey = 'canvas' | 'flows' | 'ledger' | 'compare' | 'governance' | 'optimize';
export type ViewMode = 'business' | 'engineering';
export type Tool = 'select' | 'pan' | 'ruler' | 'corridor';
export type RouteMode = 'actual' | 'euclid' | 'both';
export type SelectionType = 'role' | 'edge' | 'flow' | 'obstacle' | 'node';
export type ToastKind = 'info' | 'ok' | 'warn' | 'bad';

export interface Selection {
  type: SelectionType;
  id: string;
}

export interface Layers {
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

  loading: boolean;
  error: string | null;
  toasts: Toast[];
  elementDialog: ElementDialogState | null;
  pendingCorridorFrom: string | null;
  pendingPlace: PlaceKind | null;
  cloneOpen: boolean;
  pendingDelete: Selection | null;
  helpOpen: boolean;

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
    set({
      scenario,
      layout: (scenario.views.layout_2d ?? null) as Layout2D | null,
      evaluation: scenario.evaluation,
      isPreview: false,
      previewError: null,
      dirty: false,
      saving: false,
      history: [],
      future: [],
      savedAt: new Date().toISOString(),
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

  loading: false,
  error: null,
  toasts: [],
  elementDialog: null,
  pendingCorridorFrom: null,
  pendingPlace: null,
  cloneOpen: false,
  pendingDelete: null,
  helpOpen: false,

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
        set({ loading: false, scenario: null, scenarioId: null, layout: null, evaluation: null });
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
  setHeatmapMode: (mode) => set((state) => ({ layers: { ...state.layers, heatmapMode: mode } })),
  select: (selection) => set({ selection, inspTab: 'basic' }),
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
    set((state) => ({ toasts: [...state.toasts.slice(-2), { id, message, kind }] }));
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
      set({
        scenario,
        layout: (scenario.views.layout_2d ?? null) as Layout2D | null,
        evaluation: scenario.evaluation,
        isPreview: false,
        dirty: false,
        history: [],
        future: [],
        selection: { type: 'role', id: created.roleId },
        elementDialog: null,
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
      set({
        scenario,
        layout: (scenario.views.layout_2d ?? null) as Layout2D | null,
        evaluation: scenario.evaluation,
        isPreview: false,
        dirty: false,
        history: [],
        future: [],
        selection: { type: 'flow', id: created.flowId },
        elementDialog: null,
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
      set({
        scenario,
        layout: (scenario.views.layout_2d ?? null) as Layout2D | null,
        evaluation: scenario.evaluation,
        isPreview: false,
        previewError: null,
        dirty: false,
        history: [],
        future: [],
        selection: null,
        pendingDelete: null,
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
      set({
        scenario,
        layout: (scenario.views.layout_2d ?? null) as Layout2D | null,
        evaluation: scenario.evaluation,
        isPreview: false,
        previewError: null,
        dirty: false,
        history: [],
        future: [],
        selection: null,
        pendingDelete: null,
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
}));

/** 常用查表（组件内禁止再各自遍历主锚点） */
export function findRole(detail: CaseDetail | null, roleId: string): AnchorRole | undefined {
  return detail?.anchors.manufacturingRoles.find((role) => role.id === roleId);
}

export function findFlowSpec(detail: CaseDetail | null, flowId: string): AnchorFlowSpec | undefined {
  return detail?.anchors.materialFlowSpecs.find((spec) => spec.id === flowId);
}
