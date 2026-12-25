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

export interface Layout2D {
  viewDomain: string;
  schemaVersion: string;
  coordinateSystem: CoordinateSystem;
  floorBoundary: Point[];
  backgroundLayer?: unknown;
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
