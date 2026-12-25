/**
 * 后端 REST 客户端：与 web/api 的路由一一对应（阶段 2A 的 14 个接口 + 阶段 2B 的 2 个删除接口）。
 * 所有业务数值（KPI、违约、路径、工时、成本）都只从后端回执读取。
 */

import type {
  CaseDetail,
  CaseSummary,
  CloneResponse,
  ComparisonPayload,
  ContractIssue,
  DraftPreviewPayload,
  ErrorEnvelope,
  EvaluationPayload,
  FlowDeleteResponse,
  FlowElementRequest,
  FlowElementResponse,
  InputHashes,
  Layout2D,
  Receipt,
  ReceiptRow,
  SaveLayoutResponse,
  ScenarioPayload,
  StationDeleteResponse,
  StationElementRequest,
  StationElementResponse,
  ValidateResponse,
} from './types';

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

function jsonBody(payload: unknown): string {
  return JSON.stringify(payload);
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
};

export type { EvaluationPayload };
