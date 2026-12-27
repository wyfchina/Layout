/**
 * 后端契约类型：字段名与 web/api 返回体、阶段 1 engine 输出保持一致，
 * 前端不做任何业务指标二次计算，只做展示与坐标换算。
 */

export interface IdentityRef {
  kind: string;
  id: string;
  revision: string;
}

export interface Point {
  x: number;
  y: number;
}

export interface IoPort {
  portId: string;
  portType: string;
  localX: number;
  localY: number;
  normalAngleDeg: number;
}

export interface Placement {
  targetRef: IdentityRef;
  posX: number;
  posY: number;
  rotationDeg: number;
  footprintPolygon: Point[];
  ioPorts: IoPort[];
  isLocked: boolean;
}

export interface Obstacle {
  obstacleId: string;
  displayName: string;
  obstacleType: string;
  polygon: Point[];
  heightM?: number;
  blocksRouting: boolean;
}

export interface AisleNode {
  nodeId: string;
  label?: string;
  x: number;
  y: number;
  floorIndex?: number;
  nodeType?: string;
}

export interface AisleEdge {
  edgeId: string;
  label?: string;
  fromNodeId: string;
  toNodeId: string;
  lengthM: number;
  widthM: number;
  heightLimitM?: number;
  allowedModes: string[];
  oneWay: boolean;
  costMultiplier: number;
}

export interface CoordinateSystem {
  unit: string;
  handedness: string;
  rotationPositive: string;
  originLabel: string;
}

/** 底图标定点：图像像素坐标 ↔ 世界米制坐标（严格对齐冻结 layout_2d.schema.json） */
export interface CalibrationPoint {
  pixelX: number;
  pixelY: number;
  worldX: number;
  worldY: number;
}

/** 底图垫图层：仅用于视觉描图，不参与几何碰撞与寻路计算 */
export interface BackgroundLayer {
  sourceUri: string;
  calibrationPoints: [CalibrationPoint, CalibrationPoint];
  opacity?: number;
}

export interface Layout2D {
  viewDomain: string;
  schemaVersion: string;
  coordinateSystem: CoordinateSystem;
  floorBoundary: Point[];
  backgroundLayer?: BackgroundLayer;
  obstacles: Obstacle[];
  placements: Placement[];
  aisleGraph: {
    nodes: AisleNode[];
    edges: AisleEdge[];
  };
  flowOverrides?: unknown;
}

export interface BusinessExplanation {
  trigger: string;
  systemAction: string;
  shopfloorHandling: string;
}

export interface Violation {
  violationType: string;
  affectedRoles: IdentityRef[];
  severity: string;
  measuredValueM: number | null;
  requiredValueM: number | null;
  ruleRef?: IdentityRef;
  businessExplanation: BusinessExplanation;
}

export interface UnreachableFlow {
  flowRef: IdentityRef;
  reasonCode: string;
  businessExplanation: BusinessExplanation;
}

export interface InputHashes {
  anchorSha256: string;
  assumptionsSha256: string;
  layout2dViewSha256: string;
  heatmapViewSha256: string | null;
  solverViewSha256: string | null;
  desViewSha256: string | null;
  blender3dViewSha256: string | null;
}

export interface Metrics {
  tvdEuclidPr: number;
  tvdActualPr: number;
  tvdEuclidFt: number;
  tvdActualFt: number;
  tvdEuclidSu: number;
  tvdActualSu: number;
  aisleEffectivenessPrPct: number;
  aisleEffectivenessFtPct: number;
  aisleEffectivenessSuPct: number;
  handlingHoursByEquipment: Record<string, number>;
  requiredFleetByEquipment: Record<string, number>;
  annualOpex: number;
}

export interface Receipt {
  receiptId: string;
  caseId: string;
  scenarioId: string;
  engineVersion: string;
  computedAt: string;
  inputHashes: InputHashes;
  metrics: Metrics;
  unreachableFlows: UnreachableFlow[];
  violations: Violation[];
}

export interface FlowEvaluation {
  flowId: string;
  flowCode: string;
  displayName: string;
  flowType: string;
  category: string;
  intensity: number;
  fromRoleId: string;
  toRoleId: string;
  fromRoleName: string;
  toRoleName: string;
  equipmentId: string | null;
  equipmentName: string | null;
  transportMode: string | null;
  euclidDistanceM: number;
  actualDistanceM: number;
  tripTimeSec: number;
  reachable: boolean;
  reasonCode: string | null;
  detail: string;
  nodePath: string[];
  edgePath: string[];
  accessStartM: number;
  accessEndM: number;
  sourceRefs: IdentityRef[];
}

export interface EdgeLoad {
  edgeId: string;
  widthM: number;
  totalTrips: number;
  tripsByTransportMode: Record<string, number>;
  flowIds: string[];
}

export interface HeatmapEntry {
  roleId: string;
  roleName: string;
  outboundIntensity: number;
  inboundIntensity: number;
  totalIntensity: number;
  byCategory: Record<string, number>;
  deltaTotalIntensity?: number;
}

export interface EvaluationPayload {
  receipt: Receipt;
  flows: FlowEvaluation[];
  edgeLoads: EdgeLoad[];
  heatmapSummary: HeatmapEntry[];
  warnings: string[];
}

export interface DraftPreviewPayload extends EvaluationPayload {
  isDraftPreview: boolean;
  changedRoleIds: string[];
}

export interface ScenarioMeta {
  scenarioId: string;
  scenarioName: string;
  scenarioType?: string | null;
  authorityStatus?: string | null;
  temporalGroup?: string | null;
  dataOrigin?: string | null;
  parentScenarioId?: string | null;
  description?: string | null;
}

export interface ScenarioPayload {
  caseId: string;
  scenarioId: string;
  scenarioMeta: ScenarioMeta;
  isReadOnly: boolean;
  source: string;
  views: Record<string, unknown>;
  evaluation: EvaluationPayload;
}

export interface CaseSummary {
  caseId: string;
  caseName: string;
  source: 'benchmark' | 'example' | 'workspace';
  scenarioCount: number;
  isReadOnly: boolean;
  hasWorkspace: boolean;
}

export interface ScenarioSummary {
  scenarioId: string;
  scenarioName: string;
  scenarioType?: string | null;
  authorityStatus?: string | null;
  temporalGroup?: string | null;
  parentScenarioId?: string | null;
  description?: string | null;
  isReadOnly: boolean;
  source: string;
}

export interface AnchorRole {
  id: string;
  displayName: string;
  /** 主锚点标识引用（anchors.json 原样返回；阶段 5B-2 装配 solver_opt.targetRef 时使用） */
  kind?: string;
  revision?: string;
  spaceClass?: string;
  capabilityTags?: string[];
  authorityStatus?: string;
  temporalGroup?: string;
  roleCode?: string;
}

export interface AnchorFlowSpec {
  id: string;
  displayName: string;
  flowType: string;
  fromRoleRef: IdentityRef;
  toRoleRef: IdentityRef;
  fromPortId?: string;
  toPortId?: string;
  equipmentProfileRef?: IdentityRef;
  materialRef?: IdentityRef;
  flowFactor?: number;
  unitLoad?: number;
  tripCountPerPeriod?: number;
  closenessGrade?: string;
  authorityStatus?: string;
  temporalGroup?: string;
}

export interface AnchorEquipment {
  id: string;
  displayName: string;
  transportMode: string;
  profileCode?: string;
  ratedSpeedMps?: number;
  pickUpDropOffTimeSec?: number;
  defaultUnitLoad?: number;
  effectivenessFactor?: number;
  clearanceWidthM?: number;
  clearanceHeightM?: number;
  turningRadiusM?: number;
  fleetAvailableQty?: number;
  costModel?: { capitalCost?: number; energyCostPerHr?: number; laborCostPerHr?: number };
  authorityStatus?: string;
  temporalGroup?: string;
}

export interface AnchorMaterial {
  id: string;
  displayName: string;
  materialCode?: string;
  materialClass?: string;
  plannedVolumePerPeriod?: number;
  periodUnit?: string;
  unitWeightKg?: number;
  subjectiveWeight?: number;
  authorityStatus?: string;
  temporalGroup?: string;
}

export interface AnchorSpatialRule {
  id: string;
  displayName: string;
  ruleCode?: string;
  ruleCategory?: string;
  roleARef?: IdentityRef;
  roleBRef?: IdentityRef;
  distanceBasis?: string;
  minDistanceM?: number;
  severity?: string;
  authorityStatus?: string;
  businessExplanation?: BusinessExplanation;
}

export interface AnchorNamed {
  id: string;
  displayName: string;
}

