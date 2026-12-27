import * as Tabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { api, ApiError } from '../api/client';
import type {
  AdoptCandidateResponse,
  CaseDetail,
  CongestionPayload,
  EdgeClosurePayload,
  FleetReductionPayload,
  HexalyExportRequest,
  HexalyImportResponse,
  JobView,
  Layout2D,
  MipBackend,
  OptimizationCandidate,
  OptimizeRequest,
  ParetoSubmitResponse,
  SensitivityPayload,
  SolverCapabilities,
  SolverOptView,
  SolverStats,
  VolumeSweepPayload,
} from '../api/types';
import { AdoptCandidateDialog } from '../components/AdoptCandidateDialog';
import { AutoSlotDialog } from '../components/AutoSlotDialog';
import { HexalyImportDialog } from '../components/HexalyImportDialog';
import { ParetoPanel } from '../components/ParetoPanel';
import { SimioBridgeDialog } from '../components/SimioBridgeDialog';
import { SolverSettingsForm } from '../components/SolverSettingsForm';
import { findRole, useWorkbench } from '../store/useWorkbench';
import {
  barPercent,
  businessWarningText,
  capacitySourceLabel,
  conflictTypeLabel,
  edgeDisplayName,
  fmt,
  fmtSignedPct,
  gradeTone,
  jobStatusLabel,
  modeLabel,
  parseMultipliers,
  peakFactorSourceLabel,
  reasonLabel,
  slotBusinessLabel,
  solverMethodLabel,
  warningsSummaryText,
  type WarningTextContext,
} from '../utils/labels';
import {
  bestBoundText,
  fallbackReasonText,
  mipBackendLabel,
  mipGapText,
  primaryProvenRound,
  solverBackendLabel,
  solverCapabilityBadge,
} from '../utils/stage4b';
import {
  namesText,
  parseOptionalAmount,
  parseOptionalCount,
  relocatedRoleNames,
} from '../utils/stage5b';
import { congestionSimioBadge } from '../utils/stage6a';
import { PageShell } from './PageShell';

/** 当前情景没有求解视图时的回退情景（基准算例中仅该情景带 solver_opt.json） */
const FALLBACK_SCENARIO_ID = 's02_improved';
const DEFAULT_MULTIPLIERS = '0.8, 1.0, 1.2, 1.5';
const POLL_INTERVAL_MS = 700;
const TERMINAL_STATUS = ['completed', 'failed', 'cancelled'];

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : String(error);
}

function equipmentName(caseDetail: CaseDetail | null, id: string): string {
  return caseDetail?.anchors.handlingEquipmentProfiles.find((item) => item.id === id)?.displayName ?? id;
}

