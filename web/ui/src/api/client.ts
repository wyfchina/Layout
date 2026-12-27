/**
 * 后端 REST 客户端：与 web/api 的路由一一对应（阶段 2 的 16 个接口 + 阶段 3A 的 10 个接口
 * + 阶段 3B 新增的 1 个治理只读接口）。
 * 所有业务数值（KPI、违约、路径、工时、成本）都只从后端回执读取。
 */

import type {
  ActualComparePayload,
  AdoptCandidateResponse,
  AuthorityStatusDefault,
  CaseDetail,
  CaseSummary,
  CloneResponse,
  ComparisonPayload,
  CongestionPayload,
  ContractIssue,
  CreateCaseRequest,
  CreateCaseResponse,
  DeleteCaseResponse,
  DraftPreviewPayload,
  DxfExportRequest,
  DxfImportResponse,
  DxfMappingListResponse,
  ErrorEnvelope,
  EvaluationPayload,
  FeasibilityMapRequest,
  FeasibilityMapResponse,
  FloorplanUploadResponse,
  FlowDeleteResponse,
  FlowElementRequest,
  FlowElementResponse,
  FromToMatrixRequest,
  FromToMatrixResponse,
  GenerateSlotsRequest,
  GenerateSlotsResponse,
  GovernanceReview,
  GovernanceReviewList,
  HexalyExportRequest,
  HexalyImportResponse,
  ImportMode,
  ImportResult,
  InputHashes,
  JobView,
  Layout2D,
  OptimizeRequest,
  OptimizeSubmitResponse,
  ParetoOptimizeRequest,
  ParetoSubmitResponse,
  Receipt,
  ReceiptRow,
  RealisticLogisticsPayload,
  RealisticLogisticsRequest,
  SaveLayoutResponse,
  ScenarioDeleteResponse,
  ScenarioPayload,
  SensitivityPayload,
  SimioExportRequest,
  SimioImportResponse,
  SolverCapabilities,
  SolverOptSaveResponse,
  SolverOptView,
  StationDeleteResponse,
  StationElementRequest,
  StationElementResponse,
  ValidateResponse,
} from './types';

export interface SensitivityRequestPayload {
  mode: 'volume_sweep' | 'edge_closure' | 'fleet_reduction';
  multipliers?: number[];
  materialIds?: string[];
  closedEdgeIds?: string[];
  fleetDelta?: Array<{ equipmentId: string; deltaQty: number }>;
}

export type AcknowledgeAction = 'plan_fix' | 'waive_with_evidence' | 'accepted_risk';

export interface AcknowledgePayload {
  findingId: string;
  action: AcknowledgeAction;
  rationale: string;
  signerName: string;
}


export class ApiError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly issues: ContractIssue[];

  constructor(status: number, envelope: ErrorEnvelope | null, fallbackMessage: string) {
    super(envelope?.message ?? fallbackMessage);
    this.name = 'ApiError';
    this.status = status;
    this.errorCode = envelope?.errorCode ?? 'HTTP_ERROR';
    this.issues = envelope?.issues ?? [];
  }
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init.headers ?? {}),
    },
  });
  if (!response.ok) {
    let envelope: ErrorEnvelope | null = null;
    try {
      envelope = (await response.json()) as ErrorEnvelope;
    } catch {
      envelope = null;
    }
    throw new ApiError(response.status, envelope, `请求失败（HTTP ${response.status}）`);
  }
  return (await response.json()) as T;
}

/** multipart/form-data 请求：不得手工设置 Content-Type，交给浏览器写入 boundary */
async function requestForm<T>(path: string, form: FormData): Promise<T> {
  const response = await fetch(path, { method: 'POST', body: form });
  if (!response.ok) {
    let envelope: ErrorEnvelope | null = null;
    try {
      envelope = (await response.json()) as ErrorEnvelope;
    } catch {
      envelope = null;
    }
    throw new ApiError(response.status, envelope, `请求失败（HTTP ${response.status}）`);
  }
  return (await response.json()) as T;
}