export interface AssumptionItem {
  assumptionId?: string;
  assumptionKey: string;
  category?: string;
  value: number | string | null;
  unit?: string;
  authorityStatus?: string;
  temporalGroup?: string;
  dataOrigin?: string;
  rationale?: string;
  [key: string]: unknown;
}

export interface AssumptionsPayload {
  schemaVersion?: string;
  assumptions: AssumptionItem[];
  [key: string]: unknown;
}

export interface Anchors {
  manufacturingRoles: AnchorRole[];
  materialFlowSpecs: AnchorFlowSpec[];
  handlingEquipmentProfiles: AnchorEquipment[];
  materialDefinitions?: AnchorMaterial[];
  evaluatorProfiles?: AnchorNamed[];
  spatialConstraintRules?: AnchorSpatialRule[];
  [key: string]: unknown;
}

export interface CaseDetail {
  caseMeta: Record<string, unknown> & { caseId?: string; caseName?: string };
  anchors: Anchors;
  assumptions: AssumptionsPayload;
  scenarios: ScenarioSummary[];
}

export interface ContractIssue {
  code: string;
  path: string;
  message: string;
}

export interface ErrorEnvelope {
  errorCode: string;
  message: string;
  issues: ContractIssue[];
}

export interface ValidateResponse {
  valid: boolean;
  issueCount: number;
  issues: ContractIssue[];
}

export interface ReceiptRow {
  receipt_id: string;
  scenario_id: string;
  case_id?: string;
  engine_version?: string;
  computed_at?: string;
  anchor_sha256?: string;
  layout_sha256?: string;
  stored_at?: string;
  [key: string]: unknown;
}

export interface KpiCounts {
  hardGateViolations: number;
  warningViolations: number;
  unreachableFlows: number;
}

export interface DeltaVsBaseline {
  tvdActualPrPct: number | null;
  tvdEuclidPrPct: number | null;
  tvdActualFtPct: number | null;
  annualOpexSaving: number | null;
  annualOpexDeltaPct: number | null;
  aisleEffectivenessPrDeltaPct: number | null;
}

export interface ComparisonRow {
  scenarioId: string;
  scenarioName: string;
  scenarioType: string | null;
  authorityStatus: string | null;
  temporalGroup: string | null;
  metrics: Metrics;
  isEligibleForRanking: boolean;
  compareRankPrPct: number | null;
  paybackYears: number | null;
  kpiCounts: KpiCounts;
  edgeLoads: EdgeLoad[];
  heatmapSummary: HeatmapEntry[];
  deltaVsBaseline: DeltaVsBaseline | null;
}

export interface ComparisonPayload {
  caseId: string;
  caseName: string;
  evaluationPeriod: string;
  periodWorkHours: number;
  periodsPerYear: number;
  baselineScenarioId: string;
  capexAssumption: { key: string; value: number; authorityStatus: string } | null;
  rankingRule: string;
  scenarios: ComparisonRow[];
  /** 阶段 6A-1 扩展：各情景最近一次 Simio 仿真台账快照；无记录时后端返回 {} */
  simioByScenario?: Record<string, SimioScenarioSummary>;
}

export interface SaveLayoutResponse {
  scenarioId: string;
  isReadOnly: boolean;
  inputHashes: InputHashes;
  evaluation: EvaluationPayload;
}

export interface StationElementResponse {
  roleId: string;
  anchors: Anchors;
  layout_2d: Layout2D;
  evaluation: EvaluationPayload;
}

export interface FlowElementResponse {
  flowId: string;
  anchors: Anchors;
  evaluation: EvaluationPayload;
}

export interface CloneResponse {
  caseId: string;
  scenarioId: string;
  parentScenarioId: string;
  authorityStatus: string;
  temporalGroup: string;
  isReadOnly: boolean;
}

export interface StationDeleteResponse {
  caseId: string;
  scenarioId: string;
  isReadOnly: boolean;
  roleId: string;
  removedAnchor: boolean;
  anchors: Anchors;
  layout_2d: Layout2D;
  inputHashes: InputHashes;
  evaluation: EvaluationPayload;
}

export interface FlowDeleteResponse {
  caseId: string;
  scenarioId: string;
  isReadOnly: boolean;
  flowId: string;
  removedRelationIds: string[];
  anchors: Anchors;
  inputHashes: InputHashes;
  evaluation: EvaluationPayload;
}

export interface SolverOptView {
  viewDomain: string;
  schemaVersion: string;
  solverMethod: string;
  timeLimitSec: number;
  topN: number;
  movableRoles: Array<{ targetRef: IdentityRef; relocationPenalty: number }>;
  candidateSlots: Array<{
    slotId: string;
    x: number;
    y: number;
    maxWidthM: number;
    maxLengthM: number;
    allowedCapabilities: string[];
  }>;
  allowedRotationsDeg: number[];
  objectiveWeights: Record<string, number>;
}

export interface StationElementRequest {
  roleId?: string;
  displayName?: string;
  spaceClass?: 'workstation' | 'storage' | 'dock' | 'buffer' | 'inspection' | 'utility';
  posX: number;
  posY: number;
  rotationDeg?: number;
  isLocked?: boolean;
}

export interface FlowElementRequest {
  displayName: string;
  flowType: 'process_routing' | 'from_to_trip' | 'subjective_opinion';
  fromRoleId: string;
  toRoleId: string;
  fromPortId?: string;
  toPortId?: string;
  equipmentProfileId?: string;
  materialId?: string;
  evaluatorId?: string;
  flowFactor?: number;
  unitLoad?: number;
  tripCountPerPeriod?: number;
  closenessGrade?: 'A' | 'E' | 'I' | 'O' | 'U' | 'X';
  partName?: string;
}

// ---------------------------------------------------------------------------
// 阶段 3A / 3B：显式寻优、敏感性压测、高峰拥堵与分权治理（接口 #17–#27）
// 字段名与 web/api 返回体、engine 输出保持一致，前端只做展示与格式化。
// ---------------------------------------------------------------------------

export interface CrossingConflict {
  edgeId: string;
  conflictType: string;
  severity: string;
  mixedModes: string[];
  totalTrips: number;
  flowIds: string[];
  widthM: number;
  conflictTrips: number;
  heavyTrips?: number;
  lightTrips?: number;
  forwardTrips?: number;
  reverseTrips?: number;
}

export interface CrossingSummary {
  totalConflicts: number;
  mixedTrafficEdgeCount: number;
  counterFlowEdgeCount: number;
  highSeverityCount: number;
  mixedTrafficTrips: number;
  counterFlowTrips: number;
}

export interface SolverOptSaveResponse {
  caseId: string;
  scenarioId: string;
  isReadOnly: boolean;
  viewDomain: string;
  inputHashes: InputHashes;
}

export interface PlacementAssignment {
  roleId: string;
  slotId: string;
  rotationDeg: number;
  posX: number;
  posY: number;
  isRelocated: boolean;
}

export interface OptimizationObjective {
  score: number;
  terms: {
    tvdActual: number;
    handlingHours: number;
    crossings: number;
    relocationPenalty: number;
  };
  weights: Record<string, number>;
}

export interface CandidateDelta {
  tvdActualPrPct: number | null;
  tvdEuclidPrPct: number | null;
  tvdActualFtPct: number | null;
  aisleEffectivenessPrDeltaPct: number | null;
  annualOpexSaving: number | null;
  annualOpexDeltaPct: number | null;
  crossingConflictsDelta: number;
  hardGateViolationsDelta: number;
  unreachableFlowsDelta: number;
}

export interface OptimizationCandidate {
  rank: number;
  assignment: PlacementAssignment[];
  layout: Layout2D;
  metrics: Metrics;
  kpiCounts: KpiCounts;
  crossingConflicts: CrossingConflict[];
  crossingSummary: CrossingSummary;
  objective: OptimizationObjective;
  deltaVsBaseline: CandidateDelta;
  warnings: string[];
  /* ---- 阶段 5B-2：#46 预算 Pareto 前沿点追加字段（单次寻优 #18 候选不含这些键） ---- */
  /** 前沿排名（仅 paretoFrontier / candidates 元素存在；allBudgetPoints 中为 null） */
  frontierRank?: number | null;
  /** 中文角色标签：现状零投入 / 低投入快回本 / 综合平衡 / 极低搬运距离 */
  roleLabel?: string | null;
  roleLabelSecondary?: string | null;
  budgetLevel?: number;
  relocationInvestment?: number;
  corridorInvestment?: number;
  totalInvestment?: number;
  metricName?: string;
  metricValue?: number;
  relocatedRoleIds?: string[];
  openedCorridors?: OpenedCorridor[];
  /** 年化运营成本节约（元/年）；成本口径不完整时为 null */
  annualOpexSaving?: number | null;
  /** 静态回收期（年）；不构成回本结论时为 null */
  paybackYears?: number | null;
  investmentIsUnapproved?: boolean;
}