export function OptimizePage() {
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenario = useWorkbench((s) => s.scenario);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const layout = useWorkbench((s) => s.layout);
  const viewMode = useWorkbench((s) => s.viewMode);
  const select = useWorkbench((s) => s.select);
  const setNav = useWorkbench((s) => s.setNav);
  const requestFit = useWorkbench((s) => s.requestFit);
  const pushToast = useWorkbench((s) => s.pushToast);
  const refreshCase = useWorkbench((s) => s.refreshCase);
  const refreshComparison = useWorkbench((s) => s.refreshComparison);
  const refreshScenarioViews = useWorkbench((s) => s.refreshScenarioViews);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);

  const isEngineering = viewMode === 'engineering';
  const currentView = (scenario?.views?.solver_opt ?? null) as SolverOptView | null;
  const isReadOnly = scenario?.isReadOnly ?? true;

  // ---- 阶段 5B-2：自动候选槽位装配出的本次运行内存覆写（不入撤回栈、不落盘；切情景即失效） ----
  const solverOptOverride = useWorkbench((s) => s.solverOptOverride);
  const solverOptOverrideNote = useWorkbench((s) => s.solverOptOverrideNote);
  const setSolverOptOverride = useWorkbench((s) => s.setSolverOptOverride);
  const [autoSlotOpen, setAutoSlotOpen] = useState(false);

  // ---- 阶段 5B-2：模式切换（单次最优寻优 / 预算折中与备选走廊）与 #18 可选搬迁预算约束 ----
  const [runMode, setRunMode] = useState<'single' | 'pareto'>('single');
  const [maxBudgetText, setMaxBudgetText] = useState('');
  const [maxRelocatedText, setMaxRelocatedText] = useState('');

  const [tab, setTab] = useState('optimize');

  // ---- 求解视图（当前情景优先，缺失时回退到带 solver_opt 的情景，仅作只读预览 / 本次运行约束） ----
  const [fallbackView, setFallbackView] = useState<SolverOptView | null>(null);
  const [fallbackScenarioId, setFallbackScenarioId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [useOverride, setUseOverride] = useState(true);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // ---- 阶段 4B-2：求解后端能力、本次运行求解方法与多核开关 ----
  const [caps, setCaps] = useState<SolverCapabilities | null>(null);
  const [capsError, setCapsError] = useState<string | null>(null);
  /** 本次运行求解方法：view = 按情景配置；qap_mip = 精确整数规划（仅本次运行，不写入情景） */
  const [runMethod, setRunMethod] = useState<'view' | 'qap_mip'>('view');
  const [mipBackend, setMipBackend] = useState<MipBackend>('auto');
  const [multiCore, setMultiCore] = useState(false);

  // ---- 阶段 4B-2：Hexaly 工作簿导出与回传 ----
  const [exportBusy, setExportBusy] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);

  // ---- 寻优任务 ----
  const [job, setJob] = useState<JobView | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [jobError, setJobError] = useState<string | null>(null);
  const [adoptOpen, setAdoptOpen] = useState(false);
  const [adoptRank, setAdoptRank] = useState<number | null>(null);
  const [adoptBusy, setAdoptBusy] = useState(false);
  const [adoptError, setAdoptError] = useState<string | null>(null);
  const [adopted, setAdopted] = useState<AdoptCandidateResponse | null>(null);
  /** 阶段 5B-2：Pareto 前沿采纳时记住被采纳的点，用于采纳成功后展示已移动工位中文名 */
  const [adoptPoint, setAdoptPoint] = useState<OptimizationCandidate | null>(null);

  // ---- 敏感性压测 ----
  const [sensMode, setSensMode] = useState<'volume_sweep' | 'edge_closure' | 'fleet_reduction'>(
    'volume_sweep',
  );
  const [multiplierText, setMultiplierText] = useState(DEFAULT_MULTIPLIERS);
  const [closedEdgeIds, setClosedEdgeIds] = useState<string[]>([]);
  const [fleetEquipmentId, setFleetEquipmentId] = useState('');
  const [fleetDeltaQty, setFleetDeltaQty] = useState(-1);
  const [sensResult, setSensResult] = useState<SensitivityPayload | null>(null);
  const [sensBusy, setSensBusy] = useState(false);
  const [sensError, setSensError] = useState<string | null>(null);

  // ---- 高峰拥堵 ----
  const [congResult, setCongResult] = useState<CongestionPayload | null>(null);
  const [congBusy, setCongBusy] = useState(false);
  const [congError, setCongError] = useState<string | null>(null);
  const [peakOverrideText, setPeakOverrideText] = useState('');

  /**
   * 阶段 5A–6A 审计 P1-02：拥堵页仿真校准徽标与对比页 #10 完全同源。
   * 仿真参数基于旧版布局时一律黄色「待重跑」，绝不洗白为「已校准」。
   */
  const congestionBadge = useMemo(
    () =>
      congestionSimioBadge({
        hasDesSim: congResult?.hasDesSim ?? false,
        isUnapprovedAssumption: congResult?.assumptions.isUnapprovedAssumption ?? false,
        simioStale: congResult?.simioStale ?? false,
        simioCalibrationStatus: congResult?.simioCalibrationStatus ?? 'none',
      }),
    [congResult],
  );

  // ---- 阶段 6A-2：Simio 双向桥（导出仿真包 / 导入校准结果） ----
  const [simioExportOpen, setSimioExportOpen] = useState(false);
  const [simioImportOpen, setSimioImportOpen] = useState(false);

  /** 采纳候选后会自动切到新草稿：跳过那次情景切换的结果清空，保留候选与采纳回执 */
  const skipResetRef = useRef<string | null>(null);

  /** 业务视角提示脱敏上下文：工位 / 槽位 / 设备中文名与流线中文名（工程视角不脱敏） */
  const warnCtx = useMemo<WarningTextContext>(() => {
    const roles = caseDetail?.anchors.manufacturingRoles ?? [];
    const equipments = caseDetail?.anchors.handlingEquipmentProfiles ?? [];
    const flows = caseDetail?.anchors.materialFlowSpecs ?? [];
    const slots = (currentView ?? fallbackView)?.candidateSlots ?? [];
    return {
      roleNameById: Object.fromEntries(roles.map((item) => [item.id, item.displayName])),
      slotLabelById: Object.fromEntries(
        slots.map((item, index) => [item.slotId, slotBusinessLabel(index)]),
      ),
      equipmentNameById: Object.fromEntries(equipments.map((item) => [item.id, item.displayName])),
      flows: flows.map((item) => ({ flowId: item.id, displayName: item.displayName })),
    };
  }, [caseDetail, currentView, fallbackView]);

  useEffect(() => {
    let cancelled = false;
    if (currentView || !caseId) {
      setFallbackView(null);
      setFallbackScenarioId(null);
      setLoadError(null);
      return;
    }
    api
      .getScenario(caseId, FALLBACK_SCENARIO_ID)
      .then((payload) => {
        if (cancelled) return;
        const view = (payload.views?.solver_opt ?? null) as SolverOptView | null;
        setFallbackView(view);
        setFallbackScenarioId(view ? payload.scenarioId : null);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setFallbackView(null);
        setFallbackScenarioId(null);
        setLoadError(error instanceof ApiError ? error.message : '求解视图读取失败');
      });
    return () => {
      cancelled = true;
    };
  }, [caseId, currentView]);

  // 进入页面即探测求解后端能力（只读；探测失败不影响寻优，仅不展示徽标）
  useEffect(() => {
    let cancelled = false;
    api
      .getSolverCapabilities()
      .then((payload) => {
        if (cancelled) return;
        setCaps(payload);
        setCapsError(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setCaps(null);
        setCapsError(error instanceof ApiError ? error.message : '求解后端能力探测失败');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 切换情景即清空上一情景的推演结果，避免跨情景误读
  useEffect(() => {
    if (skipResetRef.current && skipResetRef.current === scenarioId) {
      skipResetRef.current = null;
      return;
    }
    setJob(null);
    setJobError(null);
    setAdopted(null);
    setAdoptOpen(false);
    setAdoptPoint(null);
    setSensResult(null);
    setSensError(null);
    setCongResult(null);
    setCongError(null);
    setClosedEdgeIds([]);
    setSaveError(null);
    setExportError(null);
    setImportOpen(false);
    setSimioExportOpen(false);
    setSimioImportOpen(false);
  }, [scenarioId]);

  useEffect(() => {
    if (fleetEquipmentId) return;
    const first = caseDetail?.anchors.handlingEquipmentProfiles[0];
    if (first) setFleetEquipmentId(first.id);
  }, [caseDetail, fleetEquipmentId]);

  // 任务轮询：排队 / 运行中每 700ms 取一次状态，完成后停止
  useEffect(() => {
    const jobId = job?.jobId;
    if (!jobId || !job || TERMINAL_STATUS.includes(job.status)) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      api
        .getJob(jobId)
        .then((next) => {
          if (!cancelled) setJob(next);
        })
        .catch((error: unknown) => {
          if (cancelled) return;
          setJobError(errorText(error));
          window.clearInterval(timer);
        });
    }, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [job?.jobId, job?.status]);

  const view = currentView ?? fallbackView;
  const fallbackName =
    caseDetail?.scenarios.find((item) => item.scenarioId === fallbackScenarioId)?.scenarioName ??
    fallbackScenarioId ??
    FALLBACK_SCENARIO_ID;
  const sourceLabel = currentView
    ? `来源：当前情景「${scenario?.scenarioMeta.scenarioName ?? scenarioId}」`
    : `当前情景没有求解视图，以下内容取自「${fallbackName}」（只读预览）`;

  const isRunning = Boolean(job && !TERMINAL_STATUS.includes(job.status));
  const canRun = Boolean(
    caseId && scenarioId && (solverOptOverride || currentView || (fallbackView && useOverride)),
  );

  // ---- 阶段 4B-2：本次运行求解方法、后端选择与多核开关的可见性 ----
  const effectiveMethod =
    runMethod === 'qap_mip' ? 'qap_mip' : (solverOptOverride?.solverMethod ?? view?.solverMethod ?? '');
  const gurobiAvailable = Boolean(caps?.gurobi?.available);
  const showBackendOptions = effectiveMethod === 'qap_mip' && gurobiAvailable;
  const showMultiCore = showBackendOptions && mipBackend !== 'ortools';
  const badge = solverCapabilityBadge(caps);

  // 导出 / 回传：当前情景没有 solver_opt 且未勾选借用配置时一律禁用并给出原因
  const canExport = Boolean(
    caseId && scenarioId && (solverOptOverride || currentView || (fallbackView && useOverride)),
  );
  const exportBlockedReason = canExport
    ? null
    : '当前情景没有求解视图：请先勾选上方的借用求解视图，或复制到当前草稿后再导出。';
  const importOverrideView = solverOptOverride
    ? solverOptOverride
    : !currentView && fallbackView && useOverride
      ? fallbackView
      : null;

  // ---- 阶段 5B-2：Pareto 提交沿用本次运行覆写（自动槽位内存覆写 / 精确整数规划 / 借用视图） ----
  const paretoOverrideView: SolverOptView | null = solverOptOverride
    ? runMethod === 'qap_mip'
      ? { ...solverOptOverride, solverMethod: 'qap_mip' }
      : solverOptOverride
    : runMethod === 'qap_mip' && view
      ? { ...view, solverMethod: 'qap_mip' }
      : !currentView && fallbackView && useOverride
        ? fallbackView
        : null;
  const paretoSettingsNote = `本次运行沿用「单次最优寻优」的求解设置：求解方法 ${solverMethodLabel(
    paretoOverrideView?.solverMethod ?? view?.solverMethod ?? '',
  )}、求解后端 ${mipBackendLabel(mipBackend)}、${
    multiCore ? '多核加速' : '单线程可复现'
  }；如需调整请切回「单次最优寻优」模式。`;

  /** 阶段 5B-2：切换模式即清空上一模式的任务结果，避免跨模式误读（任务运行中禁止切换） */
  const handleModeChange = (next: 'single' | 'pareto') => {
    if (next === runMode) return;
    setRunMode(next);
    setJob(null);
    setJobError(null);
    setAdopted(null);
    setAdoptOpen(false);
    setAdoptPoint(null);
  };

  const existingScenarioIds = useMemo(
    () => (caseDetail?.scenarios ?? []).map((item) => item.scenarioId),
    [caseDetail],
  );

  const handleSaveView = async (next: SolverOptView) => {
    if (!caseId || !scenarioId) return;
    setSaveBusy(true);
    setSaveError(null);
    try {
      await api.saveSolverOpt(caseId, scenarioId, next);
      await refreshScenarioViews();
      pushToast('已保存求解设置（仅写入当前草稿）', 'ok');
    } catch (error) {
      setSaveError(errorText(error));
    } finally {
      setSaveBusy(false);
    }
  };

  const handleSubmitOptimize = async () => {
    if (!caseId || !scenarioId) return;
    // 阶段 5B-2：可选搬迁预算约束（留空不传该字段，保持既有请求行为不变）
    const budget = parseOptionalAmount(maxBudgetText, '搬迁预算上限');
    const relocated = parseOptionalCount(maxRelocatedText, '最多搬迁工位数');
    if (budget.error || relocated.error) {
      setJobError(budget.error ?? relocated.error);
      return;
    }
    setSubmitting(true);
    setJobError(null);
    setAdopted(null);
    setAdoptPoint(null);
    try {
      const payload: OptimizeRequest = {
        mipBackend,
        gurobiThreads: multiCore ? 0 : 1,
      };
      if (budget.value !== null) payload.maxRelocationBudget = budget.value;
      if (relocated.value !== null) payload.maxRelocatedCount = relocated.value;
      if (solverOptOverride) {
        // 阶段 5B-2：自动候选槽位内存覆写优先（仅本次运行生效，不写入情景、不改基准）
        payload.solverOptOverride =
          runMethod === 'qap_mip'
            ? { ...solverOptOverride, solverMethod: 'qap_mip' }
            : solverOptOverride;
      } else if (runMethod === 'qap_mip' && view) {
        // 本次运行显式选择精确整数规划时，用求解视图副本覆盖 solverMethod（不写入情景、不改基准）
        payload.solverOptOverride = { ...view, solverMethod: 'qap_mip' };
      } else if (!currentView) {
        payload.solverOptOverride = (fallbackView ?? undefined) as SolverOptView | undefined;
      }
      const created = await api.submitOptimize(caseId, scenarioId, payload);
      setJob({
        jobId: created.jobId,
        caseId: created.caseId,
        scenarioId: created.scenarioId,
        solverMethod: created.solverMethod,
        status: created.status,
        progress: 0,
        elapsedSec: 0,
        candidates: [],
        baseline: null,
        warnings: [],
        solverStats: {},
        error: null,
        createdAt: '',
        updatedAt: '',
      });
    } catch (error) {
      setJobError(errorText(error));
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancelJob = async () => {
    if (!job) return;
    setJobError(null);
    try {
      setJob(await api.cancelJob(job.jobId));
    } catch (error) {
      setJobError(errorText(error));
    }
  };

  const handleAdopt = async (payload: {
    newScenarioId: string;
    scenarioName: string;
    description?: string;
  }) => {
    if (!job || adoptRank === null) return;
    setAdoptBusy(true);
    setAdoptError(null);
    try {
      const created = await api.adoptCandidate(job.jobId, adoptRank, payload);
      await refreshCase();
      skipResetRef.current = created.scenarioId;
      await selectScenario(created.scenarioId);
      // 采纳后立即刷新对比表：画布 KPI 需立刻拿到新草稿的对比行，避免误标「当前情景为对比基线」
      await refreshComparison();
      setAdopted(created);
      setAdoptOpen(false);
      // 阶段 5B-2：采纳 Pareto 前沿点时提示已合并写入的备选走廊中文名（读响应 openedCorridors）
      const openedNames = (created.openedCorridors ?? [])
        .map((item) => (item.label ?? '').trim())
        .filter((name) => name.length > 0);
      pushToast(
        openedNames.length > 0
          ? `已采纳候选 ${created.rank} 为未批准草稿「${created.scenarioName}」，已合并写入备选走廊：${openedNames.join('、')}`
          : `已采纳候选 ${created.rank} 为未批准草稿「${created.scenarioName}」`,
        'ok',
      );
    } catch (error) {
      setAdoptError(errorText(error));
    } finally {
      setAdoptBusy(false);
    }
  };

  /** 导出 6 页签 Hexaly 求解工作簿（零写盘；无自身求解视图时自动带 solverOptOverride） */
  const handleExportHexaly = async () => {
    if (!caseId || !scenarioId) return;
    setExportBusy(true);
    setExportError(null);
    try {
      const body: HexalyExportRequest = {};
      if (solverOptOverride) body.solverOptOverride = solverOptOverride;
      else if (!currentView && fallbackView) body.solverOptOverride = fallbackView;
      await api.exportHexalyExcel(caseId, scenarioId, body);
      pushToast(
        '已导出 6 页签工作簿；请使用正版 Microsoft Excel（启用 Analytic Solver 加载项）打开并点击 Optimize 求解，保存后可点击旁侧按钮回传。',
        'ok',
      );
    } catch (error) {
      setExportError(errorText(error));
    } finally {
      setExportBusy(false);
    }
  };

  /** 回传工作簿采纳为草稿：与阶段 3 采纳同一基线更新逻辑，绝不误标新草稿为对比基线 */
  const handleHexalyAdopted = async (result: HexalyImportResponse) => {
    const newScenarioId = result.newScenarioId;
    if (!newScenarioId) return;
    await refreshCase();
    skipResetRef.current = newScenarioId;
    await selectScenario(newScenarioId);
    // 采纳后立即刷新对比表：画布 KPI 需立刻拿到新草稿的对比行，避免误标「当前情景为对比基线」
    await refreshComparison();
    pushToast(
      `已采纳回传排布为未批准草稿「${result.scenarioName ?? newScenarioId}」`,
      'ok',
    );
    setNav('canvas');
  };

  const handleRunSensitivity = async () => {
    if (!caseId || !scenarioId) return;
    setSensBusy(true);
    setSensError(null);
    try {
      if (sensMode === 'volume_sweep') {
        const parsed = parseMultipliers(multiplierText);
        if (parsed.error) {
          setSensError(parsed.error);
          return;
        }
        setSensResult(await api.runSensitivity(caseId, scenarioId, { mode: 'volume_sweep', multipliers: parsed.values }));
      } else if (sensMode === 'edge_closure') {
        if (closedEdgeIds.length === 0) {
          setSensError('请至少勾选一条要封闭的通道段。');
          return;
        }
        setSensResult(
          await api.runSensitivity(caseId, scenarioId, { mode: 'edge_closure', closedEdgeIds }),
        );
      } else {
        if (!fleetEquipmentId) {
          setSensError('请选择要减配的设备。');
          return;
        }
        if (!Number.isInteger(fleetDeltaQty) || fleetDeltaQty >= 0) {
          setSensError('减配数量须为负整数（例如 -1）。');
          return;
        }
        setSensResult(
          await api.runSensitivity(caseId, scenarioId, {
            mode: 'fleet_reduction',
            fleetDelta: [{ equipmentId: fleetEquipmentId, deltaQty: fleetDeltaQty }],
          }),
        );
      }
    } catch (error) {
      setSensError(errorText(error));
    } finally {
      setSensBusy(false);
    }
  };

  const handleRunCongestion = async (withOverride: boolean) => {
    if (!caseId || !scenarioId) return;
    setCongBusy(true);
    setCongError(null);
    try {
      const payload: { peakFactorOverride?: number } = {};
      if (withOverride) {
        const parsed = Number(peakOverrideText);
        if (!Number.isFinite(parsed) || parsed <= 0) {
          setCongError('覆盖尖峰系数须为大于 0 的数字。');
          return;
        }
        payload.peakFactorOverride = parsed;
      }
      setCongResult(await api.runCongestion(caseId, scenarioId, payload));
    } catch (error) {
      setCongError(errorText(error));
    } finally {
      setCongBusy(false);
    }
  };

  const locateEdge = (edgeId: string) => {
    select({ type: 'edge', id: edgeId });
    requestFit();
    setNav('canvas');
  };

  /** 阶段 6A-2：Simio 校准写回后刷新情景视图与对比表，并重跑拥堵推演展示校准后的口径 */
  const handleSimioCommitted = async () => {
    if (!caseId || !scenarioId) return;
    await refreshCase();
    await refreshScenarioViews();
    await refreshComparison();
    await handleRunCongestion(false);
  };

  // 高峰拥堵参数触发区：尚无结论时独占整行；有结论后与「高峰假设与容量口径」卡片并排
  const congestionTriggerPanel = (
    <div className="panel-card">
      <h3>高峰拥堵与交叉冲突</h3>
      <p className="panel-lead">
        无副作用推演：按周期车次 × 高峰尖峰系数折算各段通道的高峰饱和度，并列出混行与逆流冲突；点击表格行可跳回画布定位该通道段。
      </p>
      <div className="inline-form">
        <button
          type="button"
          className="btn btn-primary"
          disabled={congBusy}
          onClick={() => void handleRunCongestion(false)}
        >
          {congBusy ? '推演中…' : '运行高峰拥堵推演'}
        </button>
        <div className="field">
          <label htmlFor="cong-peak">覆盖尖峰系数（可选）</label>
          <input
            id="cong-peak"
            type="number"
            step={0.05}
            min={0.1}
            placeholder="例如 2.0"
            value={peakOverrideText}
            onChange={(event) => setPeakOverrideText(event.target.value)}
          />
        </div>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={congBusy}
          onClick={() => void handleRunCongestion(true)}
        >
          按覆盖系数重算
        </button>
      </div>
      {congError ? (
        <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{congError}</div>
      ) : null}
    </div>
  );

  return (
    <PageShell
      title="自动排布寻优"
      width="standard"
      lead="显式寻优（QAP / CP-SAT）、敏感性压测与高峰拥堵推演；推演均不修改当前情景"
    >
      <Tabs.Root value={tab} onValueChange={setTab}>
        <Tabs.List className="page-tabs" aria-label="寻优与推演页签">
          <Tabs.Trigger className="page-tab" value="optimize">
            自动排布寻优
          </Tabs.Trigger>
          <Tabs.Trigger className="page-tab" value="sensitivity">
            敏感性压测
          </Tabs.Trigger>
          <Tabs.Trigger className="page-tab" value="congestion">
            高峰拥堵与交叉冲突
          </Tabs.Trigger>
        </Tabs.List>

        {/* ============================ 页签 1：自动排布寻优 ============================ */}
        <Tabs.Content className="tab-body" value="optimize">
          <div className="chip-row" style={{ marginBottom: 8 }}>
            <span className={`mini-pill pill-${badge.tone}`}>{badge.text}</span>
            {capsError ? <span className="page-note">{capsError}</span> : null}
          </div>

          {/* 阶段 5B-2：模式切换（单次最优寻优 / 预算折中与备选走廊）；任务运行中禁止切换 */}
          <div className="chip-row" style={{ marginBottom: 8 }}>
            <button
              type="button"
              className={`chip${runMode === 'single' ? ' active' : ''}`}
              disabled={isRunning}
              onClick={() => handleModeChange('single')}
            >
              单次最优寻优
            </button>
            <button
              type="button"
              className={`chip${runMode === 'pareto' ? ' active' : ''}`}
              disabled={isRunning}
              onClick={() => handleModeChange('pareto')}
            >
              预算折中与备选走廊
            </button>
            <span className="page-note">
              {runMode === 'single'
                ? '单次寻优：返回若干候选排布，可选搬迁预算上限。'
                : '预算折中：按预算档位扫描「投入—搬运距离」前沿，可联合评估备选走廊。'}
            </span>
          </div>
          {isEngineering && caps ? (
            <details className="tech-fold">
              <summary>工程视角：求解后端探测结果</summary>
              <div className="code-block">{JSON.stringify(caps)}</div>
            </details>
          ) : null}

          {loadError ? <p className="page-note">{loadError}</p> : null}

          {!view ? (
            <div className="panel-card">
              <p className="panel-lead">当前案例没有可用的求解视图，无法执行自动排布。</p>
            </div>
          ) : (
            <>
              {currentView || !fallbackView ? null : (
                <div className="rule-card warning">
                  <div className="rule-card-head">
                    <span>当前情景没有求解视图</span>
                    <span className="mini-pill pill-warn">只读预览</span>
                  </div>
                  <div className="tri-part">
                    <div className="k">说明</div>
                    <div className="v">
                      下方求解设置取自「{fallbackName}」。勾选后可用它作为本次寻优约束（仅本次运行有效，不写入当前情景，也不修改基准）；如需长期使用，请复制到当前草稿后编辑保存。
                    </div>
                  </div>
                  <label className="rot-check" style={{ marginTop: 8 }}>
                    <input
                      type="checkbox"
                      checked={useOverride}
                      onChange={(event) => setUseOverride(event.target.checked)}
                    />
                    使用「{fallbackName}」的求解视图作为本次寻优约束
                  </label>
                  {isReadOnly ? null : (
                    <div className="finding-foot">
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={saveBusy}
                        onClick={() => void handleSaveView(fallbackView)}
                      >
                        {saveBusy ? '复制中…' : '复制到当前草稿并编辑'}
                      </button>
                    </div>
                  )}
                </div>
              )}

              <SolverSettingsForm
                view={view}
                sourceLabel={sourceLabel}
                isReadOnly={isReadOnly || !currentView}
                busy={saveBusy}
                error={saveError}
                onSave={(next) => void handleSaveView(next)}
                onCloneRequest={() => setCloneOpen(true)}
              />

              {runMode === 'pareto' ? (
                <ParetoPanel
                  caseId={caseId}
                  scenarioId={scenarioId}
                  caseDetail={caseDetail}
                  layout={layout}
                  job={job}
                  isRunning={isRunning}
                  canRun={canRun}
                  mipBackend={mipBackend}
                  gurobiThreads={multiCore ? 0 : 1}
                  overrideView={paretoOverrideView}
                  settingsNote={paretoSettingsNote}
                  isEngineering={isEngineering}
                  adoptBusy={adoptBusy}
                  onJobCreated={(created: ParetoSubmitResponse) => {
                    setJobError(null);
                    setAdopted(null);
                    setAdoptPoint(null);
                    setJob({
                      jobId: created.jobId,
                      caseId: created.caseId,
                      scenarioId: created.scenarioId,
                      solverMethod: created.solverMethod,
                      status: created.status,
                      jobKind: 'pareto',
                      progress: 0,
                      elapsedSec: 0,
                      candidates: [],
                      baseline: null,
                      warnings: [],
                      solverStats: {},
                      error: null,
                      createdAt: '',
                      updatedAt: '',
                    });
                  }}
                  onCancel={() => void handleCancelJob()}
                  onAdopt={(point) => {
                    setAdoptPoint(point);
                    setAdoptRank(typeof point.frontierRank === 'number' ? point.frontierRank : null);
                    setAdoptError(null);
                    setAdoptOpen(true);
                  }}
                />
              ) : (
              <div className="panel-card">
                <h3>自动排布执行</h3>
                <p className="panel-lead">
                  提交后异步求解，不阻塞也不修改当前情景；每个候选都经阶段 1 权威复核（含硬约束与不可达检查）。
                </p>

                <div className="finding-foot">
                  <button type="button" className="btn btn-sm" onClick={() => setAutoSlotOpen(true)}>
                    自动生成候选槽位…
                  </button>
                  {solverOptOverride ? (
                    <>
                      <span className="mini-pill pill-warn">仅本次运行生效</span>
                      <span className="page-note">
                        {`本次寻优将使用内存覆写（${solverOptOverrideNote ?? '自动候选槽位'}），不写入当前情景。`}
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={() => setSolverOptOverride(null)}
                      >
                        清除本次运行覆写
                      </button>
                    </>
                  ) : (
                    <span className="page-note">
                      可先自动生成候选槽位；采样结果仅用于本次寻优（内存覆写），不写入当前情景。
                    </span>
                  )}
                </div>

                <div className="inline-form">
                  <div className="field">
                    <label htmlFor="opt-run-method">本次运行求解方法</label>
                    <select
                      id="opt-run-method"
                      value={runMethod}
                      onChange={(event) => setRunMethod(event.target.value as 'view' | 'qap_mip')}
                    >
                      <option value="view">
                        {`按情景配置（${solverMethodLabel(solverOptOverride?.solverMethod ?? view.solverMethod)}）`}
                      </option>
                      <option value="qap_mip">精确整数规划（可给出最优性证明）</option>
                    </select>
                  </div>
                  {showBackendOptions ? (
                    <div className="field">
                      <label htmlFor="opt-mip-backend">求解后端</label>
                      <select
                        id="opt-mip-backend"
                        value={mipBackend}
                        onChange={(event) => setMipBackend(event.target.value as MipBackend)}
                      >
                        {(['auto', 'gurobi', 'ortools'] as const).map((item) => (
                          <option key={item} value={item}>
                            {mipBackendLabel(item)}
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : null}
                  {showMultiCore ? (
                    <label className="rot-check">
                      <input
                        type="checkbox"
                        checked={multiCore}
                        onChange={(event) => setMultiCore(event.target.checked)}
                      />
                      启用多核加速
                    </label>
                  ) : null}
                </div>
                {showMultiCore ? (
                  <p className="page-note">多核模式下次优解可能略有波动；默认单线程保证结果可复现。</p>
                ) : null}
                {runMethod === 'qap_mip' ? (
                  <p className="page-note">
                    精确整数规划仅对本次运行生效，不写入当前情景，也不修改基准。
                  </p>
                ) : null}

                {/* 阶段 5B-2：#18 可选搬迁预算约束（留空不传该字段） */}
                <div className="inline-form">
                  <div className="field">
                    <label htmlFor="opt-max-budget">搬迁预算上限（元，可选）</label>
                    <input
                      id="opt-max-budget"
                      type="number"
                      min={0}
                      step={1000}
                      value={maxBudgetText}
                      placeholder="留空表示不限"
                      onChange={(event) => setMaxBudgetText(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="opt-max-relocated">最多搬迁工位数（可选）</label>
                    <input
                      id="opt-max-relocated"
                      type="number"
                      min={0}
                      step={1}
                      value={maxRelocatedText}
                      placeholder="留空表示不限"
                      onChange={(event) => setMaxRelocatedText(event.target.value)}
                    />
                  </div>
                  <span className="mini-pill pill-warn">基于未批准估算</span>
                </div>
                <p className="page-note">
                  留空则不传该字段，请求行为与既有完全一致；填写后仅对本次运行生效，不写入情景。
                </p>

                <div className="inline-form">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={!canRun || submitting || isRunning}
                    onClick={() => void handleSubmitOptimize()}
                  >
                    {submitting ? '提交中…' : isRunning ? '求解中…' : '开始自动排布'}
                  </button>
                  {isRunning ? (
                    <button type="button" className="btn btn-ghost" onClick={() => void handleCancelJob()}>
                      取消
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn"
                    disabled={!canExport || exportBusy}
                    title={exportBlockedReason ?? '导出 6 页签 Analytic Solver / Hexaly 求解工作簿'}
                    onClick={() => void handleExportHexaly()}
                  >
                    {exportBusy ? '导出中…' : '导出 Hexaly 求解工作簿'}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    disabled={!canExport}
                    title={exportBlockedReason ?? '回传已在 Excel 中求解并保存的工作簿'}
                    onClick={() => setImportOpen(true)}
                  >
                    回传 Excel 候选排布
                  </button>
                  {job ? (
                    <span className="mini-pill pill-muted">
                      {jobStatusLabel(job.status)} · 已用 {fmt(job.elapsedSec, 2)} 秒
                    </span>
                  ) : null}
                </div>
                {exportBlockedReason ? (
                  <p className="page-note">{exportBlockedReason}</p>
                ) : null}
                {exportError ? (
                  <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{exportError}</div>
                ) : null}

                {job && !TERMINAL_STATUS.includes(job.status) ? (
                  <div className="progress-line">
                    <div className="bar-track">
                      <div className="bar-fill" style={{ width: `${barPercent(job.progress, 1)}%` }} />
                    </div>
                    <span className="num page-note">{`${fmt(job.progress * 100, 0)}%`}</span>
                  </div>
                ) : null}

                {jobError ? (
                  <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{jobError}</div>
                ) : null}
                {job?.status === 'failed' ? (
                  <div className="rule-card" style={{ marginTop: 8 }}>
                    <div className="rule-card-head">
                      <span>未找到可行解</span>
                      <span className="mini-pill pill-bad">失败</span>
                    </div>
                    <div className="tri-part">
                      <div className="k">原因</div>
                      <div className="v">{job.error ?? '求解器未返回可行方案。'}</div>
                    </div>
                  </div>
                ) : null}

                {job?.status === 'completed' ? (
                  <>
                    {job.warnings.length > 0 ? (
                      <details className="tech-fold" open={isEngineering}>
                        <summary>{warningsSummaryText(job.warnings)}</summary>
                        <ul className="evidence-list">
                          {job.warnings.map((item, index) => (
                            <li key={index}>{isEngineering ? item : businessWarningText(item, warnCtx)}</li>
                          ))}
                        </ul>
                      </details>
                    ) : null}
                    <SolverStatsBlock stats={job.solverStats} isEngineering={isEngineering} />
                    {job.baseline ? (
                      <div className="stat-mini-grid" style={{ marginTop: 8 }}>
                        <div className="stat-mini">
                          <div className="l">起点 · 主力工艺总距</div>
                          <div className="v num">{`${fmt(job.baseline.metrics.tvdActualPr, 2)} m`}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">起点 · 年化运行成本</div>
                          <div className="v num">{`${fmt(job.baseline.metrics.annualOpex, 0)} 元`}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">起点 · 硬约束违约</div>
                          <div className="v num">{job.baseline.kpiCounts.hardGateViolations}</div>
                        </div>
                        <div className="stat-mini">
                          <div className="l">起点 · 混行/逆流冲突</div>
                          <div className="v num">{job.baseline.crossingSummary.totalConflicts}</div>
                        </div>
                      </div>
                    ) : null}
                    {job.candidates.length === 0 ? (
                      <p className="page-note">本次求解没有返回候选方案。</p>
                    ) : (
                      <div className="candidate-grid" style={{ marginTop: 10 }}>
                        {job.candidates.map((candidate) => (
                          <CandidateCard
                            key={candidate.rank}
                            candidate={candidate}
                            caseDetail={caseDetail}
                            isEngineering={isEngineering}
                            textCtx={warnCtx}
                            disabled={adoptBusy}
                            onAdopt={() => {
                              setAdoptPoint(null);
                              setAdoptRank(candidate.rank);
                              setAdoptError(null);
                              setAdoptOpen(true);
                            }}
                          />
                        ))}
                      </div>
                    )}
                  </>
                ) : null}

              </div>
              )}

              {/* 采纳回执（两种模式共用）：含已移动工位中文名与已合并写入的备选走廊中文名 */}
              {adopted ? (
                <div className="rule-card ok" style={{ marginTop: 10 }}>
                  <div className="rule-card-head">
                    <span>已采纳为未批准草稿</span>
                    <span className="mini-pill pill-ok">候选未批准 · 推演建议</span>
                  </div>
                  <div className="tri-part">
                    <div className="k">草稿</div>
                    <div className="v">
                      「{adopted.scenarioName}」
                      {isEngineering
                        ? `（来源情景 ${adopted.parentScenarioId}，任务 ${adopted.jobId}）`
                        : null}
                    </div>
                  </div>
                  {adoptPoint ? (
                    <div className="tri-part">
                      <div className="k">移动工位</div>
                      <div className="v">
                        {namesText(relocatedRoleNames(adoptPoint, caseDetail?.anchors), '不移动工位')}
                      </div>
                    </div>
                  ) : null}
                  {(adopted.openedCorridors ?? []).length > 0 ? (
                    <div className="tri-part">
                      <div className="k">已合并写入的备选走廊</div>
                      <div className="v">
                        {namesText(
                          (adopted.openedCorridors ?? []).map((item) => item.label),
                          '未开启备选走廊',
                        )}
                      </div>
                    </div>
                  ) : null}
                  <div className="finding-foot">
                    <button type="button" className="btn btn-sm" onClick={() => setNav('canvas')}>
                      在画布查看
                    </button>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </Tabs.Content>

        {/* ============================ 页签 2：敏感性压测 ============================ */}
        <Tabs.Content className="tab-body" value="sensitivity">
          <div className="panel-card">
            <h3>敏感性压测</h3>
            <p className="panel-lead">
              无副作用推演：不写盘、不写库、不改动当前情景；结论用于评审时说明方案对产量、通道与设备变化的敏感度。
            </p>
            <div className="chip-row">
              <button
                type="button"
                className={`chip${sensMode === 'volume_sweep' ? ' active' : ''}`}
                onClick={() => setSensMode('volume_sweep')}
              >
                产量扫表
              </button>
              <button
                type="button"
                className={`chip${sensMode === 'edge_closure' ? ' active' : ''}`}
                onClick={() => setSensMode('edge_closure')}
              >
                主干道封路
              </button>
              <button
                type="button"
                className={`chip${sensMode === 'fleet_reduction' ? ' active' : ''}`}
                onClick={() => setSensMode('fleet_reduction')}
              >
                设备减配
              </button>
            </div>

            {sensMode === 'volume_sweep' ? (
              <div className="inline-form">
                <div className="field">
                  <label htmlFor="sens-multipliers">产量倍率（逗号分隔）</label>
                  <input
                    id="sens-multipliers"
                    type="text"
                    className="cell-input wide"
                    style={{ width: 220, textAlign: 'left' }}
                    value={multiplierText}
                    onChange={(event) => setMultiplierText(event.target.value)}
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={sensBusy}
                  onClick={() => void handleRunSensitivity()}
                >
                  {sensBusy ? '推演中…' : '运行产量扫表'}
                </button>
              </div>
            ) : null}

            {sensMode === 'edge_closure' ? (
              <>
                <p className="page-note">勾选要封闭的通道段（封路后不可达或绕行的流线会在结论中标出）：</p>
                <div className="chip-row">
                  {(layout?.aisleGraph.edges ?? []).map((edge) => {
                    const active = closedEdgeIds.includes(edge.edgeId);
                    return (
                      <button
                        key={edge.edgeId}
                        type="button"
                        className={`chip${active ? ' active' : ''}`}
                        onClick={() =>
                          setClosedEdgeIds((prev) =>
                            prev.includes(edge.edgeId)
                              ? prev.filter((item) => item !== edge.edgeId)
                              : [...prev, edge.edgeId],
                          )
                        }
                      >
                        {edgeDisplayName(layout, edge.edgeId)}
                        {isEngineering ? `（${edge.edgeId}）` : ''}
                        {` · 净宽 ${fmt(edge.widthM, 1)} m`}
                      </button>
                    );
                  })}
                </div>
                <div className="inline-form">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={sensBusy}
                    onClick={() => void handleRunSensitivity()}
                  >
                    {sensBusy ? '推演中…' : '运行封路推演'}
                  </button>
                  <button type="button" className="btn btn-ghost" onClick={() => setClosedEdgeIds([])}>
                    清空勾选
                  </button>
                </div>
              </>
            ) : null}

            {sensMode === 'fleet_reduction' ? (
              <div className="inline-form">
                <div className="field">
                  <label htmlFor="sens-equipment">减配设备</label>
                  <select
                    id="sens-equipment"
                    value={fleetEquipmentId}
                    onChange={(event) => setFleetEquipmentId(event.target.value)}
                  >
                    {(caseDetail?.anchors.handlingEquipmentProfiles ?? []).map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.displayName}（{modeLabel(item.transportMode)}）
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="sens-delta">台数变化（负数）</label>
                  <input
                    id="sens-delta"
                    type="number"
                    step={1}
                    max={-1}
                    value={fleetDeltaQty}
                    onChange={(event) => setFleetDeltaQty(Math.round(Number(event.target.value) || 0))}
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={sensBusy}
                  onClick={() => void handleRunSensitivity()}
                >
                  {sensBusy ? '推演中…' : '运行减配演练'}
                </button>
              </div>
            ) : null}

            {sensError ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{sensError}</div>
            ) : null}
          </div>

          {sensResult?.mode === 'volume_sweep' ? (
            <VolumeSweepResult
              payload={sensResult}
              caseDetail={caseDetail}
              isEngineering={isEngineering}
              textCtx={warnCtx}
            />
          ) : null}
          {sensResult?.mode === 'edge_closure' ? (
            <EdgeClosureResult
              payload={sensResult}
              caseDetail={caseDetail}
              isEngineering={isEngineering}
              textCtx={warnCtx}
            />
          ) : null}
          {sensResult?.mode === 'fleet_reduction' ? (
            <FleetReductionResult
              payload={sensResult}
              caseDetail={caseDetail}
              isEngineering={isEngineering}
              textCtx={warnCtx}
            />
          ) : null}
        </Tabs.Content>

        {/* ============================ 页签 3：高峰拥堵与交叉冲突 ============================ */}
        <Tabs.Content className="tab-body" value="congestion">
          {/* 阶段 6A-2：Simio 双向桥入口 + 校准状态徽标 */}
          <div className="chip-row">
            <button
              type="button"
              className="btn btn-sm"
              disabled={!caseId || !scenarioId}
              onClick={() => setSimioExportOpen(true)}
            >
              导出 Simio 仿真包…
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={!caseId || !scenarioId}
              onClick={() => setSimioImportOpen(true)}
            >
              导入 Simio 校准结果…
            </button>
            {congResult ? (
              <span className={`mini-pill pill-${congestionBadge.tone}`}>{congestionBadge.text}</span>
            ) : null}
          </div>
          {congestionBadge.hint ? (
            <p className="page-note" style={{ color: 'var(--color-warn)' }}>
              {congestionBadge.hint}
            </p>
          ) : null}
          {congResult ? (
            <CongestionResult
              payload={congResult}
              lead={congestionTriggerPanel}
              isEngineering={isEngineering}
              layout={layout}
              textCtx={warnCtx}
              onLocateEdge={locateEdge}
            />
          ) : (
            congestionTriggerPanel
          )}
        </Tabs.Content>
      </Tabs.Root>

      <AdoptCandidateDialog
        open={adoptOpen}
        onOpenChange={setAdoptOpen}
        rank={adoptRank}
        baseScenarioId={scenarioId ?? 'draft'}
        baseScenarioName={scenario?.scenarioMeta.scenarioName ?? '当前情景'}
        existingIds={existingScenarioIds}
        busy={adoptBusy}
        error={adoptError}
        onSubmit={(payload) => void handleAdopt(payload)}
      />

      <AutoSlotDialog
        open={autoSlotOpen}
        onOpenChange={setAutoSlotOpen}
        applyMode="run"
        useLayoutDraft={!isReadOnly && Boolean(layout)}
        template={solverOptOverride ?? view ?? null}
        onApply={(next, count) => setSolverOptOverride(next, `自动候选槽位 ${count} 个`)}
      />

      <HexalyImportDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        overrideView={importOverrideView}
        onAdopted={handleHexalyAdopted}
      />

      {/* 阶段 6A-2：Simio 双向桥（导出零写盘 / 导入两阶段写回草稿） */}
      <SimioBridgeDialog
        open={simioExportOpen}
        onOpenChange={setSimioExportOpen}
        mode="export"
      />
      <SimioBridgeDialog
        open={simioImportOpen}
        onOpenChange={setSimioImportOpen}
        mode="import"
        onCommitted={handleSimioCommitted}
      />
    </PageShell>
  );
}

// ---------------------------------------------------------------------------
// 求解质量（阶段 4B-2）：理论下界 / 最优性间隙 / 后端与回退说明
// ---------------------------------------------------------------------------

function SolverStatsBlock({ stats, isEngineering }: { stats: SolverStats; isEngineering: boolean }) {
  const rounds = stats.rounds ?? [];
  const proven = primaryProvenRound(rounds);
  const fallback = fallbackReasonText(stats.fallbackReason);
  if (!proven && !stats.backend && !fallback) return null;

  return (
    <div className="panel-card" style={{ marginTop: 8 }}>
      <h3>求解质量</h3>
      <div className="stat-mini-grid">
        {proven ? (
          <>
            <div className="stat-mini">
              <div className="l">理论下界</div>
              <div className="v num">{bestBoundText(proven.bestBound)}</div>
            </div>
            <div className="stat-mini">
              <div className="l">最优性间隙</div>
              <div className="v num">{mipGapText(proven.mipGap)}</div>
            </div>
          </>
        ) : null}
        <div className="stat-mini">
          <div className="l">求解后端</div>
          <div className="v" style={{ fontSize: 13 }}>
            {isEngineering ? (stats.backend ?? '—') : solverBackendLabel(stats.backend)}
          </div>
        </div>
        <div className="stat-mini">
          <div className="l">求解轮次</div>
          <div className="v num">{rounds.length}</div>
        </div>
      </div>
      {proven ? (
        <p className="page-note">
          理论下界与最优性间隙取自第 1 轮全局最优（求解器目标值口径），仅用于证明最优性；与上方平台权威总距（米）不是同一量纲。
        </p>
      ) : null}
      {fallback ? <p className="page-note">{fallback}</p> : null}
      {isEngineering ? (
        <details className="tech-fold">
          <summary>工程视角：求解器原始诊断</summary>
          <div className="code-block">
            {`backend: ${stats.backend ?? '—'} · fallbackReason: ${stats.fallbackReason ?? '—'} · branch: ${stats.branch ?? '—'} · version: ${stats.version ?? '—'} · threads: ${stats.threads ?? '—'}`}
          </div>
          {rounds.length > 0 ? (
            <table className="data-table">
              <thead>
                <tr>
                  <th className="r">轮次</th>
                  <th>状态</th>
                  <th className="r">objective</th>
                  <th className="r">bestBound</th>
                  <th className="r">mipGap</th>
                  <th className="r">nodeCount</th>
                  <th className="r">wallTimeSec</th>
                </tr>
              </thead>
              <tbody>
                {rounds.map((item, index) => (
                  <tr key={index}>
                    <td className="r num">{item.round ?? index + 1}</td>
                    <td className="mono">{item.status ?? '—'}</td>
                    <td className="r num">{fmt(item.objective ?? null, 2)}</td>
                    <td className="r num">{fmt(item.bestBound ?? null, 2)}</td>
                    <td className="r num">{fmt(item.mipGap ?? null, 4)}</td>
                    <td className="r num">{item.nodeCount ?? '—'}</td>
                    <td className="r num">{fmt(item.wallTimeSec ?? null, 3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </details>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 候选卡片
// ---------------------------------------------------------------------------

function CandidateCard({
  candidate,
  caseDetail,
  isEngineering,
  textCtx,
  disabled,
  onAdopt,
}: {
  candidate: OptimizationCandidate;
  caseDetail: CaseDetail | null;
  isEngineering: boolean;
  textCtx: WarningTextContext;
  disabled: boolean;
  onAdopt: () => void;
}) {
  const moved = candidate.assignment.filter((item) => item.isRelocated);
  const cleared =
    candidate.kpiCounts.hardGateViolations === 0 && candidate.kpiCounts.unreachableFlows === 0;
  const delta = candidate.deltaVsBaseline;

  return (
    <div className={`candidate-card${candidate.rank === 1 ? ' top1' : ''}`}>
      <h4>
        <span>{`候选 ${candidate.rank}`}</span>
        <span className={`mini-pill ${cleared ? 'pill-ok' : 'pill-bad'}`}>
          {cleared
            ? '违约清零'
            : `违约 ${candidate.kpiCounts.hardGateViolations} · 不可达 ${candidate.kpiCounts.unreachableFlows}`}
        </span>
      </h4>
      <table className="data-table">
        <tbody>
          <tr>
            <td>主力工艺总距（实际）</td>
            <td className="r num">{`${fmt(candidate.metrics.tvdActualPr, 2)} m`}</td>
            <td className="r num">{fmtSignedPct(delta.tvdActualPrPct)}</td>
          </tr>
          <tr>
            <td>通道效率（主力工艺）</td>
            <td className="r num">{`${fmt(candidate.metrics.aisleEffectivenessPrPct, 2)}%`}</td>
            <td className="r num">
              {delta.aisleEffectivenessPrDeltaPct === null
                ? '—'
                : `${delta.aisleEffectivenessPrDeltaPct >= 0 ? '+' : ''}${fmt(delta.aisleEffectivenessPrDeltaPct, 2)} 个百分点`}
            </td>
          </tr>
          <tr>
            <td>年化运行成本</td>
            <td className="r num">{`${fmt(candidate.metrics.annualOpex, 0)} 元`}</td>
            <td className="r num">
              {delta.annualOpexSaving === null
                ? '—'
                : `${delta.annualOpexSaving >= 0 ? '省' : '增'} ${fmt(Math.abs(delta.annualOpexSaving), 0)} 元`}
            </td>
          </tr>
          <tr>
            <td>混行 / 逆流冲突</td>
            <td className="r num">{candidate.crossingSummary.totalConflicts}</td>
            <td className="r num">{delta.crossingConflictsDelta}</td>
          </tr>
        </tbody>
      </table>
      <p className="page-note">
        {`移动工位 ${moved.length} 个 · 加权目标 ${fmt(candidate.objective.score, 2)}`}
        {candidate.warnings.length > 0 ? ` · 提示 ${candidate.warnings.length} 条` : ''}
      </p>
      {candidate.warnings.length > 0 ? (
        <ul className="evidence-list">
          {candidate.warnings.map((item, index) => (
            <li key={index}>{isEngineering ? item : businessWarningText(item, textCtx)}</li>
          ))}
        </ul>
      ) : null}
      {isEngineering && moved.length > 0 ? (
        <details className="tech-fold">
          <summary>工程视角：落位明细</summary>
          <table className="data-table">
            <thead>
              <tr>
                <th>工位</th>
                <th>槽位</th>
                <th className="r">旋转</th>
              </tr>
            </thead>
            <tbody>
              {moved.map((item) => (
                <tr key={item.roleId}>
                  <td>{findRole(caseDetail, item.roleId)?.displayName ?? item.roleId}</td>
                  <td className="mono">{item.slotId}</td>
                  <td className="r num">{`${item.rotationDeg}°`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ) : null}
      <div className="candidate-foot">
        <button type="button" className="btn btn-sm btn-primary" disabled={disabled} onClick={onAdopt}>
          采纳为草稿
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 敏感性压测结果
// ---------------------------------------------------------------------------

function VolumeSweepResult({
  payload,
  caseDetail,
  isEngineering,
  textCtx,
}: {
  payload: VolumeSweepPayload;
  caseDetail: CaseDetail | null;
  isEngineering: boolean;
  textCtx: WarningTextContext;
}) {
  const first = payload.rows[0];
  const last = payload.rows[payload.rows.length - 1];
  const totalPct = first && last && first.tvdActual.total > 0
    ? ((last.tvdActual.total - first.tvdActual.total) / first.tvdActual.total) * 100
    : null;
  const stepRows = payload.fleetStepChanges;

  return (
    <div className="panel-card">
      <h3>产量扫表结论</h3>
      {first && last ? (
        <p className="result-lead">
          {`倍率 ${fmt(first.multiplier, 1)}× → ${fmt(last.multiplier, 1)}× 时，实际搬运总距离由 ${fmt(first.tvdActual.total, 0)} m 增至 ${fmt(last.tvdActual.total, 0)} m（${fmtSignedPct(totalPct)}），年化运行成本由 ${fmt(first.annualOpex, 0)} 元增至 ${fmt(last.annualOpex, 0)} 元。`}
          {stepRows.length > 0
            ? `期间出现 ${stepRows.length} 处需求台数跳变（见下表），需评估设备增配或班次安排。`
            : '期间未出现需求台数跳变。'}
          {payload.rows.some((row) => row.unreachableFlowCount > 0)
            ? '部分倍率下存在不可达流线，方案在该倍率下不成立。'
            : ''}
        </p>
      ) : null}
      <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th className="r">倍率</th>
            <th className="r">总距离 m</th>
            <th className="r">主力工艺 m</th>
            <th className="r">年化成本 元</th>
            <th className="r">不可达流线</th>
            <th>需求台数</th>
          </tr>
        </thead>
        <tbody>
          {payload.rows.map((row) => (
            <tr key={row.multiplier}>
              <td className="r num">{`${fmt(row.multiplier, 2)}×`}</td>
              <td className="r num">{fmt(row.tvdActual.total, 1)}</td>
              <td className="r num">{fmt(row.tvdActual.PR, 1)}</td>
              <td className="r num">{fmt(row.annualOpex, 0)}</td>
              <td className="r num">
                {row.unreachableFlowCount > 0 ? (
                  <span className="mini-pill pill-bad">{row.unreachableFlowCount}</span>
                ) : (
                  '0'
                )}
              </td>
              <td>
                {Object.entries(row.requiredFleetByEquipment)
                  .map(([id, qty]) => `${equipmentName(caseDetail, id)} ${qty} 台`)
                  .join('、') || '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>

      {stepRows.length > 0 ? (
        <>
          <h3 style={{ marginTop: 12 }}>需求台数跳变</h3>
          <table className="data-table">
            <thead>
              <tr>
                <th>设备</th>
                <th className="r">跳变倍率</th>
                <th className="r">台数变化</th>
              </tr>
            </thead>
            <tbody>
              {stepRows.map((item, index) => (
                <tr key={`${item.equipmentId}-${item.multiplier}-${index}`}>
                  <td>{equipmentName(caseDetail, item.equipmentId)}</td>
                  <td className="r num">{`${fmt(item.previousMultiplier, 2)}× → ${fmt(item.multiplier, 2)}×`}</td>
                  <td className="r num">
                    <span className="mini-pill pill-warn">{`${item.fromQty} → ${item.toQty} 台`}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      <details className="tech-fold">
        <summary>按设备负荷率明细</summary>
        <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th className="r">倍率</th>
              <th>设备</th>
              <th className="r">可用台数</th>
              <th className="r">需求台数</th>
              <th className="r">负荷率</th>
              <th>分级</th>
            </tr>
          </thead>
          <tbody>
            {payload.rows.flatMap((row) =>
              row.loadRatioByEquipment.map((item) => (
                <tr key={`${row.multiplier}-${item.equipmentId}`}>
                  <td className="r num">{`${fmt(row.multiplier, 2)}×`}</td>
                  <td>{item.displayName}</td>
                  <td className="r num">{item.availableQty}</td>
                  <td className="r num">{item.requiredFleet}</td>
                  <td className="r num">
                    {item.utilizationPct === null ? '—' : `${fmt(item.utilizationPct, 1)}%`}
                  </td>
                  <td>
                    <span className={`mini-pill pill-${gradeTone(item.grade)}`}>{item.gradeLabel}</span>
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
        </div>
        {isEngineering ? (
          <div className="code-block">{`materialIds: ${JSON.stringify(payload.materialIds)}`}</div>
        ) : null}
      </details>

      {payload.warnings.length > 0 ? (
        <ul className="evidence-list">
          {payload.warnings.map((item, index) => (
            <li key={index}>{isEngineering ? item : businessWarningText(item, textCtx)}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function EdgeClosureResult({
  payload,
  caseDetail,
  isEngineering,
  textCtx,
}: {
  payload: EdgeClosurePayload;
  caseDetail: CaseDetail | null;
  isEngineering: boolean;
  textCtx: WarningTextContext;
}) {
  const hoursDelta = Object.entries(payload.handlingHoursDeltaByEquipment).filter(
    ([, value]) => Math.abs(value) > 1e-9,
  );
  return (
    <div className="panel-card">
      <h3>主干道封路结论</h3>
      <p className="result-lead">
        {`封闭 ${payload.closedEdgeIds.length} 条通道段后，实际搬运总距离由 ${fmt(payload.baseline.tvdActual.total, 0)} m 变为 ${fmt(payload.closed.tvdActual.total, 0)} m（${fmtSignedPct(payload.tvdActualIncreasePct)}），`}
        {`新增不可达流线 ${payload.newlyUnreachableFlows.length} 条、改道绕行 ${payload.reroutedFlows.length} 条，`}
        {`不可达流线总数 ${payload.baseline.unreachableFlowCount} → ${payload.closed.unreachableFlowCount}。`}
        {hoursDelta.length > 0
          ? `搬运工时变化：${hoursDelta
              .map(([id, value]) => `${equipmentName(caseDetail, id)} ${value >= 0 ? '+' : ''}${fmt(value, 2)} 小时`)
              .join('、')}。`
          : '各设备搬运工时无变化。'}
      </p>

      {payload.missingEdgeIds.length > 0 ? (
        <p className="page-note" style={{ color: 'var(--color-bad)' }}>
          {`以下通道段在当前情景中不存在，已忽略：${payload.missingEdgeIds.join('、')}`}
        </p>
      ) : null}

      {payload.newlyUnreachableFlows.length > 0 ? (
        <>
          <h3>新增不可达流线</h3>
          <table className="data-table">
            <thead>
              <tr>
                <th>流线</th>
                <th>方式</th>
                <th>原因</th>
              </tr>
            </thead>
            <tbody>
              {payload.newlyUnreachableFlows.map((item) => (
                <tr key={item.flowId}>
                  <td>{item.displayName}</td>
                  <td>{modeLabel(item.transportMode)}</td>
                  <td>{item.detail || reasonLabel(item.reasonCode)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      {payload.reroutedFlows.length > 0 ? (
        <>
          <h3 style={{ marginTop: 12 }}>改道绕行流线</h3>
          <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>流线</th>
                <th>方式</th>
                <th className="r">封路前 m</th>
                <th className="r">封路后 m</th>
                <th className="r">增量 m</th>
              </tr>
            </thead>
            <tbody>
              {payload.reroutedFlows.map((item) => (
                <tr key={item.flowId}>
                  <td>{item.displayName}</td>
                  <td>{modeLabel(item.transportMode)}</td>
                  <td className="r num">{fmt(item.baselineDistanceM, 1)}</td>
                  <td className="r num">{fmt(item.closedDistanceM, 1)}</td>
                  <td className="r num">{`${item.deltaM >= 0 ? '+' : ''}${fmt(item.deltaM, 1)}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </>
      ) : null}

      {payload.warnings.length > 0 ? (
        <ul className="evidence-list">
          {payload.warnings.map((item, index) => (
            <li key={index}>{isEngineering ? item : businessWarningText(item, textCtx)}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function FleetReductionResult({
  payload,
  caseDetail,
  isEngineering,
  textCtx,
}: {
  payload: FleetReductionPayload;
  caseDetail: CaseDetail | null;
  isEngineering: boolean;
  textCtx: WarningTextContext;
}) {
  const over = payload.rows.filter((row) => row.grade === 'over').length;
  const approaching = payload.rows.filter((row) => row.grade === 'approaching').length;
  return (
    <div className="panel-card">
      <h3>设备减配结论</h3>
      <p className="result-lead">
        {`减配后共评估 ${payload.rows.length} 台设备：超限 ${over} 台、逼近上限 ${approaching} 台。`}
        {over > 0 ? '超限设备需补台或调整班次，否则搬运任务无法在周期内完成。' : '未出现超限设备。'}
      </p>
      <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th>设备</th>
            <th className="r">基线台数</th>
            <th className="r">调整后台数</th>
            <th className="r">需求台数</th>
            <th className="r">负荷率</th>
            <th className="r">缺口</th>
            <th>分级</th>
          </tr>
        </thead>
        <tbody>
          {payload.rows.map((row) => (
            <tr key={row.equipmentId}>
              <td>{row.displayName || equipmentName(caseDetail, row.equipmentId)}</td>
              <td className="r num">{row.baselineAvailableQty}</td>
              <td className="r num">{row.availableQty}</td>
              <td className="r num">{row.requiredFleet}</td>
              <td className="r num">
                {row.utilizationPct === null ? '—' : `${fmt(row.utilizationPct, 1)}%`}
              </td>
              <td className="r num">{row.shortfallQty > 0 ? row.shortfallQty : '—'}</td>
              <td>
                <span className={`mini-pill pill-${gradeTone(row.grade)}`}>{row.gradeLabel}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      {payload.warnings.length > 0 ? (
        <ul className="evidence-list">
          {payload.warnings.map((item, index) => (
            <li key={index}>{isEngineering ? item : businessWarningText(item, textCtx)}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 高峰拥堵与交叉冲突结果
// ---------------------------------------------------------------------------

function CongestionResult({
  payload,
  lead,
  isEngineering,
  layout,
  textCtx,
  onLocateEdge,
}: {
  payload: CongestionPayload;
  /** 参数触发区（由页面传入）：与「高峰假设与容量口径」卡片左右并排 */
  lead?: ReactNode;
  isEngineering: boolean;
  layout: Layout2D | null;
  textCtx: WarningTextContext;
  onLocateEdge: (edgeId: string) => void;
}) {
  const { assumptions, summary } = payload;
  /** 阶段 5A–6A 审计 P1-02：与页签顶部徽标同一套口径，仿真参数过期时不得显示为「仿真视图给定」 */
  const simioBadge = congestionSimioBadge({
    hasDesSim: payload.hasDesSim,
    isUnapprovedAssumption: assumptions.isUnapprovedAssumption,
    simioStale: payload.simioStale,
    simioCalibrationStatus: payload.simioCalibrationStatus,
  });
  return (
    <>
      <div className="panel-grid-2">
        {lead}
      <div className={`rule-card${simioBadge.tone === 'ok' ? ' ok' : ' warning'}`}>
        <div className="rule-card-head">
          <span>高峰假设与容量口径</span>
          <span className={`mini-pill pill-${simioBadge.tone}`}>{simioBadge.text}</span>
        </div>
        <div className="tri-part">
          <div className="k">尖峰系数</div>
          <div className="v">
            {`${fmt(assumptions.peakFactor, 2)}（来源：${peakFactorSourceLabel(assumptions.peakFactorSource)}）`}
          </div>
        </div>
        <div className="tri-part">
          <div className="k">容量口径</div>
          <div className="v">
            {capacitySourceLabel(assumptions.capacitySource)}
            {payload.hasDesSim ? '（已使用高峰仿真视图）' : '（当前情景没有高峰仿真视图，按净宽默认参考容量推演）'}
          </div>
        </div>
        <div className="tri-part">
          <div className="k">结论</div>
          <div className="v">
            {`最高高峰饱和度 ${fmt(summary.maxRhoPeak * 100, 1)}%；瓶颈 ${summary.redCount} 段、逼近上限 ${summary.amberCount} 段、余量充足 ${summary.greenCount} 段；混行/逆流冲突 ${payload.crossingSummary.totalConflicts} 处。`}
          </div>
        </div>
        {assumptions.unapprovedNote ? (
          <div className="tri-part">
            <div className="k">待确认</div>
            <div className="v">
              {isEngineering
                ? assumptions.unapprovedNote
                : businessWarningText(assumptions.unapprovedNote, textCtx)}
            </div>
          </div>
        ) : null}
      </div>
      </div>

      <div className="panel-card">
        <h3>各段通道高峰饱和度</h3>
        <p className="page-note">点击任意行跳回画布并高亮该通道段。</p>
        <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>通道段</th>
              <th className="r">净宽 m</th>
              <th className="r">高峰车次/h</th>
              <th className="r">容量/h</th>
              <th className="bar-cell">高峰饱和度</th>
              <th>分级</th>
              <th>冲突</th>
            </tr>
          </thead>
          <tbody>
            {payload.edgeCongestion.map((row) => (
              <tr
                key={row.edgeId}
                className="clickable-row"
                onClick={() => onLocateEdge(row.edgeId)}
                title="跳回画布定位该通道段"
              >
                <td>
                  {isEngineering ? (
                    <span className="mono">{row.edgeId}</span>
                  ) : (
                    edgeDisplayName(layout, row.edgeId)
                  )}
                </td>
                <td className="r num">{fmt(row.widthM, 2)}</td>
                <td className="r num">{fmt(row.peakTripsPerHr, 2)}</td>
                <td className="r num">{fmt(row.capacityTripsPerHr, 2)}</td>
                <td className="bar-cell">
                  <div className="bar-track">
                    <div
                      className={`bar-fill ${gradeTone(row.grade)}`}
                      style={{ width: `${barPercent(row.rhoPeak, 1)}%` }}
                    />
                  </div>
                  <span className="num page-note">{`${fmt(row.rhoPeak * 100, 1)}%`}</span>
                </td>
                <td>
                  <span className={`mini-pill pill-${gradeTone(row.grade)}`}>{row.gradeLabel}</span>
                </td>
                <td>
                  {row.conflictTypes.map(conflictTypeLabel).join('、') || '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>

      <div className="panel-card">
        <h3>混行交叉与逆流冲突</h3>
        {payload.crossingConflicts.length === 0 ? (
          <p className="panel-lead">当前情景没有混行或逆流冲突。</p>
        ) : (
          <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>通道段</th>
                <th>类型</th>
                <th>涉及方式</th>
                <th className="r">周期车次</th>
                <th className="r">冲突车次</th>
                <th>严重度</th>
              </tr>
            </thead>
            <tbody>
              {payload.crossingConflicts.map((item, index) => (
                <tr
                  key={`${item.edgeId}-${item.conflictType}-${index}`}
                  className="clickable-row"
                  onClick={() => onLocateEdge(item.edgeId)}
                >
                  <td>
                    {isEngineering ? (
                      <span className="mono">{item.edgeId}</span>
                    ) : (
                      edgeDisplayName(layout, item.edgeId)
                    )}
                  </td>
                  <td>{conflictTypeLabel(item.conflictType)}</td>
                  <td>{item.mixedModes.map(modeLabel).join('、')}</td>
                  <td className="r num">{fmt(item.totalTrips, 1)}</td>
                  <td className="r num">{fmt(item.conflictTrips, 1)}</td>
                  <td>
                    <span className={`mini-pill ${item.severity === 'high' ? 'pill-bad' : 'pill-warn'}`}>
                      {item.severity === 'high' ? '高' : '中'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>

      {payload.equipmentReliability.length > 0 ? (
        <div className="panel-card">
          <h3>设备可用度折算</h3>
          <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>设备</th>
                <th className="r">可用度</th>
                <th className="r">基线台数</th>
                <th className="r">折算台数</th>
                <th className="r">需求台数</th>
                <th className="r">折算负荷率</th>
                <th>分级</th>
              </tr>
            </thead>
            <tbody>
              {payload.equipmentReliability.map((row) => (
                <tr key={row.equipmentId}>
                  <td>{row.displayName}</td>
                  <td className="r num">{fmt(row.availability, 4)}</td>
                  <td className="r num">{row.baselineAvailableQty}</td>
                  <td className="r num">{fmt(row.effectiveAvailableQty, 2)}</td>
                  <td className="r num">{row.requiredFleet}</td>
                  <td className="r num">
                    {row.effectiveUtilizationPct === null ? '—' : `${fmt(row.effectiveUtilizationPct, 1)}%`}
                  </td>
                  <td>
                    <span className={`mini-pill pill-${gradeTone(row.grade)}`}>{row.gradeLabel}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      ) : null}

      {payload.warnings.length > 0 ? (
        <div className="panel-card">
          <h3>推演提示</h3>
          <ul className="evidence-list">
            {payload.warnings.map((item, index) => (
              <li key={index}>{isEngineering ? item : businessWarningText(item, textCtx)}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </>
  );
}