function jsonBody(payload: unknown): string {
  return JSON.stringify(payload);
}

/** 从 Content-Disposition 解析附件文件名（解析失败时回退到约定命名） */
function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utf8?.[1]) {
    try {
      return decodeURIComponent(utf8[1]);
    } catch {
      return fallback;
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain?.[1] ?? fallback;
}

/** 触发浏览器下载：Blob → 临时链接触发（零原生弹窗，不落任何本地路径） */
function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

/**
 * 二进制流下载（阶段 6A-2 #49 / #50 共用）：非 2xx 抛 ApiError，
 * 成功时解析 Content-Disposition 文件名并触发浏览器下载。
 */
async function downloadBlob(
  path: string,
  init: RequestInit,
  fallbackFilename: string,
  errorLabel: string,
): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch(path, init);
  if (!response.ok) {
    let envelope: ErrorEnvelope | null = null;
    try {
      envelope = (await response.json()) as ErrorEnvelope;
    } catch {
      envelope = null;
    }
    throw new ApiError(response.status, envelope, `${errorLabel}（HTTP ${response.status}）`);
  }
  const blob = await response.blob();
  const filename = filenameFromDisposition(
    response.headers.get('Content-Disposition'),
    fallbackFilename,
  );
  triggerDownload(blob, filename);
  return { blob, filename };
}