export interface OptimizationBaseline {
  receiptId: string;
  metrics: Metrics;
  kpiCounts: KpiCounts;
  crossingSummary: CrossingSummary;
}

export interface SolverStatsRound {
  round?: number;
  status?: string;
  objective?: number | null;
  /** 理论下界（仅 Gurobi 等精确后端返回） */
  bestBound?: number | null;
  /** 最优性间隙（0–1 的比例值，仅精确后端返回） */
  mipGap?: number | null;
  nodeCount?: number | null;
  wallTimeSec?: number | null;
  [key: string]: unknown;
}

/** 寻优任务诊断信息：后端标识、回退原因与逐轮质量证明 */
export interface SolverStats {
  backend?: string;
  branch?: string;
  version?: string;
  threads?: number;
  seed?: number;
  fallbackReason?: string | null;
  rounds?: SolverStatsRound[];
  [key: string]: unknown;
}

export interface JobView {
  jobId: string;
  caseId: string;
  scenarioId: string;
  solverMethod: string;
  status: string;
  progress: number;
  elapsedSec: number;
  candidates: OptimizationCandidate[];
  baseline: OptimizationBaseline | null;
  warnings: string[];
  solverStats: SolverStats;
  error: string | null;
  createdAt: string;
  updatedAt: string;
  /* ---- 阶段 5B-2：#46 Pareto 任务扩展字段（#18 单次寻优任务不含这些键） ---- */
  /** "single"（#18）/ "pareto"（#46） */
  jobKind?: 'single' | 'pareto' | string;
  /** Pareto 前沿（按前沿排名升序；仅 jobKind === "pareto" 且完成时非空） */
  paretoFrontier?: OptimizationCandidate[];
  /** 全部预算档位点（含被前沿支配的点；工程视角展开用） */
  allBudgetPoints?: OptimizationCandidate[];
  /** 备选走廊收益汇总 */
  corridorSummaries?: CorridorSummary[];
  /** 投入为未批准估算口径（展示时必须带「基于未批准估算」徽标） */
  investmentIsUnapproved?: boolean;
  paretoMetric?: ParetoMetric | string;
  maxOpenCorridors?: number;
  maxInvestment?: number;
  budgetLevels?: number[];
}

export interface OptimizeSubmitResponse {
  jobId: string;
  status: string;
  caseId: string;
  scenarioId: string;
  solverMethod: string;
}

export interface AdoptCandidateResponse {
  caseId: string;
  scenarioId: string;
  scenarioName: string;
  scenarioType: string;
  authorityStatus: string;
  temporalGroup: string;
  dataOrigin: string;
  parentScenarioId: string;
  jobId: string;
  rank: number;
  isReadOnly: boolean;
  source: string;
  workspacePath: string;
  inputHashes: InputHashes;
  evaluation: EvaluationPayload;
  /** 阶段 5B-2：采纳 Pareto 前沿点时已合并写入草稿的备选走廊（单次寻优采纳为空 / 缺省） */
  openedCorridors?: OpenedCorridor[];
}

export interface LoadRatioRow {
  equipmentId: string;
  displayName: string;
  transportMode: string;
  baselineAvailableQty: number;
  availableQty: number;
  requiredFleet: number;
  handlingHours: number;
  periodWorkHours: number;
  utilizationPct: number | null;
  grade: string;
  gradeLabel: string;
  shortfallQty: number;
}

export interface SensitivityTvdBlock {
  PR: number;
  FT: number;
  SU: number;
  total: number;
}

export interface VolumeSweepRow {
  multiplier: number;
  tvdActual: SensitivityTvdBlock;
  handlingHoursByEquipment: Record<string, number>;
  requiredFleetByEquipment: Record<string, number>;
  loadRatioByEquipment: LoadRatioRow[];
  annualOpex: number;
  unreachableFlowCount: number;
  warnings: string[];
}

export interface FleetStepChange {
  multiplier: number;
  previousMultiplier: number;
  equipmentId: string;
  fromQty: number;
  toQty: number;
}

export interface VolumeSweepPayload {
  mode: 'volume_sweep';
  caseId: string;
  scenarioId: string;
  isHypothetical: boolean;
  materialIds: string[] | null;
  multipliers: number[];
  rows: VolumeSweepRow[];
  fleetStepChanges: FleetStepChange[];
  warnings: string[];
}

export interface SensitivitySide {
  tvdActual: SensitivityTvdBlock;
  handlingHoursByEquipment: Record<string, number>;
  annualOpex: number;
  unreachableFlowCount: number;
}

export interface NewlyUnreachableFlow {
  flowId: string;
  flowCode: string;
  displayName: string;
  fromRoleId: string;
  toRoleId: string;
  transportMode: string;
  intensity: number;
  reasonCode: string | null;
  detail: string;
}

export interface ReroutedFlow {
  flowId: string;
  flowCode: string;
  displayName: string;
  transportMode: string;
  baselineDistanceM: number;
  closedDistanceM: number;
  deltaM: number;
}

export interface EdgeClosurePayload {
  mode: 'edge_closure';
  caseId: string;
  scenarioId: string;
  isHypothetical: boolean;
  closedEdgeIds: string[];
  missingEdgeIds: string[];
  baseline: SensitivitySide;
  closed: SensitivitySide;
  tvdActualDelta: SensitivityTvdBlock;
  tvdActualIncreasePct: number | null;
  newlyUnreachableFlows: NewlyUnreachableFlow[];
  reroutedFlows: ReroutedFlow[];
  handlingHoursDeltaByEquipment: Record<string, number>;
  warnings: string[];
}

export interface FleetReductionPayload {
  mode: 'fleet_reduction';
  caseId: string;
  scenarioId: string;
  isHypothetical: boolean;
  fleetDelta: Array<{
    equipmentId: string;
    deltaQty: number;
    baselineQty: number;
    adjustedQty: number;
  }>;
  rows: LoadRatioRow[];
  warnings: string[];
}

export type SensitivityPayload = VolumeSweepPayload | EdgeClosurePayload | FleetReductionPayload;

export interface EdgeCongestionRow {
  edgeId: string;
  widthM: number;
  periodTrips: number;
  peakTripsPerHr: number;
  capacityTripsPerHr: number;
  capacitySource: string;
  rhoPeak: number;
  grade: string;
  gradeLabel: string;
  conflictTypes: string[];
}

export interface CongestionAssumptions {
  periodWorkHours: number;
  peakFactor: number;
  peakFactorSource: string;
  isUnapprovedAssumption: boolean;
  unapprovedNote: string | null;
  capacitySource: string;
  shiftCalendar: Record<string, unknown> | null;
}

export interface EquipmentReliabilityRow {
  equipmentId: string;
  displayName: string;
  mtbfSec: number;
  mttrSec: number;
  availability: number;
  baselineAvailableQty: number;
  effectiveAvailableQty: number;
  requiredFleet: number;
  handlingHours: number;
  effectiveUtilizationPct: number | null;
  grade: string;
  gradeLabel: string;
}

export interface CongestionPayload {
  caseId: string;
  scenarioId: string;
  isHypothetical: boolean;
  hasDesSim: boolean;
  assumptions: CongestionAssumptions;
  edgeCongestion: EdgeCongestionRow[];
  summary: {
    maxRhoPeak: number;
    redCount: number;
    amberCount: number;
    greenCount: number;
    bottleneckEdgeIds: string[];
    approachingEdgeIds: string[];
  };
  crossingConflicts: CrossingConflict[];
  crossingSummary: CrossingSummary;
  equipmentReliability: EquipmentReliabilityRow[];
  warnings: string[];
  /**
   * 阶段 5A–6A 审计 P1-02：与对比页 #10 完全同源的仿真校准状态。
   * 存在 simio_runs 且绑定指纹与当前情景不符时为 true（绝不洗白）。
   */
  simioStale: boolean;
  /** calibrated = 已由当前布局的仿真参数校准；stale = 仿真参数基于旧版布局；none = 无仿真记录 */
  simioCalibrationStatus: 'calibrated' | 'stale' | 'none';
}

export interface GovernanceEvidenceItem {
  label: string;
  value: number | string;
  unit: string;
}

export interface GovernanceAcknowledgment {
  findingId: string;
  action: string;
  actionLabel: string;
  rationale: string;
  signerName: string;
  acknowledgedAt: string;
}

