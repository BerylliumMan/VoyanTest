/**
 * 098 Harness 原生工作台 · API 层
 *
 * 所有页面通过这里访问后端；错误统一转成 ApiError，方便页面展示可读文案。
 */
import axios from 'axios';

export class ApiError extends Error {
  status?: number;
  detail?: any;

  constructor(message: string, status?: number, detail?: any) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function errorMessage(e: any): string {
  if (!e) return '操作失败';
  if (e instanceof ApiError) return e.message;
  const resp = e.response;
  if (resp) {
    const d = resp.data?.detail;
    if (typeof d === 'string' && d.trim()) return d;
    if (Array.isArray(d) && d.length) {
      return d.map((x: any) => (typeof x === 'string' ? x : x?.msg || JSON.stringify(x))).join('；');
    }
    if (resp.status === 401) return '登录已过期，请重新登录';
    if (resp.status === 403) return '没有权限执行该操作';
    if (resp.status === 404) return '对象不存在或无权访问';
    if (resp.status === 409) return d?.message || '状态冲突，请刷新后重试';
    if (resp.status === 422) return '提交的数据不符合要求，请检查后重试';
    if (resp.status === 503) return '服务暂不可用，请稍后重试';
    return `请求失败（${resp.status}）`;
  }
  return e.message || '网络异常，请稍后重试';
}

function wrapError(e: any): never {
  if (e instanceof ApiError) throw e;
  const status = e?.response?.status;
  const detail = e?.response?.data?.detail;
  throw new ApiError(errorMessage(e), status, detail);
}

export async function apiGet<T = any>(url: string, params?: Record<string, any>): Promise<T> {
  try {
    const r = await axios.get<T>(url, { params });
    return r.data;
  } catch (e) {
    wrapError(e);
  }
}

export async function apiPost<T = any>(url: string, data?: any, params?: Record<string, any>): Promise<T> {
  try {
    const r = await axios.post<T>(url, data ?? {}, { params });
    return r.data;
  } catch (e) {
    wrapError(e);
  }
}

export async function apiPut<T = any>(url: string, data?: any, params?: Record<string, any>): Promise<T> {
  try {
    const r = await axios.put<T>(url, data ?? {}, { params });
    return r.data;
  } catch (e) {
    wrapError(e);
  }
}

export async function apiDelete<T = any>(url: string, params?: Record<string, any>): Promise<T> {
  try {
    const r = await axios.delete<T>(url, { params });
    return r.data;
  } catch (e) {
    wrapError(e);
  }
}

/* ───────────────────────── 通用类型 ───────────────────────── */

export interface ProjectItem {
  id: number;
  name: string;
  description?: string | null;
}

export interface UserInfo {
  id: number;
  username: string;
  nickname?: string | null;
  role: string;
  status?: string;
}

export interface EnvironmentItem {
  id: number;
  name: string;
  base_url?: string | null;
  project_id?: number | null;
  is_default?: boolean;
}

export interface StepAssertion {
  type?: string;
  [key: string]: any;
}

export interface CaseStep {
  id?: number;
  step_order?: number;
  description?: string;
  assertions?: StepAssertion[];
  [key: string]: any;
}

export interface TestCaseItem {
  id: number;
  project_id: number;
  name: string;
  description?: string | null;
  case_kind: string;
  steps?: CaseStep[];
  tags?: string | null;
  priority?: string;
  project_case_number?: number;
  module_id?: number | null;
  is_init?: boolean;
  created_at?: string;
  updated_at?: string;
  [key: string]: any;
}

export interface SuiteItem {
  id: number;
  project_id: number;
  name: string;
  description?: string | null;
  case_ids?: number[];
  case_count?: number;
  created_at?: string;
  [key: string]: any;
}

export interface AssetHealth {
  project_id: number;
  total: number;
  by_kind: Record<string, number>;
  steps_total: number;
  steps_with_assertions: number;
  assertions_total: number;
  cases_without_assertions: number;
  cases_without_steps: number;
  never_run: number;
  never_run_ids?: number[];
  recently_failing: number;
  recently_failing_cases?: Array<{ case_id: number; case_name: string; failed_count: number; last_failed_at?: string | null }>;
  cases_without_assertions_list?: Array<{ case_id: number; name: string; case_kind?: string }>;
  cases_without_steps_list?: Array<{ case_id: number; name: string; case_kind?: string }>;
}

export interface BatchItem {
  id: number;
  batch_id?: number;
  name: string;
  project_id?: number | null;
  project_name?: string;
  status: string;
  total_cases?: number;
  passed?: number;
  failed?: number;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  case_kinds?: string[] | Record<string, number>;
  failure_kinds?: Record<string, number>;
  failure_summary?: Record<string, any>;
  latest_analysis?: any;
}

export interface RunItem {
  run_id?: number;
  id?: number;
  case_id?: number | null;
  case_name?: string;
  status?: string;
  failure_kind?: string | null;
  failure_reason?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  duration_ms?: number | null;
  worker_label?: string | null;
  shard_index?: number | null;
  evidence?: any;
  [key: string]: any;
}

export interface ReportDetail {
  batch_id: number;
  id: number;
  name: string;
  project_id?: number | null;
  project_name?: string;
  status: string;
  total_cases?: number;
  passed?: number;
  failed?: number;
  failure_summary?: Record<string, any>;
  failed_runs?: RunItem[];
  runs?: RunItem[];
  analysis?: any;
  share_token?: string | null;
  parallelism?: number | null;
  shard_count?: number | null;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface InsightAction {
  label: string;
  kind?: string;
  target?: string;
  tool?: string;
  reason?: string;
  args?: Record<string, any>;
}

export interface Insight {
  surface: string;
  project_id?: number | null;
  summary: string;
  highlights: string[];
  actions: InsightAction[];
  source: string;
  model?: string | null;
  generated_at?: string | null;
  stale?: boolean;
}

export interface OverviewData {
  project_id?: number | null;
  pending_approvals: number;
  pending_approval_items: Array<{
    id: number;
    session_id: string;
    tool_name: string;
    session_title?: string;
    surface?: string;
    project_id?: number | null;
    created_at?: string;
  }>;
  running_sessions: number;
  running_session_items: Array<{ id: string; title?: string; goal?: string; surface?: string; project_id?: number | null }>;
  queued_sessions: number;
  queued_session_items: Array<{ id: string; title?: string; goal?: string; surface?: string; project_id?: number | null }>;
  recent_reports: BatchItem[];
  asset_health: {
    projects?: number;
    total?: number;
    ui?: number;
    api?: number;
    functional?: number;
    no_assert?: number;
    no_steps?: number;
    recently_failing?: number;
    steps_total?: number;
    steps_with_assertions?: number;
    assertions_total?: number;
    [key: string]: any;
  };
  todo: Array<{ kind: string; label: string; target: string; project_id?: number | null; due_date?: string | null }>;
  generated_at?: string;
}

export interface ChangeItem {
  id?: number;
  project_id?: number | null;
  entity_type: string;
  entity_id: string;
  action: string;
  summary?: string;
  session_id?: string | null;
  created_at?: string;
  before?: any;
  after?: any;
  [key: string]: any;
}

export interface ProfileItem {
  id: number;
  name: string;
  display_name?: string;
  description?: string;
  is_builtin?: boolean;
  tool_allowlist?: string[] | null;
  approval_tools?: string[] | null;
  max_turns?: number;
  max_tool_calls?: number;
  timeout_s?: number;
  system_prompt?: string;
  updated_at?: string;
}

export interface SettingsOverview {
  ai: {
    configured?: boolean;
    model?: string | null;
    api_base?: string | null;
    temperature?: number | null;
    max_context_tokens?: number | null;
    enable_thinking?: boolean;
    api_key_set?: boolean;
  };
  profiles: ProfileItem[];
  tools?: Array<{ name: string; description?: string; risk?: string; [key: string]: any }>;
  workers?: {
    online?: number;
    total?: number;
    items?: Array<any>;
    [key: string]: any;
  };
  recent_changes?: ChangeItem[];
  generated_at?: string;
}

export interface ResourcesData {
  workers_online: number;
  workers_total: number;
  browsers_busy: number;
  browsers_total: number;
  queue_running: number;
  queue_queued: number;
  stale_after_s?: number;
  online_agents?: number;
  local_browsers?: number;
  [key: string]: any;
}

export interface SearchGroup {
  type: string;
  label: string;
  items: Array<{ id: any; title: string; subtitle?: string; project_id?: number | null; extra?: string }>;
}

export interface SessionItem {
  id: string;
  title?: string;
  goal?: string;
  status: string;
  profile_name?: string;
  profile_display_name?: string;
  project_id?: number | null;
  project_name?: string | null;
  model?: string | null;
  turns_used?: number;
  tool_calls_used?: number;
  created_at?: string;
  updated_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  last_error?: string | null;
}

export interface SessionEvent {
  id?: number;
  seq: number;
  type: string;
  payload?: any;
  summary?: string | null;
  created_at?: string;
}

export interface ApprovalItem {
  id: number;
  session_id: string;
  tool_name: string;
  arguments?: any;
  status?: string;
  comment?: string | null;
  created_at?: string;
  [key: string]: any;
}

export interface SessionDetail extends SessionItem {
  recent_events?: SessionEvent[];
  pending_approvals?: ApprovalItem[];
  [key: string]: any;
}

export interface ArtifactItem {
  id: number;
  kind?: string;
  name?: string;
  path?: string | null;
  meta?: any;
  created_at?: string;
}

/* ───────────────────────── 基础数据 ───────────────────────── */

export const fetchMe = () => apiGet<UserInfo>('/api/auth/me');

export const fetchProjects = async (): Promise<ProjectItem[]> => {
  const data = await apiGet<any>('/api/projects/');
  return Array.isArray(data) ? data : data?.items || [];
};

export const fetchEnvironments = async (projectId: number | null | undefined): Promise<EnvironmentItem[]> => {
  if (!projectId) return [];
  const data = await apiGet<any>(`/api/projects/${projectId}/environments`);
  return Array.isArray(data) ? data : data?.items || [];
};

/* ───────────────────────── 总览 / 洞察 / 变更 ───────────────────────── */

export const fetchOverview = (projectId?: number | null) =>
  apiGet<OverviewData>('/api/harness/overview', projectId ? { project_id: projectId } : undefined);

export const fetchInsights = (surface: string, projectId?: number | null, refresh = false) =>
  apiGet<Insight>('/api/harness/insights', {
    surface,
    ...(projectId ? { project_id: projectId } : {}),
    ...(refresh ? { refresh: true } : {}),
  });

export const fetchChanges = (params: {
  entity_type: string;
  entity_id?: string | number;
  project_id?: number | null;
  limit?: number;
}) => apiGet<{ items: ChangeItem[]; count?: number }>('/api/harness/changes', params);

/* ───────────────────────── 用例资产 ───────────────────────── */

export const fetchCases = (projectId: number, params?: { page?: number; size?: number; case_kind?: string; keyword?: string }) =>
  apiGet<{ items: TestCaseItem[]; total?: number; total_items?: number }>(`/api/testcases/project/${projectId}/testcases`, {
    page: params?.page ?? 1,
    size: params?.size ?? 50,
    ...(params?.case_kind ? { case_kind: params.case_kind } : {}),
    ...(params?.keyword ? { keyword: params.keyword } : {}),
  });

/** 拉取项目下较多用例供执行页多选（最多 5 页 × 200） */
export async function fetchAllCases(projectId: number, caseKind?: string): Promise<TestCaseItem[]> {
  const out: TestCaseItem[] = [];
  for (let page = 1; page <= 5; page += 1) {
    const data = await fetchCases(projectId, { page, size: 200, case_kind: caseKind });
    const items = data.items || [];
    out.push(...items);
    const total = data.total_items ?? data.total ?? out.length;
    if (!items.length || out.length >= total) break;
  }
  return out;
}

export const fetchCase = (id: number) => apiGet<TestCaseItem>(`/api/testcases/${id}`);

export const updateCase = (id: number, payload: Record<string, any>) => apiPut<TestCaseItem>(`/api/testcases/${id}`, payload);

export const deleteCase = (id: number) => apiDelete<any>(`/api/testcases/${id}`);

export const fetchAssetHealth = (projectId: number) =>
  apiGet<AssetHealth>('/api/harness/assets/health', { project_id: projectId });

export const runCase = (id: number, environmentId?: number | null) =>
  apiPost<any>(`/api/testcases/${id}/run`, undefined, environmentId ? { environment_id: environmentId } : undefined);

export const runBatch = (payload: {
  case_ids: number[];
  environment_id?: number | null;
  concurrency?: number;
  browser?: string;
  stop_on_error?: boolean;
  init_policy?: string;
}) => apiPost<any>('/api/testcases/batch-run', payload);

export const fetchSuites = async (projectId: number): Promise<SuiteItem[]> => {
  const data = await apiGet<any>('/api/suites', { project_id: projectId });
  return Array.isArray(data) ? data : data?.items || [];
};

/* ───────────────────────── 执行 / 报告 ───────────────────────── */

export const fetchResources = (projectId?: number | null) =>
  apiGet<{ ok: boolean; summary?: string; data: ResourcesData }>('/api/harness/execution/resources', projectId ? { project_id: projectId } : undefined);

export const fetchReports = (params: { project_id?: number | null; page?: number; size?: number; status?: string }) => {
  const { project_id, ...rest } = params;
  return apiGet<{ total: number; page: number; size: number; items: BatchItem[] }>('/api/harness/reports', {
    ...(project_id ? { project_id } : {}),
    ...rest,
  });
};

export const fetchReport = (batchId: number | string) => apiGet<ReportDetail>(`/api/harness/reports/${batchId}`);

export const analyzeReport = (batchId: number | string, refresh = false) =>
  apiPost<any>(`/api/harness/reports/${batchId}/analyze`, { refresh });

export const shareReport = (batchId: number | string) =>
  apiPost<{ ok: boolean; batch_id: number; token: string; url: string; pdf_url: string; summary?: string }>(
    `/api/harness/reports/${batchId}/share`,
    {},
  );

/* ───────────────────────── 设置 ───────────────────────── */

export const fetchSettingsOverview = (projectId?: number | null) =>
  apiGet<SettingsOverview>('/api/harness/settings/overview', projectId ? { project_id: projectId } : undefined);

export const fetchProfiles = () => apiGet<{ items: ProfileItem[] }>('/api/agent/profiles');

export const updateProfile = (id: number, payload: Record<string, any>) =>
  apiPut<{ ok: boolean; profile: ProfileItem; summary?: string }>(`/api/harness/profiles/${id}`, payload);

export const checkSettings = (projectId?: number | null, useLlm = false) =>
  apiPost<{ ok: boolean; checks: Array<{ id: string; label: string; ok: boolean; detail?: string }>; summary?: string; suggestions?: string[]; source?: string }>(
    '/api/harness/settings/check',
    { project_id: projectId ?? null, use_llm: useLlm },
  );

export const fetchAiConfig = () =>
  apiGet<{ model: string; api_key_masked: string; api_base: string; temperature: number; max_context_tokens: number; enable_thinking: boolean }>(
    '/api/config/ai',
  );

export const saveAiConfig = (payload: Record<string, any>) => apiPut<any>('/api/config/ai', payload);

export const testAiConfig = (payload: { model?: string; api_base?: string; api_key?: string } = {}) =>
  apiPost<{ success: boolean; message: string }>('/api/config/ai/test', payload);

/* ───────────────────────── 全局搜索 ───────────────────────── */

export const searchAll = (q: string) => apiGet<{ q: string; groups: SearchGroup[] }>('/api/search', { q });

/* ───────────────────────── 会话 / 审批 ───────────────────────── */

export const fetchSessions = (limit = 50) => apiGet<{ items: SessionItem[] }>('/api/agent/sessions', { limit });

export const fetchSession = (id: string) => apiGet<SessionDetail>(`/api/agent/sessions/${id}`);

export const fetchSessionEvents = (id: string, limit = 500) =>
  apiGet<{ items: SessionEvent[] }>(`/api/agent/sessions/${id}/events`, { limit });

export const createSession = (payload: {
  goal: string;
  project_id?: number | null;
  profile_name?: string;
  profile_id?: number;
  title?: string;
  surface?: string;
  context?: Record<string, any>;
  auto_start?: boolean;
}) => apiPost<SessionDetail>('/api/agent/sessions', payload);

export const controlSession = (id: string, action: 'pause' | 'resume' | 'stop') =>
  apiPost<any>(`/api/agent/sessions/${id}/${action}`, {});

export const decideApproval = (approvalId: number, approved: boolean, comment = '') =>
  apiPost<any>(`/api/agent/approvals/${approvalId}/decision`, { approved, comment });

export const listApprovals = (status = 'pending') =>
  apiGet<{ items: ApprovalItem[] }>('/api/agent/approvals', { status });

/* ───────────────────────── 路由辅助 ───────────────────────── */

/* ───────────────────────── 测试计划 / 轮次 ───────────────────────── */

export interface PlanItem {
  id: number;
  project_id: number;
  name: string;
  description?: string | null;
  status: string;
  owner_id?: number | null;
  start_date?: string | null;
  due_date?: string | null;
  stats?: { total?: number; passed?: number; failed?: number; progress?: number; [key: string]: any };
  cycle_count?: number;
  last_cycle?: { id: number; name: string; status: string } | null;
  [key: string]: any;
}

export interface PlanCaseItem {
  id: number;
  case_id?: number | null;
  case_name: string;
  case_kind?: string;
  status?: string;
  priority?: string;
  assignee_id?: number | null;
  due_date?: string | null;
  case_exists?: boolean;
  [key: string]: any;
}

export interface CycleItem {
  id: number;
  plan_id: number;
  name: string;
  status: string;
  batch_id?: number | null;
  case_count?: number;
  passed?: number;
  failed?: number;
  environment_id?: number | null;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  [key: string]: any;
}

export const fetchPlans = (projectId: number) =>
  apiGet<{ items: PlanItem[] }>('/api/plans', { project_id: projectId, include_archived: false });

export const fetchPlanItems = (planId: number) => apiGet<{ items: PlanCaseItem[] }>(`/api/plans/${planId}/items`);

export const fetchPlanCycles = (planId: number) => apiGet<{ items: CycleItem[] }>(`/api/plans/${planId}/cycles`);

export const createCycle = (planId: number, payload: { name?: string; environment_id?: number | null; case_ids?: number[] }) =>
  apiPost<CycleItem>(`/api/plans/${planId}/cycles`, payload);

export const startCycle = (cycleId: number) =>
  apiPost<{ batch_id: number; status: string; total: number }>(`/api/cycles/${cycleId}/start`);

export const cancelCycle = (cycleId: number) => apiPost<any>(`/api/cycles/${cycleId}/cancel`);

export const stopBatch = (batchId: number | string) => apiPost<any>(`/api/reports/batches/${batchId}/stop`);

export const HARNESS_ROUTES = {
  home: '/harness',
  assets: '/harness/assets',
  execution: '/harness/execution',
  reports: '/harness/reports',
  settings: '/harness/settings',
};

export const SURFACE_LABEL: Record<string, string> = {
  tasks: '工作台',
  assets: '用例资产',
  execution: '执行中心',
  reports: '执行报告',
  settings: '设置',
};

export function fmtTime(v?: string | null): string {
  if (!v) return '—';
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return String(v);
  const now = Date.now();
  const diff = now - d.getTime();
  if (diff >= 0 && diff < 60_000) return '刚刚';
  if (diff >= 0 && diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff >= 0 && diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export function fmtDuration(start?: string | null, end?: string | null, ms?: number | null): string {
  if (typeof ms === 'number' && ms >= 0) {
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
    return `${Math.floor(ms / 60_000)}m${Math.round((ms % 60_000) / 1000)}s`;
  }
  if (start && end) {
    const d = new Date(end).getTime() - new Date(start).getTime();
    if (d >= 0) return fmtDuration(null, null, d);
  }
  return '—';
}

export const STATUS_LABEL: Record<string, string> = {
  running: '运行中',
  queued: '排队中',
  pending: '等待中',
  passed: '通过',
  failed: '失败',
  error: '错误',
  partial: '部分通过',
  cancelled: '已取消',
  skipped: '已跳过',
  planned: '待开始',
  completed: '已完成',
  waiting_approval: '待审批',
  paused: '已暂停',
};