export const api = {
  /** 1. GET /api/health */
  health: () => request<{ status: string; engineVersion: string; caseCount: number }>('/api/health'),

  /** 2. GET /api/cases */
  listCases: () => request<CaseSummary[]>('/api/cases'),

  /** 3. GET /api/cases/{case_id} */
  getCase: (caseId: string) => request<CaseDetail>(`/api/cases/${caseId}`),

  /** 4. POST /api/cases/{case_id}/validate */
  validateCase: (caseId: string) =>
    request<ValidateResponse>(`/api/cases/${caseId}/validate`, { method: 'POST' }),

  /** 5. GET /api/cases/{case_id}/scenarios/{scenario_id} */
  getScenario: (caseId: string, scenarioId: string) =>
    request<ScenarioPayload>(`/api/cases/${caseId}/scenarios/${scenarioId}`),

  /** 6. POST .../evaluate —— 无副作用草稿试算 */
  evaluateDraft: (
    caseId: string,
    scenarioId: string,
    payload: { layout2dDraft: Layout2D; changedRoleIds?: string[] },
    signal?: AbortSignal,
  ) =>
    request<DraftPreviewPayload>(`/api/cases/${caseId}/scenarios/${scenarioId}/evaluate`, {
      method: 'POST',
      body: jsonBody(payload),
      signal,
    }),

  /** 7. POST .../clone */
  cloneScenario: (
    caseId: string,
    scenarioId: string,
    payload: { newScenarioId: string; scenarioName: string; description?: string },
  ) =>
    request<CloneResponse>(`/api/cases/${caseId}/scenarios/${scenarioId}/clone`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 8. PUT .../views/layout_2d */
  saveLayout: (caseId: string, scenarioId: string, layout: Layout2D) =>
    request<SaveLayoutResponse>(`/api/cases/${caseId}/scenarios/${scenarioId}/views/layout_2d`, {
      method: 'PUT',
      body: jsonBody(layout),
    }),

  /** 9. PUT .../views/heatmap_viz */
  saveHeatmap: (caseId: string, scenarioId: string, heatmap: unknown) =>
    request<{ inputHashes: InputHashes }>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/views/heatmap_viz`,
      { method: 'PUT', body: jsonBody(heatmap) },
    ),

  /** 10. POST /api/cases/{case_id}/compare */
  compare: (caseId: string, scenarioIds?: string[]) =>
    request<ComparisonPayload>(`/api/cases/${caseId}/compare`, {
      method: 'POST',
      body: jsonBody({ scenarioIds: scenarioIds ?? null }),
    }),

  /** 11. GET /api/cases/{case_id}/receipts 与 GET /api/receipts/{receipt_id} */
  listReceipts: (caseId: string, scenarioId?: string) => {
    const query = scenarioId ? `?scenarioId=${encodeURIComponent(scenarioId)}` : '';
    return request<ReceiptRow[]>(`/api/cases/${caseId}/receipts${query}`);
  },
  getReceipt: (receiptId: string) => request<Receipt>(`/api/receipts/${receiptId}`),

  /** 12. GET /api/cases/{case_id}/export/html */
  exportHtmlUrl: (caseId: string, scenarioIds?: string[]) => {
    const query = scenarioIds?.length ? `?scenarioIds=${scenarioIds.join(',')}` : '';
    return `/api/cases/${caseId}/export/html${query}`;
  },

  /** 13. POST .../elements/station */
  addStation: (caseId: string, scenarioId: string, payload: StationElementRequest) =>
    request<StationElementResponse>(`/api/cases/${caseId}/scenarios/${scenarioId}/elements/station`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 14. POST .../elements/flow */
  addFlow: (caseId: string, scenarioId: string, payload: FlowElementRequest) =>
    request<FlowElementResponse>(`/api/cases/${caseId}/scenarios/${scenarioId}/elements/flow`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 15. DELETE .../elements/station/{role_id} —— 仅草稿工作区未锁定工位 */
  deleteStation: (caseId: string, scenarioId: string, roleId: string) =>
    request<StationDeleteResponse>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/elements/station/${encodeURIComponent(roleId)}`,
      { method: 'DELETE' },
    ),

  /** 16. DELETE .../elements/flow/{flow_id} —— 仅草稿工作区 */
  deleteFlow: (caseId: string, scenarioId: string, flowId: string) =>
    request<FlowDeleteResponse>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/elements/flow/${encodeURIComponent(flowId)}`,
      { method: 'DELETE' },
    ),

  /** 17. PUT .../views/solver_opt —— 仅可写草稿（基准 403、契约不通过 422 且不落盘） */
  saveSolverOpt: (caseId: string, scenarioId: string, view: SolverOptView) =>
    request<SolverOptSaveResponse>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/views/solver_opt`,
      { method: 'PUT', body: jsonBody(view) },
    ),

  /** 18. POST .../optimize —— 提交异步寻优任务（不修改当前情景） */
  submitOptimize: (caseId: string, scenarioId: string, payload: OptimizeRequest = {}) =>
    request<OptimizeSubmitResponse>(`/api/cases/${caseId}/scenarios/${scenarioId}/optimize`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 19. GET /api/jobs/{job_id} —— 任务状态、进度与经权威复核的候选列表 */
  getJob: (jobId: string) => request<JobView>(`/api/jobs/${encodeURIComponent(jobId)}`),

  /** 20. POST /api/jobs/{job_id}/cancel —— 幂等；非本进程运行中 409 */
  cancelJob: (jobId: string) =>
    request<JobView>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),

  /** 21. POST /api/jobs/{job_id}/candidates/{rank}/adopt —— 采纳为未批准草稿（只写 output/workspaces/） */
  adoptCandidate: (
    jobId: string,
    rank: number,
    payload: { newScenarioId: string; scenarioName: string; description?: string },
  ) =>
    request<AdoptCandidateResponse>(
      `/api/jobs/${encodeURIComponent(jobId)}/candidates/${rank}/adopt`,
      { method: 'POST', body: jsonBody(payload) },
    ),

  /** 22. POST .../sensitivity —— 无副作用敏感性压测（不写盘不写库） */
  runSensitivity: (caseId: string, scenarioId: string, payload: SensitivityRequestPayload) =>
    request<SensitivityPayload>(`/api/cases/${caseId}/scenarios/${scenarioId}/sensitivity`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 23. POST .../congestion —— 无副作用高峰拥堵推演（缺 des_sim 时回退未批准假设） */
  runCongestion: (caseId: string, scenarioId: string, payload: { peakFactorOverride?: number }) =>
    request<CongestionPayload>(`/api/cases/${caseId}/scenarios/${scenarioId}/congestion`, {
      method: 'POST',
      body: jsonBody(payload),
    }),

  /** 24. POST .../governance/review —— 发起四模块分权治理审查（只质询不否决） */
  createGovernanceReview: (
    caseId: string,
    scenarioId: string,
    payload: { mode?: 'deterministic_only' | 'llm_assisted' } = {},
  ) =>
    request<GovernanceReview>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/governance/review`,
      { method: 'POST', body: jsonBody(payload) },
    ),

  /** 25. GET .../governance/reviews —— 审查摘要列表（动态标注 isStale） */
  listGovernanceReviews: (caseId: string, scenarioId: string) =>
    request<GovernanceReviewList>(
      `/api/cases/${caseId}/scenarios/${scenarioId}/governance/reviews`,
    ),

  /** 26. POST /api/governance/reviews/{review_id}/acknowledge —— 逐条人工签认 */
  acknowledgeFinding: (reviewId: string, payload: AcknowledgePayload) =>
    request<GovernanceReview>(
      `/api/governance/reviews/${encodeURIComponent(reviewId)}/acknowledge`,
      { method: 'POST', body: jsonBody(payload) },
    ),

  /** 27. GET /api/governance/reviews/{review_id} —— 3B 新增：刷新后继续签认（避免重复发起覆盖签认） */
  getGovernanceReview: (reviewId: string) =>
    request<GovernanceReview>(`/api/governance/reviews/${encodeURIComponent(reviewId)}`),

  /** 28. POST /api/cases —— 新建工作区空白案例（仅写 output/workspaces/，整包过契约门禁后原子落盘） */
  createCase: (payload: CreateCaseRequest) =>
    request<CreateCaseResponse>('/api/cases', { method: 'POST', body: jsonBody(payload) }),

  /** 29. GET /api/templates/excel —— 6 页签中文模板下载直链（attachment） */
  excelTemplateUrl: (withSamples = true) =>
    `/api/templates/excel?withSamples=${withSamples ? 'true' : 'false'}`,

  /** 30. POST /api/cases/import/excel —— 两阶段导入：dryRun=true 零落盘预检，false 原子落盘 */
  importExcel: (options: {
    file: File;
    dryRun: boolean;
    mode: ImportMode;
    targetCaseId?: string | null;
    ignoreSampleRows?: boolean;
    authorityStatusDefault?: AuthorityStatusDefault;
  }) => {
    const form = new FormData();
    form.append('file', options.file);
    form.append('dryRun', options.dryRun ? 'true' : 'false');
    form.append('mode', options.mode);
    if (options.mode === 'update_anchors' && options.targetCaseId) {
      form.append('targetCaseId', options.targetCaseId);
    }
    form.append('ignoreSampleRows', options.ignoreSampleRows ? 'true' : 'false');
    form.append('authorityStatusDefault', options.authorityStatusDefault ?? 'candidate_not_approved');
    return requestForm<ImportResult>('/api/cases/import/excel', form);
  },

  /** 31. POST /api/cases/import/cdm-uns —— 静态快照两阶段导入（零网络、纯文件转换） */
  importCdmUns: (options: {
    file: File;
    dryRun: boolean;
    mode: ImportMode;
    targetCaseId?: string | null;
    floorWidthM?: number | null;
    floorLengthM?: number | null;
  }) => {
    const form = new FormData();
    form.append('file', options.file);
    form.append('dryRun', options.dryRun ? 'true' : 'false');
    form.append('mode', options.mode);
    if (options.mode === 'update_anchors' && options.targetCaseId) {
      form.append('targetCaseId', options.targetCaseId);
    }
    if (options.floorWidthM !== undefined && options.floorWidthM !== null) {
      form.append('floorWidthM', String(options.floorWidthM));
    }
    if (options.floorLengthM !== undefined && options.floorLengthM !== null) {
      form.append('floorLengthM', String(options.floorLengthM));
    }
    return requestForm<ImportResult>('/api/cases/import/cdm-uns', form);
  },

  /** 32. POST /api/cases/{case_id}/assets/floorplan —— 上传底图（PNG/JPEG/WebP，≤ 10 MB） */
  uploadFloorplan: (caseId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return requestForm<FloorplanUploadResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/assets/floorplan`,
      form,
    );
  },

  /** 33. GET /api/cases/{case_id}/assets/{filename} —— 底图直链（正则 + resolve 双重防路径穿越） */
  assetUrl: (caseId: string, filename: string) =>
    `/api/cases/${encodeURIComponent(caseId)}/assets/${encodeURIComponent(filename)}`,

  /** 34. DELETE /api/cases/{case_id} —— 仅允许删除仅存在于 output/workspaces/ 的自建案例 */
  deleteCase: (caseId: string) =>
    request<DeleteCaseResponse>(`/api/cases/${encodeURIComponent(caseId)}`, { method: 'DELETE' }),

  /** 35. GET /api/solvers/capabilities —— 只读探测各求解后端可用性（gurobi 为实时探测） */
  getSolverCapabilities: () => request<SolverCapabilities>('/api/solvers/capabilities'),

  /**
   * 36. POST .../export/hexaly-excel —— 导出 6 页签 Analytic Solver / Hexaly 工作簿（零写盘）。
   * 返回 Blob 与文件名，并触发浏览器下载；失败时抛 ApiError（422 SOLVER_OPT_MISSING / CONTRACT_VIOLATION）。
   */
  exportHexalyExcel: async (
    caseId: string,
    scenarioId: string,
    body?: HexalyExportRequest,
  ): Promise<{ blob: Blob; filename: string }> => {
    const response = await fetch(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/export/hexaly-excel`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: jsonBody(body ?? {}),
      },
    );
    if (!response.ok) {
      let envelope: ErrorEnvelope | null = null;
      try {
        envelope = (await response.json()) as ErrorEnvelope;
      } catch {
        envelope = null;
      }
      throw new ApiError(response.status, envelope, `导出失败（HTTP ${response.status}）`);
    }
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('Content-Disposition'),
      `${caseId}-${scenarioId}-hexaly.xlsx`,
    );
    triggerDownload(blob, filename);
    return { blob, filename };
  },

  /**
   * 37. POST .../import/hexaly-excel —— 回传已求解工作簿（dryRun=true 预检零写盘 / false 落盘草稿）。
   * 表单字段：file、dryRun、newScenarioId?、scenarioName?、solverOptOverride?（JSON 字符串）。
   */
  importHexalyExcel: (caseId: string, scenarioId: string, form: FormData) =>
    requestForm<HexalyImportResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/import/hexaly-excel`,
      form,
    ),

  /**
   * 38. POST .../import/dxf —— DXF 矢量直读导入（multipart/form-data）。
   * 表单字段：file、dryRun、mapping?（JSON 字符串）、newScenarioId?、scenarioName?。
   * 未传 mapping → 200 mode="layers"（图层清单，零写盘）；
   * 传 mapping 且 dryRun=true → 200 mode="preview"（预检，零写盘）；
   * dryRun=false 且 errorCount=0 → 201 落盘未批准候选草稿。
   */
  importDxfScenario: (caseId: string, scenarioId: string, form: FormData) =>
    requestForm<DxfImportResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/import/dxf`,
      form,
    ),

  /** 40. GET /api/cases/{case_id}/import/dxf/mappings —— 列示工作区已保存的映射配置（目录不存在返回空列表） */
  listDxfMappings: (caseId: string) =>
    request<DxfMappingListResponse>(`/api/cases/${encodeURIComponent(caseId)}/import/dxf/mappings`),

  /**
   * 41. DELETE .../scenarios/{scenario_id} —— 仅允许删除工作区草稿情景。
   * 只读基准 / 示例 403 FORBIDDEN_READONLY_BENCHMARK；案例最后一个情景 409 LAST_SCENARIO_NOT_DELETABLE；
   * 该情景仍有排队 / 运行中寻优任务 409 SCENARIO_BUSY；成功后同步清理该情景的 SQLite 记录。
   */
  deleteScenario: (caseId: string, scenarioId: string) =>
    request<ScenarioDeleteResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}`,
      { method: 'DELETE' },
    ),

  /**
   * 42. POST .../export/dxf —— 按图种导出分层可编辑 R2010 ASCII DXF 工程图纸（零写盘）。
   * 返回 Blob 与文件名并触发浏览器下载；失败抛 ApiError
   * （503 DXF_ENGINE_UNAVAILABLE / 422 CONTRACT_VIOLATION / 422 BASELINE_REQUIRED / 404）。
   */
  exportDxf: async (
    caseId: string,
    scenarioId: string,
    body: DxfExportRequest,
  ): Promise<{ blob: Blob; filename: string }> => {
    const response = await fetch(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/export/dxf`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: jsonBody(body),
      },
    );
    if (!response.ok) {
      let envelope: ErrorEnvelope | null = null;
      try {
        envelope = (await response.json()) as ErrorEnvelope;
      } catch {
        envelope = null;
      }
      throw new ApiError(response.status, envelope, `DXF 导出失败（HTTP ${response.status}）`);
    }
    const blob = await response.blob();
    const filename = filenameFromDisposition(
      response.headers.get('Content-Disposition'),
      `${caseId}-${scenarioId}-${body.preset}.dxf`,
    );
    triggerDownload(blob, filename);
    return { blob, filename };
  },

  /**
   * 43. PUT .../elements/from-to-matrix —— 两阶段批量更新 from_to_trip 起止频次矩阵。
   * dryRun=true：零写盘预检（非法时 200 + valid=false + 中文 issues）；
   * dryRun=false：过契约校验后原子写盘 + 重算权威评估（非法时 422 IMPORT_VALIDATION_FAILED 且磁盘零变化）；
   * 只读基准情景一律 403 FORBIDDEN_READONLY_BENCHMARK。
   */
  updateFromToMatrix: (caseId: string, scenarioId: string, body: FromToMatrixRequest) =>
    request<FromToMatrixResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/elements/from-to-matrix`,
      { method: 'PUT', body: jsonBody(body) },
    ),

  /**
   * 44. POST .../solver/generate-slots —— 自动候选槽位采样（纯内存，零写盘）。
   * 草稿态可传 layout2dDraft（内存平面）；参数越界 400 INVALID_PARAMETER；
   * 平面未过 layout_2d 契约 422 CONTRACT_VIOLATION。
   */
  generateSlots: (caseId: string, scenarioId: string, body: GenerateSlotsRequest) =>
    request<GenerateSlotsResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/solver/generate-slots`,
      { method: 'POST', body: jsonBody(body) },
    ),

  /**
   * 45. POST .../feasibility-map —— 红黄绿可行域 + 最近可行位（纯内存，零写盘）。
   * 支持 AbortSignal：快速切换选中工位 / 拖拽松手时由调用方取消过期请求；
   * 工位未放置 404 ROLE_NOT_FOUND。
   */
  feasibilityMap: (
    caseId: string,
    scenarioId: string,
    body: FeasibilityMapRequest,
    signal?: AbortSignal,
  ) =>
    request<FeasibilityMapResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/feasibility-map`,
      { method: 'POST', body: jsonBody(body), signal },
    ),

  /**
   * 46. POST .../optimize/pareto —— 预算折中 Pareto 与备选走廊联合寻优（202 受理，异步）。
   * 备选走廊同步校验：失败 422 CORRIDOR_VALIDATION_FAILED（issues[].path = candidateCorridors[corridorId]），
   * 调用方据此把问题精确绑定回走廊行；成功后按 #19 轮询（jobKind === "pareto"）。
   */
  submitParetoOptimize: (caseId: string, scenarioId: string, body: ParetoOptimizeRequest) =>
    request<ParetoSubmitResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/optimize/pareto`,
      { method: 'POST', body: jsonBody(body) },
    ),

  /**
   * 47. POST .../logistics/realistic —— 真实物流双口径核算（理论满载 vs 真实口径；纯内存零写盘零入库）。
   * 参数越界 422 INVALID_PARAMETER；支持 AbortSignal，供切换情景时取消过期请求。
   */
  evaluateRealisticLogistics: (
    caseId: string,
    scenarioId: string,
    body: RealisticLogisticsRequest = {},
    signal?: AbortSignal,
  ) =>
    request<RealisticLogisticsPayload>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/logistics/realistic`,
      { method: 'POST', body: jsonBody(body), signal },
    ),

  /**
   * 48. POST .../logistics/actual-compare —— 上传实际搬运台账（.xlsx / .csv / .json）做计划实际偏差诊断（零写盘）。
   * 表单字段：file、deviationThresholdPct、subjectiveMode?（可选）；
   * 失败抛 ApiError（413 FILE_TOO_LARGE / 400 UNSUPPORTED_EXTENSION / 422 INVALID_ACTUAL_FILE 等）。
   */
  compareActualLogistics: (
    caseId: string,
    scenarioId: string,
    file: File,
    options: { deviationThresholdPct?: number; subjectiveMode?: string | null } = {},
  ) => {
    const form = new FormData();
    form.append('file', file);
    form.append('deviationThresholdPct', String(options.deviationThresholdPct ?? 25));
    if (options.subjectiveMode) form.append('subjectiveMode', options.subjectiveMode);
    return requestForm<ActualComparePayload>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/logistics/actual-compare`,
      form,
    );
  },

  /**
   * 49. GET /api/cases/{case_id}/logistics/actual-template —— 下载中文实际搬运台账模板（.xlsx 二进制流，零写盘）。
   * withSamples=true 含示例行，false 为空白模板；返回 Blob 与文件名并触发浏览器下载。
   */
  downloadActualLogisticsTemplate: (caseId: string, withSamples = true) =>
    downloadBlob(
      `/api/cases/${encodeURIComponent(caseId)}/logistics/actual-template?withSamples=${
        withSamples ? 'true' : 'false'
      }`,
      { method: 'GET' },
      `${caseId}-actual-logistics-template.xlsx`,
      '模板下载失败',
    ),

  /**
   * 50. POST .../export/simio —— 导出 Simio 标准包（零写盘）。
   * format='xlsx' → 6 页签中文工作簿；format='json' → 标准 JSON 数据包；两者均触发浏览器下载。
   */
  exportSimioPackage: (caseId: string, scenarioId: string, body: SimioExportRequest = {}) =>
    downloadBlob(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/export/simio`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: jsonBody(body),
      },
      `${caseId}-${scenarioId}-simio.${body.format === 'xlsx' ? 'xlsx' : 'json'}`,
      'Simio 导出失败',
    ),

  /**
   * 51. POST .../import/simio —— 回传 Simio 结果（dryRun=true 零写盘零入库预检 / false 写回草稿并入台账）。
   * 表单字段：file、dryRun；只读基准写回 403 FORBIDDEN_READONLY_BENCHMARK；
   * 校验不通过且 dryRun=false 时 422 SIMIO_VALIDATION_FAILED（磁盘与台账保持原样）。
   */
  importSimioResults: (caseId: string, scenarioId: string, file: File, dryRun: boolean) => {
    const form = new FormData();
    form.append('file', file);
    form.append('dryRun', dryRun ? 'true' : 'false');
    return requestForm<SimioImportResponse>(
      `/api/cases/${encodeURIComponent(caseId)}/scenarios/${encodeURIComponent(scenarioId)}/import/simio`,
      form,
    );
  },
};

export type { EvaluationPayload };