export interface GovernanceFinding {
  findingId: string;
  module: string;
  isMandatory: boolean;
  ruleCode?: string | null;
  severity?: string;
  category?: string;
  cardId?: string;
  reference?: string;
  applicability?: string;
  title: string;
  businessExplanation: BusinessExplanation;
  evidence: GovernanceEvidenceItem[];
  acknowledgment: GovernanceAcknowledgment | null;
}

export interface GovernanceModuleResult {
  module: string;
  isMandatory: boolean;
  findings: GovernanceFinding[];
  llmSupplement?: string;
}

export interface GovernanceBoundHashes {
  anchorSha256: string | null;
  assumptionsSha256: string | null;
  layout2dViewSha256: string | null;
}

export interface GovernanceReview {
  reviewId: string;
  caseId: string;
  scenarioId: string;
  scenarioName: string;
  receiptId: string;
  createdAt: string;
  updatedAt: string;
  reviewMode: string;
  gateStatus: string;
  isStale: boolean;
  boundHashes: GovernanceBoundHashes;
  modules: Record<string, GovernanceModuleResult>;
  mandatoryFindingIds: string[];
  acknowledgments: Record<string, GovernanceAcknowledgment>;
  llm: {
    mode: string;
    used: boolean;
    fallbackReason: string | null;
    modules?: Record<string, { used: boolean; fallbackReason: string | null }>;
  };
  summary: {
    tvdActualPr: number;
    annualOpex: number;
    hardGateViolations: number;
    warningViolations: number;
    unreachableFlows: number;
    crossingConflicts: number;
  };
}

export interface GovernanceReviewSummary {
  reviewId: string;
  caseId: string;
  scenarioId: string;
  receiptId: string;
  createdAt: string;
  updatedAt: string;
  reviewMode: string;
  gateStatus: string;
  isStale: boolean;
  boundHashes: GovernanceBoundHashes;
  mandatoryCount: number;
  acknowledgedCount: number;
  pendingFindingIds: string[];
  moduleFindingCounts: Record<string, number>;
  llm: { mode: string; used: boolean; fallbackReason: string | null };
}

export interface GovernanceReviewList {
  caseId: string;
  scenarioId: string;
  currentHashes: GovernanceBoundHashes;
  reviews: GovernanceReviewSummary[];
}

/* ---------------------------------------------------------------------------
   阶段 4A-1 新增接口（#28–#34）契约类型
   --------------------------------------------------------------------------- */

export type EvaluationPeriod = 'per_shift' | 'per_day' | 'per_week' | 'per_month' | 'per_year';
export type DataOrigin = 'production' | 'synthetic_demo' | 'simulation';
export type ImportMode = 'create_case' | 'update_anchors';
export type AuthorityStatusDefault = 'candidate_not_approved' | 'field_verified';

/** #28 POST /api/cases 请求体（后端 extra="forbid"，不得多传字段） */
export interface CreateCaseRequest {
  caseId: string;
  caseName: string;
  floorWidthM: number;
  floorLengthM: number;
  evaluationPeriod?: EvaluationPeriod;
  periodWorkHours?: number;
  periodsPerYear?: number;
  targetUtilization?: number;
  dataOrigin?: DataOrigin;
  description?: string;
  includeDefaultEquipment?: boolean;
  includePerimeterAisle?: boolean;
  includeDefaultPeakAssumption?: boolean;
}

export interface CreateCaseResponse {
  caseId: string;
  caseName: string;
  source: string;
  isReadOnly: boolean;
  hasWorkspace: boolean;
  scenarioCount: number;
  scenarioIds: string[];
  floorWidthM: number | null;
  floorLengthM: number | null;
  evaluationPeriod: string | null;
  dataOrigin: string | null;
}

/** Excel 两阶段导入的逐行中文问题（sheet / row / column / severity / message） */
export interface ImportIssue {
  sheet: string;
  row: number;
  column: string;
  severity: string;
  message: string;
}

/** CDM_UNS 快照导入的结构化问题（集合 / 上游 ID / 字段 / 级别 / 中文原因） */
export interface CdmUnsIssue {
  collection: string;
  upstreamId: string;
  field: string;
  severity: string;
  message: string;
}

export interface SkippedCollection {
  collection: string;
  itemCount: number;
  reason: string;
}

export interface SkippedItem {
  collection: string;
  upstreamId: string;
  reason: string;
}

/** CDM_UNS 映射覆盖率报告：映射条数、默认值补齐、跳过集合与忽略字段 */
export interface CoverageReport {
  sourceStandard: string;
  mappedCounts: Record<string, number>;
  defaultedFields: string[];
  skippedCollections: SkippedCollection[];
  skippedItems: SkippedItem[];
  ignoredFields: string[];
  stagedRoleIds: string[];
}

export interface ImportSummary {
  caseId?: string | null;
  caseName?: string | null;
  floorWidthM?: number | null;
  floorLengthM?: number | null;
  dataOrigin?: string | null;
  sourceStandard?: string | null;
  authorityStatusDefault?: string | null;
  roleCount?: number;
  materialCount?: number;
  equipmentCount?: number;
  flowCount?: number;
  ruleCount?: number;
  evaluatorCount?: number;
  stagedRoleIds?: string[];
  stagedRoleCount?: number;
  errorCount?: number;
  warningCount?: number;
  warnings?: string[];
  staleHint?: string;
  evaluationWarnings?: string[];
  addedRoleIds?: string[];
  removedRoleIds?: string[];
  keptPlacementCount?: number;
  scenarioIds?: string[];
  note?: string;
}

export interface PreviewPlacement {
  roleId: string;
  displayName: string;
  posX: number;
  posY: number;
  staged: boolean;
}

export interface ImportPreview {
  caseId: string | null;
  caseName: string | null;
  floorWidthM: number | null;
  floorLengthM: number | null;
  anchorCounts: Record<string, number>;
  stagedRoleIds: string[];
  placements?: PreviewPlacement[];
  aisle?: { nodeCount: number; edgeCount: number };
}

/** #30 / #31 两阶段导入统一返回体（预检 dryRun=true 零落盘） */
export interface ImportResult {
  valid: boolean;
  dryRun: boolean;
  mode: ImportMode | string;
  caseId: string | null;
  summary: ImportSummary;
  issues: Array<ImportIssue | CdmUnsIssue>;
  preview?: ImportPreview;
  receiptSummary?: unknown;
  coverageReport?: CoverageReport;
  skippedCollections?: SkippedCollection[];
  ignoredFields?: string[];
}

/** #32 底图上传返回体（落盘文件名固定为 floorplan_<sha256 前 8 位>.<ext>） */
export interface FloorplanUploadResponse {
  filename: string;
  url: string;
  widthPx: number;
  heightPx: number;
  sizeBytes: number;
}

/** #34 删除工作区自建案例返回体 */
export interface DeleteCaseResponse {
  caseId: string;
  deleted: boolean;
}

/** #41 删除工作区草稿情景返回体（removedRecords 为各 SQLite 表的删除行数） */
export interface ScenarioDeleteResponse {
  caseId: string;
  scenarioId: string;
  deleted: boolean;
  removedRecords: Record<string, number>;
  remainingScenarioIds: string[];
  /** 工作区案例目录下已无任何情景时连同空壳目录一并清理，案例回退为只读包 */
  workspaceCaseRemoved: boolean;
}

/* ---------------------------------------------------------------------------
   阶段 4B 新增接口（#35–#37）与 #18 扩展字段契约类型
   字段名与 web/api 返回体、engine 输出保持一致，前端只做展示与格式化。
   --------------------------------------------------------------------------- */

/** 精确整数规划后端选择（仅 solverMethod == "qap_mip" 时生效） */
export type MipBackend = 'auto' | 'gurobi' | 'ortools';

/** #18 POST .../optimize 请求体（后端 extra="forbid"，不得多传字段） */
export interface OptimizeRequest {
  solverOptOverride?: SolverOptView;
  subjectiveMode?: string;
  mipBackend?: MipBackend;
  /** Gurobi 线程数：1 = 单线程可复现，0 = 允许全核并行 */
  gurobiThreads?: number;
  /* ---- 阶段 5B-2：#18 可选搬迁预算约束（留空不传，语义同 #46） ---- */
  /** 搬迁预算上限（元，≥ 0）；省略表示不限 */
  maxRelocationBudget?: number | null;
  /** 最多搬迁工位数（≥ 0）；省略表示不限 */
  maxRelocatedCount?: number | null;
  /** 按工位 id 的单次搬迁成本（元）；省略时按后端口径取值 */
  relocationCostByRole?: Record<string, number> | null;
}

/** 单个求解后端的可用性（gurobi 为实时探测结果，缺包 / 无授权如实标注） */
export interface SolverCapability {
  available: boolean;
  version?: string | null;
  reason?: string | null;
}

/** #35 GET /api/solvers/capabilities */
export interface SolverCapabilities {
  cpSat: SolverCapability;
  gurobi: SolverCapability;
  localSearch: SolverCapability;
  hexalyExcelExport: SolverCapability;
  /** 阶段 4C-1 扩展：DXF 矢量直读引擎（ezdxf）可用性；缺包时 available=false 并给出中文安装指引 */
  dxfImport?: { available: boolean; version: string | null; reason: string | null };
  /** 阶段 5A-1 扩展：分层 DXF 工程导出引擎（ezdxf）可用性；缺包时 #42 返回 503 并给出中文安装指引 */
  dxfExport?: { available: boolean; version: string | null; reason: string | null };
}

// ---------------------------------------------------------------------------
// 阶段 5A-2：#42 分层 DXF 工程导出 与 #43 From-To 矩阵两阶段更新
// ---------------------------------------------------------------------------

/** #42 导出图种：当前平面定位图 / 物流路径与强度分析图 / 设备搬迁对比图 */
export type DxfExportPreset = 'layout' | 'flow' | 'relocation';

/** #42 导出单位：毫米（$INSUNITS=4）/ 米（$INSUNITS=6） */
export type DxfExportUnit = 'mm' | 'm';

/** #42 POST .../export/dxf 请求体（后端 extra="forbid"） */
export interface DxfExportRequest {
  preset: DxfExportPreset;
  exportUnit: DxfExportUnit;
  /** 仅 preset="relocation" 使用；为空时后端自动取案例内首个基线情景 */
  baselineScenarioId?: string | null;
  /** 可选图层白名单（须为 10 个标准图层之一）；缺省导出该图种全部默认图层 */
  includeLayers?: string[] | null;
  subjectiveMode?: 'normalized' | 'legacy_unnormalized' | null;
}

/** #43 零值策略：置为 0 / 删除草稿记录（已批准或仍被引用时后端安全降级为置零） */
export type FromToZeroPolicy = 'set_zero' | 'delete_draft';

/** #43 单个 From-To 单元格 */
export interface FromToMatrixCell {
  fromRoleId: string;
  toRoleId: string;
  tripCountPerPeriod: number;
  /** 省略时取 defaultEquipmentId；存在多设备歧义时必须显式指定 */
  equipmentProfileId?: string | null;
}

/** #43 PUT .../elements/from-to-matrix 请求体（后端 extra="forbid"） */
export interface FromToMatrixRequest {
  /** true = 零写盘预检；false = 过契约校验后原子写盘 + 重算权威评估 */
  dryRun: boolean;
  defaultEquipmentId: string;
  zeroPolicy: FromToZeroPolicy;
  cells: FromToMatrixCell[];
}

/** #43 变更统计（非法请求时后端可能返回空对象，故字段全部可选） */
export interface FromToMatrixSummary {
  created?: number;
  updated?: number;
  zeroed?: number;
  deleted?: number;
  unchanged?: number;
}

/** #43 问题项（severity: error 阻断 / warning 告警） */
export interface FromToMatrixIssue {
  code: string;
  severity: string;
  path: string;
  message: string;
}

/** #43 逐单元格变更明细 */
export interface FromToMatrixChange {
  index: number;
  action: string;
  flowId?: string;
  fromRoleId?: string;
  toRoleId?: string;
  from?: number;
  to?: number;
  tripCountPerPeriod?: number;
  warning?: string;
  [key: string]: unknown;
}

/** #43 响应体：dryRun=true 返预检（含 evaluationPreview，零写盘）；dryRun=false 返落盘结果 */
export interface FromToMatrixResponse {
  valid: boolean;
  dryRun: boolean;
  summary: FromToMatrixSummary;
  changes: FromToMatrixChange[];
  issues: FromToMatrixIssue[];
  /** 仅 dryRun=true：预检的权威评估预览（非法请求时为 null） */
  evaluationPreview?: EvaluationPayload | null;
  /** 仅 dryRun=false：落盘后的主锚点、输入指纹与权威评估 */
  anchors?: Anchors;
  inputHashes?: InputHashes;
  evaluation?: EvaluationPayload;
}

/** #36 POST .../export/hexaly-excel 请求体（后端 extra="forbid"） */
export interface HexalyExportRequest {
  solverOptOverride?: SolverOptView;
  maxNoImproveSec?: number;
  timeLimitSec?: number;
}

/** #37 回传告警（如 SOURCE_HASH_MISMATCH：来源标识或输入指纹与当前情景不一致） */
export interface HexalyImportWarning {
  code: string;
  message: string;
  details?: string[];
}

/** #37 回传排布明细（每个可移动工位一条） */
export interface HexalyImportPlacement {
  roleId: string;
  slotId: string;
  rotationDeg: number;
  posX: number;
  posY: number;
  isRelocated: boolean;
}

/**
 * #37 POST .../import/hexaly-excel 返回体：
 * dryRun=true（HTTP 200）只含权威复核结果；dryRun=false（HTTP 201）追加草稿元数据。
 * 所有指标均由平台确定性引擎重新核验，绝不采用 Excel 自算数字。
 */
export interface HexalyImportResponse {
  caseId: string;
  scenarioId: string;
  dryRun: boolean;
  /** 读值路径：import_table（回传导入表）或 decision_cells（决策格兜底） */
  readPath: string;
  sourceMeta: Record<string, unknown>;
  warnings: HexalyImportWarning[];
  placements: HexalyImportPlacement[];
  inputHashes: InputHashes;
  review: OptimizationCandidate;
  metrics: Metrics;
  objective: OptimizationObjective;
  deltaVsBaseline: CandidateDelta;
  crossingSummary: CrossingSummary;
  crossingConflicts: CrossingConflict[];
  kpiCounts: KpiCounts;
  /* ---- 以下仅落盘模式（dryRun=false）返回 ---- */
  newScenarioId?: string;
  scenarioName?: string;
  authorityStatus?: string;
  temporalGroup?: string;
  dataOrigin?: string;
  importSource?: string;
  parentScenarioId?: string;
  workspacePath?: string;
  persistedEvaluation?: { receipt: Receipt; inputHashes: InputHashes };
}

/* ===================== 阶段 4C-2：DXF 矢量直读导入（#38 / #40） ===================== */

/** 图纸单位（与后端 UNIT_SCALE 一致；系统绝不默认，$INSUNITS 未指定时必须人工选择） */
export type DxfUnit = 'mm' | 'cm' | 'm' | 'inch';

/** 图层语义角色（与后端 LAYER_ROLES 一致） */
export type DxfLayerRole =
  | 'floor_boundary'
  | 'obstacle'
  | 'aisle'
  | 'station_hint'
  | 'label_hint'
  | 'ignore';

export type DxfObstacleType = 'wall' | 'column' | 'no_go_zone' | 'safety_barrier' | 'cleanroom_wall';

export type DxfTransportMode =
  | 'manual_cart'
  | 'pallet_jack'
  | 'forklift'
  | 'agv'
  | 'conveyor'
  | 'crane'
  | 'pedestrian';

export type DxfNodeType = 'intersection' | 'door' | 'dock_access' | 'elevator' | 'waypoint';

export type DxfArcPolicy = 'approximate' | 'reject';

export type DxfMergePolicy = 'replace_mapped';

/** 单个图层映射条目（前端表单 → 提交 JSON） */
export interface DxfLayerMappingEntry {
  layer: string;
  role: DxfLayerRole;
  obstacleType?: DxfObstacleType;
  blocksRouting?: boolean;
  wallThicknessM?: number;
  widthM?: number;
  allowedModes?: DxfTransportMode[];
  oneWay?: boolean;
  costMultiplier?: number;
  nodeType?: DxfNodeType;
  heightLimitM?: number;
}

/** 刚体对齐基准点：DXF 图纸坐标 → 平台世界坐标（米） */
export interface DxfOrigin {
  label: string;
  dxfX: number;
  dxfY: number;
  worldX: number;
  worldY: number;
  rotationDeg: number;
}

/** 可选比例尺核验点（偏差 > 1% 报 SCALE_CHECK_MISMATCH error，系统绝不据此拉伸 CAD 坐标） */
export interface DxfScaleCheck {
  dxfX2: number;
  dxfY2: number;
  expectedDistanceM: number;
}

/** 提交给 #38 的映射表 */
export interface DxfMapping {
  unit: DxfUnit;
  origin: DxfOrigin;
  scaleCheck?: DxfScaleCheck;
  layers: DxfLayerMappingEntry[];
  arcPolicy?: DxfArcPolicy;
  mergePolicy?: DxfMergePolicy;
  renderFloorplanPng?: boolean;
}

/** 统一问题条目（code / severity / layer / handle / column / message） */
export interface DxfIssue {
  code: string;
  severity: string;
  layer: string;
  handle: string;
  column: string;
  message: string;
}

export interface DxfLayerStat {
  layer: string;
  entityCount: number;
  byType: Record<string, number>;
  closedCount: number;
  circleCount: number;
  arcCount: number;
  blockNames: string[];
  /** DXF 原始单位下的包围盒 [minX, minY, maxX, maxY]；无实体时为 null */
  bbox: [number, number, number, number] | null;
  paperspaceEntityCount: number;
}

export interface DxfBlockHint {
  blockName: string;
  layer: string;
  dxfX: number;
  dxfY: number;
  rotationDeg: number;
}

export interface DxfStationHint {
  blockName: string;
  layer: string;
  worldX: number;
  worldY: number;
  rotationDeg: number;
  label?: string | null;
}

export interface DxfIgnoredDetail {
  layer: string;
  reason: string;
  entityCount: number;
  paperspaceEntityCount?: number;
  dxfType?: string;
}

export interface DxfGeometryPreview {
  floorBoundary: Point[] | null;
  obstacleCount: number;
  circleApproximatedCount: number;
  wallOffsetCount: number;
  arcApproximatedCount: number;
  nodeCount: number;
  edgeCount: number;
  splitIntersectionCount: number;
  bboxM: [number, number, number, number] | null;
  floorplan: { widthPx: number; heightPx: number; pixelsPerMeter: number } | null;
}

export interface DxfEvaluationPreview {
  receipt: Receipt;
  inputHashes: InputHashes;
  warnings: string[];
}

/** #38 未传 mapping：mode="layers" 图层清单（严格零写盘） */
export interface DxfLayersResponse {
  caseId: string;
  scenarioId: string;
  dryRun: boolean;
  insunits: number | null;
  insunitsName: string;
  modelspaceEntityCount: number;
  paperspaceEntityCount: number;
  sourceDxfSha256: string;
  mode: 'layers';
  valid: true;
  layerStats: DxfLayerStat[];
  blockHints: DxfBlockHint[];
  warnings: DxfIssue[];
}

/**
 * #38 传入 mapping：mode="preview" 预检（dryRun=true，HTTP 200，零写盘）
 * / 落盘（dryRun=false，HTTP 201，追加草稿元数据）。
 * 映射表未过校验时 valid=false、geometryPreview / evaluationPreview 为 null、summary.note 说明原因。
 */
export interface DxfPreviewResponse {
  caseId: string;
  scenarioId: string;
  dryRun: boolean;
  insunits: number | null;
  insunitsName: string;
  modelspaceEntityCount: number;
  paperspaceEntityCount: number;
  sourceDxfSha256: string;
  mode: 'preview';
  valid: boolean;
  errorCount: number;
  warningCount: number;
  unit?: DxfUnit;
  scaleFactor?: number;
  origin?: DxfOrigin;
  arcPolicy?: DxfArcPolicy;
  mergePolicy?: DxfMergePolicy;
  renderFloorplanPng?: boolean;
  layerStats: DxfLayerStat[];
  issues: DxfIssue[];
  warnings: DxfIssue[];
  ignored: {
    layers: DxfIgnoredDetail[];
    entityCount: number;
    paperspaceEntityCount: number;
    details?: DxfIgnoredDetail[];
  };
  geometryPreview: DxfGeometryPreview | null;
  evaluationPreview: DxfEvaluationPreview | null;
  backgroundLayer?: BackgroundLayer | null;
  stationHints: DxfStationHint[];
  summary: {
    unitScaleText?: string;
    mappedLayerCount?: number;
    ignoredLayerCount?: number;
    ignoredEntityCount?: number;
    splitIntersectionCount?: number;
    assetNames?: Record<string, string>;
    note?: string;
  };
  /* ---- 以下仅落盘模式（dryRun=false，HTTP 201）返回 ---- */
  newScenarioId?: string;
  scenarioName?: string;
  authorityStatus?: string;
  temporalGroup?: string;
  dataOrigin?: string;
  parentScenarioId?: string;
  importSource?: string;
  assetRefs?: Record<string, string>;
  persistedEvaluation?: { receipt: Receipt; inputHashes: InputHashes };
}

export type DxfImportResponse = DxfLayersResponse | DxfPreviewResponse;

/** #40 单条已保存映射配置（mapping 可直接回传给 #38） */
export interface DxfSavedMapping {
  filename: string;
  url: string;
  sourceDxfSha256: string | null;
  createdAt: string | null;
  layerCount: number | null;
  sha256: string;
  sizeBytes: number;
  mapping: DxfMapping | null;
}

/** #40 GET /api/cases/{case_id}/import/dxf/mappings */
export interface DxfMappingListResponse {
  caseId: string;
  mappings: DxfSavedMapping[];
}

/* ===================== 阶段 5B-2：#44 自动候选槽位 / #45 可行域 / #46 预算 Pareto 与备选走廊 =====================
   字段名与 web/api/schemas.py、web/api/routers/optimize.py、engine/solvers/{slot_generator,feasibility,pareto}.py
   保持逐位一致；前端只做展示、格式化与表单校验，绝不自算业务指标或几何可行性。
   ------------------------------------------------------------------------------------------------------------ */

/** #44 采样策略：保留当前位置 / 走廊沿线 / 正交网格 */
export type SlotStrategy = 'keep_current' | 'aisle_adjacent' | 'grid';

/** #44 POST .../solver/generate-slots 请求体（后端 extra="forbid"） */
export interface GenerateSlotsRequest {
  /** 可移动工位 id（≥ 1；锁定工位由前端排除） */
  movableRoleIds: string[];
  /** 缺省 ["keep_current", "aisle_adjacent"] */
  strategies?: SlotStrategy[];
  /** 网格采样步长（m），[0.5, 5.0]，缺省 2.0 */
  stepM?: number;
  /** 通道安全包络（m），[0, 3.0]，缺省 0.2 */
  aisleClearanceM?: number;
  /** 槽位最小间距（m），[0.5, 10.0]，缺省 1.5 */
  minSlotSpacingM?: number;
  /** 槽位上限，[1, 60]，缺省 24 */
  maxSlots?: number;
  /** 允许旋转角，0/90/180/270 的非空子集，缺省 [0, 90] */
  allowedRotationsDeg?: number[];
  /** 是否要求端口可接入走廊，缺省 true */
  requireAisleAccess?: boolean;
  /** 草稿态传入内存平面（零写盘）；只读情景省略 */
  layout2dDraft?: Layout2D;
}

/** #44 返回的候选槽位（生成器不施加能力限制，故不含 allowedCapabilities 键） */
export interface CandidateSlot {
  /** 内部槽位编号：slot-orig-NN（原位）/ slot-auto-NN（自动采样），业务视角不直出 */
  slotId: string;
  x: number;
  y: number;
  maxWidthM: number;
  maxLengthM: number;
  /** 写回 solver_opt 时补空数组（引擎按 falsy 视为不限制） */
  allowedCapabilities?: string[];
}

export interface GenerateSlotsStats {
  movableRoleCount: number;
  fixedRoleCount: number;
  requestedStrategies: string[];
  allowedRotationsDeg: number[];
  candidatePointCount: number;
  originalPointCount: number;
  legalPointCount: number;
  keptSlotCount: number;
  originalSlotCount: number;
  autoSlotCount: number;
  truncatedPointCount: number;
  stepM: number;
  aisleClearanceM: number;
  minSlotSpacingM: number;
  maxSlots: number;
  requireAisleAccess: boolean;
}

/** #44 排除原因计数（7 类，键与 engine/solvers/slot_generator.py 逐位一致） */
export type ExcludedReasonKey =
  | 'outOfBounds'
  | 'obstacleCollision'
  | 'fixedStationOverlap'
  | 'aisleOverlap'
  | 'hardGateDistance'
  | 'noAisleAccess'
  | 'deduped';

export type ExcludedReasons = Record<ExcludedReasonKey, number>;

/** #44 POST .../solver/generate-slots 响应体（纯内存，零写盘） */
export interface GenerateSlotsResponse {
  caseId: string;
  scenarioId: string;
  candidateSlots: CandidateSlot[];
  stats: GenerateSlotsStats;
  excludedReasons: ExcludedReasons;
  warnings: string[];
}

/** #45 POST .../feasibility-map 请求体（后端 extra="forbid"） */
export interface FeasibilityMapRequest {
  roleId: string;
  /** 缺省取该工位当前朝向 */
  rotationDeg?: number | null;
  /** 栅格步长（m），[0.5, 2.0]，缺省 1.0 */
  gridStepM?: number;
  /** 无解时允许旋转搜索（0/90/180/270），缺省 false */
  allowRotationSearch?: boolean;
  /** 通道安全包络（m），缺省 0.2 */
  aisleClearanceM?: number;
  /** 草稿态传入内存平面（零写盘） */
  layout2dDraft?: Layout2D;
}

/** 可行域三态：可放置 / 可放置（有预警）/ 不可放置 */
export type FeasibilityStatus = 'feasible' | 'warning' | 'infeasible';

export interface FeasibilityCell {
  x: number;
  y: number;
  status: FeasibilityStatus;
  /** 纯中文原因（业务视角直接展示） */
  reasons: string[];
  /** 工程码（仅工程视角展示） */
  reasonCodes: string[];
}

export interface FeasibilityCurrentStatus {
  posX: number;
  posY: number;
  rotationDeg: number;
  status: FeasibilityStatus;
  reasons: string[];
  reasonCodes: string[];
}

export interface NearestFeasible {
  posX: number;
  posY: number;
  rotationDeg: number;
  distanceM: number;
  rotated: boolean;
}

/** #45 POST .../feasibility-map 响应体 */
export interface FeasibilityMapResponse {
  caseId: string;
  scenarioId: string;
  roleId: string;
  rotationDeg: number;
  requestedGridStepM: number;
  /** 实际步长（超出 MAX_GRID_POINTS=4000 时自动放大并在 warnings 说明） */
  effectiveGridStepM: number;
  cells: FeasibilityCell[];
  counts: Record<FeasibilityStatus, number> & { total: number };
  currentStatus: FeasibilityCurrentStatus;
  nearestFeasible: NearestFeasible | null;
  warnings: string[];
  elapsedMs: number;
}

/** #46 备选走廊端点：复用既有通道节点（nodeId）或新建坐标点（x/y + 可选中文标签），二者必居其一 */
export interface CandidateCorridorNode {
  nodeId?: string | null;
  x?: number | null;
  y?: number | null;
  label?: string | null;
}

export interface CandidateCorridorInput {
  /** 走廊标识 ^[a-zA-Z0-9_-]{1,64}$（前端自动生成 corr-draft-NN，业务视角不直出） */
  corridorId: string;
  /** 走廊中文名称（1–120，必填） */
  label: string;
  fromNode: CandidateCorridorNode;
  toNode: CandidateCorridorNode;
  widthM: number;
  costMultiplier?: number;
  /** 通行方式（≥ 1，取值见 TRANSPORT_MODE_OPTIONS） */
  allowedModes: string[];
  heightLimitM?: number | null;
  constructionCost: number;
  oneWay?: boolean;
}

/** #46 优化指标：主力工艺实际总距 / 综合加权目标 */
export type ParetoMetric = 'tvdActualPr' | 'objectiveScore';

/** #46 POST .../optimize/pareto 请求体（后端 extra="forbid"） */
export interface ParetoOptimizeRequest {
  solverOptOverride?: SolverOptView;
  subjectiveMode?: string;
  mipBackend?: MipBackend;
  gurobiThreads?: number;
  /** 预算档位（元，每档 ≥ 0，最多 8 档）；省略时后端按 maxInvestment 自动 5 档（0%–100%） */
  budgetLevels?: number[] | null;
  /** 最多同时开启走廊数，≥ 0，缺省 1 */
  maxOpenCorridors?: number;
  /** 备选走廊（≤ 5 条） */
  candidateCorridors?: CandidateCorridorInput[];
  relocationCostByRole?: Record<string, number> | null;
  maxRelocatedCount?: number | null;
  paretoMetric?: ParetoMetric;
}

/** #46 202 受理响应 */
export interface ParetoSubmitResponse {
  jobId: string;
  status: string;
  jobKind: 'pareto';
  caseId: string;
  scenarioId: string;
  solverMethod: string;
}

/** 前沿点中已开启的备选走廊 */
export interface OpenedCorridor {
  corridorId: string;
  label: string;
  constructionCost: number;
}

/** #19 Pareto 任务的备选走廊收益汇总 */
export interface CorridorSummary {
  corridorId: string;
  label: string;
  constructionCost: number;
  /** 入选前沿次数 */
  frontierCount: number;
  /** 最低开启预算（元）；从未入选时为 null */
  minOpenBudget: number | null;
}

/* ===========================================================================
 * 阶段 6A-2：真实物流双口径核算（#47）、计划实际偏差诊断（#48 / #49）
 * 与 Simio 双向桥（#50 / #51）。
 *
 * 口径：全部业务数值（距离、工时、台数、成本、偏差分类、可信度占比、拥堵预览、
 * 动态仿真绩效）均来自后端确定性引擎回执，前端只做表单校验与展示格式化。
 * ========================================================================= */

/** #47 真实物流双口径核算请求（取值区间由引擎统一校验，越界转 422 INVALID_PARAMETER） */
export interface RealisticLogisticsRequest {
  /** 装载率 η ∈ (0, 1] */
  loadFactor?: number;
  /** 分设备装载率覆写（设备 ID → η） */
  loadFactorByEquipment?: Record<string, number> | null;
  /** 工艺趟次向上取整 */
  ceilTrips?: boolean;
  /** 起止频次是否套用装载率 */
  applyLoadFactorToFromTo?: boolean;
  /** 空车回程比例 γ ∈ [0, 1] */
  emptyReturnRatio?: number;
  /** 分设备空车回程比例覆写（设备 ID → γ） */
  emptyReturnRatioByEquipment?: Record<string, number> | null;
  /** 空驶速度折算系数 ∈ [0.5, 2.0] */
  emptySpeedMultiplier?: number;
  subjectiveMode?: string | null;
}

export interface RealisticLogisticsAssumptions {
  loadFactor: number;
  loadFactorByEquipment: Record<string, number>;
  ceilTrips: boolean;
  applyLoadFactorToFromTo: boolean;
  emptyReturnRatio: number;
  emptyReturnRatioByEquipment: Record<string, number>;
  emptySpeedMultiplier: number;
  subjectiveMode: string;
  /** 「基于假设推演」说明原文 */
  note: string;
}

export interface RealisticLogisticsBaseline {
  tvdTotalM: number;
  handlingHoursByEquipment: Record<string, number>;
  requiredFleetByEquipment: Record<string, number>;
  annualOpex: number;
  unreachableFlowCount: number;
}

export interface RealisticLogisticsRealistic {
  tvdLoadedM: number;
  tvdEmptyM: number;
  tvdTotalM: number;
  loadedHours: number;
  emptyHours: number;
  totalHours: number;
  annualOpexLoaded: number;
  annualOpexEmpty: number;
  annualOpexTotal: number;
  unreachableLoadedCount: number;
  unreachableEmptyCount: number;
}

export interface RealisticLogisticsDelta {
  tvdDeltaM: number;
  tvdDeltaPct: number;
  hoursDelta: number;
  hoursDeltaPct: number;
  requiredFleetDeltaTotal: number;
  /** 存在不可达路线（重车或空车回程）时为 null：成本差值不构成完整经济性对比 */
  annualOpexDelta: number | null;
  opexComparable: boolean;
}

export interface RealisticFlowRow {
  flowId: string;
  displayName: string;
  flowType: string;
  fromRoleId: string;
  toRoleId: string;
  fromRoleName: string;
  toRoleName: string;
  equipmentId: string | null;
  reachable: boolean;
  baseTrips: number;
  effectiveTrips: number;
  emptyTrips: number;
  /** 周期累计重车距离（= 有效重车趟次 × 单趟重车距离） */
  loadedDistanceM: number;
  /** 周期累计空驶距离（= 空车趟次 × 单趟回程距离；与顶部「空驶」汇总同口径） */
  emptyDistanceM: number;
  /** 单趟重车距离（工程视角附加；不可达行为 null） */
  loadedLegDistanceM: number | null;
  /** 单趟空车回程距离（工程视角附加；不可达行为 null） */
  emptyLegDistanceM: number | null;
  emptyReturnUnreachable: boolean;
  emptyReturnReason: string | null;
  emptyReturnDetail: string;
  loadedHours: number;
  emptyHours: number;
  totalHours: number;
}

export interface RealisticEquipmentRow {
  equipmentId: string;
  displayName: string;
  transportMode: string;
  loadedHours: number;
  emptyHours: number;
  totalHours: number;
  baseRequiredFleet: number;
  realisticRequiredFleet: number;
  requiredFleetDelta: number;
  fleetAvailableQty: number;
  utilizationPct: number | null;
  grade: string;
  gradeLabel: string;
}

export interface RealisticEdgeLoadRow {
  edgeId: string;
  baseTrips: number;
  loadedTrips: number;
  emptyTrips: number;
  totalTrips: number;
  deltaTrips: number;
  deltaPct: number;
}

/** #47 响应：理论满载 vs 真实口径双口径核算回执 */
export interface RealisticLogisticsPayload {
  caseId: string;
  scenarioId: string;
  engineVersion: string;
  isHypothetical: boolean;
  inputHashes: InputHashes;
  assumptions: RealisticLogisticsAssumptions;
  baseline: RealisticLogisticsBaseline;
  realistic: RealisticLogisticsRealistic;
  delta: RealisticLogisticsDelta;
  flows: RealisticFlowRow[];
  equipmentSummary: RealisticEquipmentRow[];
  edgeLoads: RealisticEdgeLoadRow[];
  warnings: string[];
}

/** 数据来源可信度 5 级工程码（中文标签由后端 label 给出） */
export type ActualSourceLevel =
  | 'wms_task'
  | 'rtls_track'
  | 'mes_completion'
  | 'field_survey'
  | 'manual_estimate';

/** 偏差分类工程码（中文标签由后端 categoryLabel 给出） */
export type ActualDeviationCategory = 'UNPLANNED_ROUTE' | 'SURGE_OVER_PLAN' | 'UNDER_PLAN' | 'MATCHED';

export interface ActualTrustRow {
  level: string;
  label: string;
  rowCount: number;
  tripTotal: number;
  /** 该级别车次占已匹配总车次的百分比 */
  tripSharePct: number;
}

export interface ActualDeviationRow {
  fromRoleId: string;
  toRoleId: string;
  fromRoleName: string;
  toRoleName: string;
  plannedTrips: number;
  actualTrips: number;
  deltaTrips: number;
  deltaPct: number;
  category: string;
  categoryLabel: string;
  checkHint: string;
  /** 计划外路线且反向存在计划车次时置 true（疑似返工 / 逆流） */
  isSuspectedRework: boolean;
  equipmentId: string | null;
  distanceM: number | null;
}

export interface ActualUnmatchedRow {
  rowNo: number;
  rawFrom: string;
  rawTo: string;
  rawTrips: unknown;
  reason: string;
}

export interface ActualUnreachablePair {
  fromRoleId: string;
  toRoleId: string;
  reasonCode: string;
  detail: string;
}

/** 计划侧不可达工位对（阶段 5A–6A 审计 P1-01：全计划口径遍历时检出） */
export interface ActualPlannedUnreachablePair {
  fromRoleId: string;
  toRoleId: string;
  plannedTrips: number;
  reasonCode: string;
  detail: string;
}

/**
 * #48 距离双口径（阶段 5A–6A 审计 P1-01）：
 * - 全计划口径：fullPlannedTotalDistanceM（兼容键 plannedTotalDistanceM）+ fullDistanceDeltaPct（兼容键 distanceDeltaPct）；
 * - 同范围口径：coveredPlannedTotalDistanceM + coveredDistanceDeltaPct（仅台账已覆盖的已匹配可达工位对）；
 * - 覆盖率：plannedPairCount / coveredPlannedPairCount / plannedRouteCoveragePct / plannedTripsCoveragePct / isPartialSample。
 */
export interface ActualCompareDistance {
  /** 兼容键：全计划客观总距 */
  plannedTotalDistanceM: number;
  actualTotalDistanceM: number;
  /** 兼容键：全量距离偏差 */
  distanceDeltaPct: number;
  fullPlannedTotalDistanceM: number;
  coveredPlannedTotalDistanceM: number;
  fullDistanceDeltaPct: number;
  coveredDistanceDeltaPct: number;
  plannedPairCount: number;
  coveredPlannedPairCount: number;
  plannedRouteCoveragePct: number;
  plannedTripsCoveragePct: number;
  isPartialSample: boolean;
}

export interface ActualEdgeDeviationRow {
  edgeId: string;
  plannedTrips: number;
  actualTrips: number;
  deltaTrips: number;
  deltaPct: number;
}

/** #48 响应：计划 vs 实际偏差诊断回执 */
export interface ActualComparePayload {
  caseId: string;
  scenarioId: string;
  fileName: string;
  rowCount: number;
  matchedRowCount: number;
  unmatchedRows: ActualUnmatchedRow[];
  trustSummary: ActualTrustRow[];
  deviationThresholdPct: number;
  deviations: ActualDeviationRow[];
  summary: {
    plannedTripsTotal: number;
    actualTripsTotal: number;
    deltaTrips: number;
    deltaPct: number;
    unplannedRouteCount: number;
    surgeOverPlanCount: number;
    underPlanCount: number;
    matchedCount: number;
  };
  distance: ActualCompareDistance;
  unreachableActualPairs: ActualUnreachablePair[];
  /** 计划侧不可达工位对（全计划口径遍历时检出；不计入全计划总距） */
  unreachablePlannedPairs: ActualPlannedUnreachablePair[];
  edgeDeviations: ActualEdgeDeviationRow[];
  warnings: string[];
}

export type SimioExportFormat = 'json' | 'xlsx';

/** #50 导出 Simio 标准包请求（零写盘） */
export interface SimioExportRequest {
  format?: SimioExportFormat;
  /** 是否附带真实搬运需求（装载率与空驶） */
  includeRealistic?: boolean;
  loadFactor?: number;
  emptyReturnRatio?: number;
  subjectiveMode?: string | null;
}

/** Simio 回传动态仿真绩效（白名单字段，未识别字段后端忽略并告警） */
export interface SimioDynamicMetrics {
  /** 日吞吐量 */
  dailyThroughput?: number;
  /** 平均在制品 */
  avgWip?: number;
  /** 平均交付周期（小时） */
  avgLeadTimeHr?: number;
  /** 设备等待占比（设备 ID → 百分比） */
  vehicleWaitPctByEquipment?: Record<string, number>;
  /** 通道段平均排队长度（通道段 ID → 长度） */
  avgQueueLengthByEdge?: Record<string, number>;
}

/** 契约校验问题（阻断写回） */
export interface SimioIssue {
  code: string;
  path: string;
  message: string;
}

/** 拥堵校准前后摘要 */
export interface SimioCongestionBrief {
  hasDesSim: boolean;
  isUnapprovedAssumption: boolean;
  maxRhoPeak: number;
  redCount: number;
  amberCount: number;
  greenCount: number;
}

/** #51 响应：Simio 回传预检（dryRun=true，零写盘零入库）或写回回执 */
export interface SimioImportResponse {
  caseId: string;
  scenarioId: string;
  dryRun: boolean;
  /** 契约校验是否通过（false 时禁止写回） */
  valid: boolean;
  issues: SimioIssue[];
  warnings: string[];
  desSim: Record<string, unknown> | null;
  dynamicMetrics: SimioDynamicMetrics | null;
  sourceRunId: string | null;
  modelVersion: string | null;
  sourceTimestamp: string | null;
  congestionPreview: {
    before: SimioCongestionBrief | null;
    after: SimioCongestionBrief | null;
  };
  inputHashes: InputHashes;
  /**
   * 阶段 5A–6A 审计 P1-02：回传包自带的来源指纹（未携带时为 null）与导入时当前指纹。
   * 落库绑定的是**来源指纹**，因此旧布局的仿真包重提给新布局后，对比页 #10 与拥堵页 #23
   * 仍会诚实判定为「基于旧版布局（待重跑仿真）」，绝不洗白。
   */
  sourceInputHashes: Partial<InputHashes> | null;
  importedAtHashes: InputHashes;
  hasSourceHashMismatch: boolean;
  persisted: boolean;
  runId: string | null;
}

/** #10 扩展：单个情景最近一次 Simio 仿真台账快照 */
export interface SimioScenarioSummary {
  runId: string;
  sourceRunId: string | null;
  modelVersion: string | null;
  sourceTimestamp: string | null;
  storedAt: string;
  dynamicMetrics: SimioDynamicMetrics | null;
  /** 写回时绑定的输入指纹（用于判定布局是否已变更） */
  boundHashes: {
    anchorSha256: string;
    layout2dViewSha256: string;
  };
  /** 绑定指纹与当前情景不一致时为 true：需重跑仿真 */
  isStale: boolean;
}

