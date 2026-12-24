import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import {
  Checkbox,
  Input,
  Message,
  Modal,
  Select,
  Table,
  Tooltip,
} from '@arco-design/web-react';
import {
  IconCheckCircle,
  IconClockCircle,
  IconExclamationCircle,
  IconPlayArrow,
  IconRefresh,
  IconRobot,
  IconSearch,
  IconStop,
  IconThunderbolt,
} from '@arco-design/web-react/icon';
import { useHarness } from '../shell/context';
import {
  AiDigest,
  EmptyState,
  HarnessBar,
  HarnessPanel,
  LoadingBlock,
} from '../shell/shared';
import {
  type BatchItem,
  type CycleItem,
  type EnvironmentItem,
  type PlanCaseItem,
  type PlanItem,
  type ReportDetail,
  type ResourcesData,
  type RunItem,
  type TestCaseItem,
  STATUS_LABEL,
  cancelCycle,
  createCycle,
  createSession,
  errorMessage,
  fetchAllCases,
  fetchEnvironments,
  fetchPlanCycles,
  fetchPlanItems,
  fetchPlans,
  fetchReport,
  fetchReports,
  fetchResources,
  fmtDuration,
  runBatch,
  startCycle,
  stopBatch,
  apiPut,
} from '../api';
import pageStyles from '../pages.module.less';
import styles from './execution.module.less';

const TERMINAL_BATCH = new Set(['passed', 'partial', 'failed', 'cancelled']);
const TERMINAL_RUN = new Set(['passed', 'failed', 'cancelled', 'skipped']);

const CONCURRENCY_OPTIONS = [1, 2, 3, 4, 6, 8].map((n) => ({ value: n, label: `${n} 并发` }));
const BROWSER_OPTIONS = [
  { value: 'chromium', label: 'Chromium' },
  { value: 'firefox', label: 'Firefox' },
  { value: 'webkit', label: 'WebKit' },
];

function statusTone(status?: string | null): string {
  switch (status) {
    case 'passed':
    case 'completed':
      return pageStyles.tagGreen;
    case 'failed':
    case 'error':
      return pageStyles.tagRed;
    case 'partial':
    case 'running':
      return pageStyles.tagBlue;
    case 'queued':
    case 'pending':
    case 'planned':
      return pageStyles.tagSlate;
    case 'cancelled':
    case 'skipped':
      return pageStyles.tagSlate;
    case 'paused':
    case 'waiting_approval':
      return pageStyles.tagAmber;
    default:
      return pageStyles.tagSlate;
  }
}

function runTone(run: RunItem): string {
  if (run.status === 'passed') return pageStyles.tagGreen;
  if (run.status === 'failed') return pageStyles.tagRed;
  if (run.status === 'running') return pageStyles.tagBlue;
  if (run.status === 'cancelled' || run.status === 'skipped') return pageStyles.tagSlate;
  return pageStyles.tagSlate;
}

function failureKindLabel(kind?: string | null): string {
  const map: Record<string, string> = {
    env: '环境',
    auth: '鉴权',
    data: '数据',
    assertion: '断言',
    locator: '定位',
    script: '脚本',
    unknown: '未知',
  };
  return kind ? map[kind] || kind : '';
}

/* ───────────────────────── 用例选择弹层 ───────────────────────── */

function CasePickerModal({
  visible,
  cases,
  initialSelected,
  onClose,
  onConfirm,
}: {
  visible: boolean;
  cases: TestCaseItem[];
  initialSelected: number[];
  onClose: () => void;
  onConfirm: (ids: number[]) => void;
}) {
  const [keyword, setKeyword] = useState('');
  const [picked, setPicked] = useState<number[]>([]);
  const [kind, setKind] = useState('all');

  useEffect(() => {
    if (visible) {
      setPicked(initialSelected);
      setKeyword('');
      setKind('all');
    }
  }, [visible, initialSelected]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return cases.filter((c) => {
      if (kind !== 'all' && c.case_kind !== kind) return false;
      if (!kw) return true;
      return `${c.id} ${c.name} ${c.tags || ''} ${c.description || ''}`.toLowerCase().includes(kw);
    });
  }, [cases, keyword, kind]);

  const toggle = (id: number) => setPicked((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  const allChecked = filtered.length > 0 && filtered.every((c) => picked.includes(c.id));

  return (
    <Modal
      visible={visible}
      title={`选择用例（已选 ${picked.length} 条）`}
      onCancel={onClose}
      onOk={() => onConfirm(picked)}
      okText={`确定选择（${picked.length}）`}
      cancelText="取消"
      unmountOnExit
      style={{ width: 680 }}
    >
      <div className={styles.pickerBar}>
        <Input
          prefix={<IconSearch />}
          allowClear
          value={keyword}
          onChange={setKeyword}
          placeholder="搜索用例名称、编号、标签…"
          style={{ width: 260 }}
        />
        <Select
          value={kind}
          onChange={(v) => setKind(String(v))}
          style={{ width: 130 }}
          options={[
            { value: 'all', label: '全部类型' },
            { value: 'functional', label: '功能用例' },
            { value: 'ui', label: 'UI 用例' },
            { value: 'api', label: '接口用例' },
          ]}
        />
        <button
          type="button"
          className={pageStyles.actionBtn}
          onClick={() => {
            if (allChecked) setPicked((prev) => prev.filter((id) => !filtered.some((c) => c.id === id)));
            else setPicked((prev) => Array.from(new Set([...prev, ...filtered.map((c) => c.id)])));
          }}
        >
          {allChecked ? '取消当前筛选' : '全选当前筛选'}
        </button>
        <div className={pageStyles.toolbarSpacer} />
        <span className={pageStyles.muted}>共 {filtered.length} 条</span>
      </div>
      <div className={styles.pickerList}>
        {filtered.length === 0 ? (
          <EmptyState icon="🔍" title="没有匹配的用例" desc="换个关键词或类型再试。" />
        ) : (
          filtered.map((c) => (
            <label key={c.id} className={`${styles.pickerRow} ${picked.includes(c.id) ? styles.pickerRowOn : ''}`}>
              <Checkbox checked={picked.includes(c.id)} onChange={() => toggle(c.id)} />
              <span className={styles.pickerId}>#{c.id}</span>
              <span className={styles.pickerName}>{c.name}</span>
              <span className={`${pageStyles.tag} ${c.case_kind === 'api' ? pageStyles.tagBlue : c.case_kind === 'ui' ? pageStyles.tagViolet : pageStyles.tagGreen}`}>
                {c.case_kind === 'api' ? '接口' : c.case_kind === 'ui' ? 'UI' : '功能'}
              </span>
            </label>
          ))
        )}
      </div>
    </Modal>
  );
}

/* ───────────────────────── 主页面 ───────────────────────── */

export default function ExecutionPage() {
  const { projectId, navigate, refreshOverview } = useHarness();
  const location = useLocation();

  const [resources, setResources] = useState<ResourcesData | null>(null);
  const [envs, setEnvs] = useState<EnvironmentItem[]>([]);
  const [envId, setEnvId] = useState<number | null>(null);
  const [concurrency, setConcurrency] = useState(2);
  const [browser, setBrowser] = useState('chromium');
  const [stopOnError, setStopOnError] = useState(false);

  const [allCases, setAllCases] = useState<TestCaseItem[]>([]);
  const [selectedCases, setSelectedCases] = useState<TestCaseItem[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);

  const [plans, setPlans] = useState<PlanItem[]>([]);
  const [activePlanId, setActivePlanId] = useState<number | null>(null);
  const [planItems, setPlanItems] = useState<PlanCaseItem[]>([]);
  const [cycles, setCycles] = useState<CycleItem[]>([]);
  const [planLoading, setPlanLoading] = useState(false);

  const [reports, setReports] = useState<BatchItem[]>([]);
  const [activeBatchId, setActiveBatchId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ReportDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [digestKey, setDigestKey] = useState(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());

  const queryApplied = useRef(false);
  const pollTimer = useRef<number | null>(null);

  const loadBase = useCallback(async () => {
    if (!projectId) {
      setPlans([]);
      setReports([]);
      setResources(null);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const [res, envList, caseList, planRes, reportRes] = await Promise.all([
        fetchResources(projectId).catch(() => null),
        fetchEnvironments(projectId).catch(() => [] as EnvironmentItem[]),
        fetchAllCases(projectId).catch(() => [] as TestCaseItem[]),
        fetchPlans(projectId).catch(() => ({ items: [] as PlanItem[] })),
        fetchReports({ project_id: projectId, page: 1, size: 8 }).catch(() => ({ total: 0, page: 1, size: 8, items: [] as BatchItem[] })),
      ]);
      if (res?.data) setResources(res.data);
      setEnvs(envList);
      setAllCases(caseList);
      setPlans(planRes.items || []);
      setReports(reportRes.items || []);
      setEnvId((prev) => {
        if (prev != null) return prev;
        const def = envList.find((e) => e.is_default) || envList[0];
        return def ? def.id : null;
      });
      setActivePlanId((prev) => {
        if (prev != null && (planRes.items || []).some((p) => p.id === prev)) return prev;
        const active = (planRes.items || []).find((p) => p.status === 'active') || (planRes.items || [])[0];
        return active ? active.id : null;
      });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    setSelectedCases([]);
    setActiveBatchId(null);
    setDetail(null);
    setActivePlanId(null);
    setPlanItems([]);
    setCycles([]);
    queryApplied.current = false;
    loadBase();
  }, [loadBase]);

  /* 轻量轮询资源与最近批次 */
  useEffect(() => {
    if (!projectId) return undefined;
    const t = window.setInterval(() => {
      fetchResources(projectId)
        .then((r) => {
          if (r?.data) setResources(r.data);
        })
        .catch(() => {});
      fetchReports({ project_id: projectId, page: 1, size: 8 })
        .then((r) => setReports(r.items || []))
        .catch(() => {});
    }, 8000);
    return () => window.clearInterval(t);
  }, [projectId]);

  /* 处理 ?cases=1,2,3 与 ?batch= */
  useEffect(() => {
    if (!projectId || queryApplied.current || loading) return;
    const q = new URLSearchParams(location.search);
    const cs = q.get('cases');
    const bid = q.get('batch');
    let applied = false;
    if (cs) {
      const ids = cs
        .split(',')
        .map((x) => Number(x.trim()))
        .filter((n) => Number.isFinite(n) && n > 0);
      if (ids.length) {
        const found = allCases.filter((c) => ids.includes(c.id));
        if (found.length) {
          setSelectedCases(found);
          applied = true;
        }
      }
    }
    if (bid && /^\d+$/.test(bid)) {
      setActiveBatchId(Number(bid));
      applied = true;
    }
    if (applied) queryApplied.current = true;
  }, [projectId, loading, allCases, location.search]);

  /* 加载选中计划详情 */
  useEffect(() => {
    if (!activePlanId) {
      setPlanItems([]);
      setCycles([]);
      return undefined;
    }
    let cancelled = false;
    setPlanLoading(true);
    Promise.all([fetchPlanItems(activePlanId).catch(() => ({ items: [] as PlanCaseItem[] })), fetchPlanCycles(activePlanId).catch(() => ({ items: [] as CycleItem[] }))])
      .then(([pi, cy]) => {
        if (cancelled) return;
        setPlanItems(pi.items || []);
        setCycles(cy.items || []);
      })
      .finally(() => {
        if (!cancelled) setPlanLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activePlanId, projectId]);

  /* 轮询活动批次 */
  const loadDetail = useCallback(async (id: number, silent = false) => {
    if (!silent) setDetailLoading(true);
    try {
      const d = await fetchReport(id);
      setDetail(d);
      if (d.status && TERMINAL_BATCH.has(d.status)) {
        // 终态：刷新资源/最近批次/计划轮次
        if (projectId) {
          fetchResources(projectId).then((r) => r?.data && setResources(r.data)).catch(() => {});
          fetchReports({ project_id: projectId, page: 1, size: 8 }).then((r) => setReports(r.items || [])).catch(() => {});
          if (activePlanId) {
            fetchPlanCycles(activePlanId).then((r) => setCycles(r.items || [])).catch(() => {});
            fetchPlanItems(activePlanId).then((r) => setPlanItems(r.items || [])).catch(() => {});
          }
        }
        refreshOverview();
        setDigestKey((k) => k + 1);
      }
    } catch (e) {
      if (!silent) Message.error(errorMessage(e));
    } finally {
      if (!silent) setDetailLoading(false);
    }
  }, [projectId, activePlanId, refreshOverview]);

  useEffect(() => {
    if (!activeBatchId) return undefined;
    loadDetail(activeBatchId);
    pollTimer.current = window.setInterval(() => {
      setNow(Date.now());
      loadDetail(activeBatchId, true);
    }, 1800);
    return () => {
      if (pollTimer.current) window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    };
  }, [activeBatchId, loadDetail]);

  const plan = useMemo(() => plans.find((p) => p.id === activePlanId) || null, [plans, activePlanId]);

  const selectedIds = useMemo(() => selectedCases.map((c) => c.id), [selectedCases]);

  const addCases = (ids: number[]) => {
    const found = allCases.filter((c) => ids.includes(c.id));
    setSelectedCases(found);
    setPickerOpen(false);
  };

  const handleRun = async () => {
    if (!selectedIds.length) {
      Message.warning('请先添加要执行的用例');
      return;
    }
    setStarting(true);
    try {
      const res = await runBatch({
        case_ids: selectedIds,
        environment_id: envId,
        concurrency,
        browser,
        stop_on_error: stopOnError,
      });
      const bid = Number(res?.batch_id);
      if (Number.isFinite(bid) && bid > 0) {
        setDetail(null);
        setActiveBatchId(bid);
        Message.success(`已提交执行：批次 #${bid}（${selectedIds.length} 条）`);
      } else {
        Message.success('已提交执行');
      }
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setStarting(false);
    }
  };

  const handleStop = async () => {
    if (!activeBatchId) return;
    try {
      await stopBatch(activeBatchId);
      Message.success('已请求停止批次');
      loadDetail(activeBatchId, true);
    } catch (e) {
      Message.error(errorMessage(e));
    }
  };

  const handleRunPlan = async () => {
    if (!plan) return;
    if (plan.status === 'archived') {
      Message.warning('已归档的计划不能运行');
      return;
    }
    if (plan.status === 'completed') {
      Message.warning('计划已完成；可新建计划或直接选择用例运行');
      return;
    }
    if (!planItems.some((it) => it.case_id)) {
      Message.warning('该计划没有可执行的用例，请先在测试计划中添加用例');
      return;
    }
    setStarting(true);
    try {
      if (plan.status === 'draft') {
        await apiPut(`/api/plans/${plan.id}`, { status: 'active' });
      }
      const caseIds = planItems.filter((it) => it.case_id).map((it) => Number(it.case_id));
      const cycle = await createCycle(plan.id, { environment_id: envId, case_ids: caseIds });
      const res = await startCycle(cycle.id);
      if (res?.batch_id) {
        setDetail(null);
        setActiveBatchId(Number(res.batch_id));
      }
      Message.success(`已启动轮次「${cycle.name}」：批次 #${res?.batch_id ?? '—'}`);
      if (activePlanId) {
        fetchPlanCycles(activePlanId).then((r) => setCycles(r.items || [])).catch(() => {});
        fetchPlanItems(activePlanId).then((r) => setPlanItems(r.items || [])).catch(() => {});
      }
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setStarting(false);
    }
  };

  const handleStartCycle = async (c: CycleItem) => {
    setStarting(true);
    try {
      const res = await startCycle(c.id);
      if (res?.batch_id) {
        setDetail(null);
        setActiveBatchId(Number(res.batch_id));
      }
      Message.success(`轮次「${c.name}」已启动：批次 #${res?.batch_id ?? '—'}`);
      if (activePlanId) fetchPlanCycles(activePlanId).then((r) => setCycles(r.items || [])).catch(() => {});
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setStarting(false);
    }
  };

  const handleCancelCycle = async (c: CycleItem) => {
    try {
      await cancelCycle(c.id);
      Message.success(`已取消轮次「${c.name}」`);
      if (activePlanId) fetchPlanCycles(activePlanId).then((r) => setCycles(r.items || [])).catch(() => {});
      if (c.batch_id) loadDetail(Number(c.batch_id), true);
    } catch (e) {
      Message.error(errorMessage(e));
    }
  };

  const askHarness = async (goal: string, context?: Record<string, any>) => {
    if (!projectId) {
      Message.warning('请先选择项目');
      return;
    }
    setBusy(true);
    try {
      const s = await createSession({
        goal,
        project_id: projectId,
        surface: 'execution',
        context: { project_id: projectId, ...(context || {}) },
        auto_start: true,
      });
      setSessionId(s.id);
      Message.success('已交给 Harness，正在自主执行…');
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const handleChanged = useCallback(() => {
    loadBase();
    refreshOverview();
    setDigestKey((k) => k + 1);
  }, [loadBase, refreshOverview]);

  /* 批次摘要 */
  const summary = detail?.failure_summary || {};
  const runs: RunItem[] = detail?.runs || [];
  const total = Number(detail?.total_cases ?? summary.total ?? runs.length ?? 0);
  const passed = Number(detail?.passed ?? summary.passed ?? runs.filter((r) => r.status === 'passed').length);
  const failed = Number(detail?.failed ?? summary.failed ?? runs.filter((r) => r.status === 'failed').length);
  const done = runs.filter((r) => TERMINAL_RUN.has(String(r.status || ''))).length;
  const progressPct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
  const active = activeBatchId != null && detail?.status && !TERMINAL_BATCH.has(detail.status);

  const runColumns: any[] = [
    {
      title: '用例',
      dataIndex: 'case_name',
      render: (_: any, r: RunItem) => (
        <div className={styles.runCase}>
          <span className={styles.runCaseName}>{r.case_name || `用例 #${r.case_id ?? '—'}`}</span>
          {r.case_id ? <span className={styles.runCaseId}>#{r.case_id}</span> : null}
        </div>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 92,
      render: (_: any, r: RunItem) => (
        <span className={`${pageStyles.tag} ${runTone(r)}`}>{STATUS_LABEL[String(r.status || '')] || r.status || '—'}</span>
      ),
    },
    {
      title: '耗时',
      width: 80,
      render: (_: any, r: RunItem) => <span className={pageStyles.mono}>{fmtDuration(r.started_at, r.finished_at, r.duration_ms)}</span>,
    },
    {
      title: '失败原因',
      render: (_: any, r: RunItem) => {
        if (r.status !== 'failed' && !r.failure_reason) return <span className={pageStyles.muted}>—</span>;
        return (
          <div className={styles.failCell}>
            {r.failure_kind ? <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>{failureKindLabel(r.failure_kind)}</span> : null}
            <span className={styles.failText} title={r.failure_reason || ''}>
              {r.failure_reason || '—'}
            </span>
          </div>
        );
      },
    },
    {
      title: '执行者',
      width: 96,
      render: (_: any, r: RunItem) => <span className={pageStyles.mono}>{r.worker_label || '—'}</span>,
    },
  ];

  const recentColumns: any[] = [
    {
      title: '批次',
      render: (_: any, b: BatchItem) => (
        <div className={styles.batchCell}>
          <span className={styles.batchId}>#{b.id ?? b.batch_id}</span>
          <span className={styles.batchName}>{b.name || '未命名批次'}</span>
        </div>
      ),
    },
    {
      title: '状态',
      width: 88,
      render: (_: any, b: BatchItem) => (
        <span className={`${pageStyles.tag} ${statusTone(b.status)}`}>{STATUS_LABEL[b.status] || b.status}</span>
      ),
    },
    {
      title: '通过 / 失败',
      width: 92,
      render: (_: any, b: BatchItem) => (
        <span className={pageStyles.mono}>
          <span className={styles.passNum}>{b.passed ?? 0}</span> / <span className={styles.failNum}>{b.failed ?? 0}</span>
        </span>
      ),
    },
    {
      title: '时间',
      width: 130,
      render: (_: any, b: BatchItem) => (
        <span className={pageStyles.muted}>{b.created_at ? String(b.created_at).replace('T', ' ').slice(5, 16) : '—'}</span>
      ),
    },
    {
      title: '操作',
      width: 130,
      render: (_: any, b: BatchItem) => (
        <div className={styles.rowActions}>
          <button
            type="button"
            className={pageStyles.actionBtn}
            onClick={() => {
              setDetail(null);
              setActiveBatchId(Number(b.id ?? b.batch_id));
            }}
          >
            查看
          </button>
          <button
            type="button"
            className={pageStyles.actionBtn}
            onClick={() => navigate(`/harness/reports?batch=${b.id ?? b.batch_id}`)}
          >
            报告
          </button>
        </div>
      ),
    },
  ];

  return (
    <div className={pageStyles.page}>
      <div className={pageStyles.inner}>
        <div className={pageStyles.pageHead}>
          <div>
            <div className={pageStyles.eyebrow}>EXECUTION</div>
            <h1 className={pageStyles.title}>执行中心</h1>
            <p className={pageStyles.sub}>
              选好环境与用例、控制并发，提交后实时看每条用例的进度；失败批次可交给 Harness 诊断。
            </p>
          </div>
          <div className={pageStyles.headActions}>
            <button type="button" className={pageStyles.actionBtn} onClick={() => loadBase()} disabled={loading}>
              <IconRefresh className={loading ? styles.spinning : ''} /> 刷新
            </button>
          </div>
        </div>

        <AiDigest surface="execution" refreshKey={digestKey} />

        <div className={styles.resRow}>
          {[
            { label: '在线执行节点', value: resources?.workers_online ?? '—', sub: `共 ${resources?.workers_total ?? '—'} 个`, tone: 'blue' },
            { label: '浏览器占用', value: `${resources?.browsers_busy ?? '—'} / ${resources?.browsers_total ?? '—'}`, sub: 'busy / total', tone: 'violet' },
            { label: '队列运行 / 排队', value: `${resources?.queue_running ?? '—'} / ${resources?.queue_queued ?? '—'}`, sub: 'running / queued', tone: 'amber' },
            { label: '在线 Agent', value: resources?.online_agents ?? '—', sub: `本地浏览器 ${resources?.local_browsers ?? '—'}`, tone: 'green' },
          ].map((c) => (
            <div key={c.label} className={styles.resCard}>
              <span className={styles.resLabel}>{c.label}</span>
              <span className={`${styles.resValue} ${styles[`res_${c.tone}`] || ''}`}>{c.value}</span>
              <span className={styles.resSub}>{c.sub}</span>
            </div>
          ))}
        </div>

        <div className={pageStyles.card}>
          <HarnessBar
            surface="execution"
            busy={busy}
            placeholder="描述执行相关的问题：例如「批次 #xxx 失败了，帮我诊断原因」「这批用例失败集中在登录，先分析再修复」…"
            examples={[
              { label: '诊断失败', text: '查看最近失败的批次，分析失败原因，并给出修复建议。' },
              { label: '选用例', text: '根据最近变更与失败历史，推荐一批适合回归的用例。' },
            ]}
            onRun={(text) => askHarness(text, { surface: 'execution' })}
          >
            <div className={styles.barHint}>
              <IconRobot /> Harness 可以读取批次、触发重跑或分析，但修改用例前会先请求审批。
            </div>
          </HarnessBar>
        </div>

        <div className={pageStyles.twoCol} style={{ marginTop: 14 }}>
          {/* 左：发起执行 */}
          <div className={pageStyles.card}>
            <div className={pageStyles.cardHead}>
              <div>
                <div className={pageStyles.cardTitle}>发起执行</div>
                <div className={pageStyles.cardSub}>选择用例后提交；纯接口用例会按并发数并行执行，UI 用例受浏览器池限制。</div>
              </div>
              <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`} onClick={() => setPickerOpen(true)}>
                <IconPlayArrow /> 选择用例
              </button>
            </div>

            {selectedCases.length === 0 ? (
              <div className={styles.selectedEmpty}>
                <EmptyState
                  icon="🧪"
                  title="还没有选择用例"
                  desc="从用例资产里挑几条，或点击右上角「选择用例」。"
                  action={
                    <button type="button" className={pageStyles.actionBtn} onClick={() => setPickerOpen(true)}>
                      选择用例
                    </button>
                  }
                />
              </div>
            ) : (
              <div className={styles.selectedList}>
                {selectedCases.map((c) => (
                  <span key={c.id} className={styles.selectedChip}>
                    <span className={styles.selectedId}>#{c.id}</span>
                    <span className={styles.selectedName}>{c.name}</span>
                    <button
                      type="button"
                      className={styles.chipRemove}
                      title="移除"
                      onClick={() => setSelectedCases((prev) => prev.filter((x) => x.id !== c.id))}
                    >
                      ×
                    </button>
                  </span>
                ))}
                <button type="button" className={styles.clearSel} onClick={() => setSelectedCases([])}>
                  清空
                </button>
              </div>
            )}

            <div className={styles.runOptions}>
              <label className={styles.opt}>
                <span className={styles.optLabel}>环境</span>
                <Select
                  size="small"
                  value={envId ?? undefined}
                  placeholder="默认环境"
                  allowClear
                  onChange={(v) => setEnvId(v == null ? null : Number(v))}
                  style={{ width: 150 }}
                >
                  {envs.map((e) => (
                    <Select.Option key={e.id} value={e.id}>
                      {e.name}
                    </Select.Option>
                  ))}
                </Select>
              </label>
              <label className={styles.opt}>
                <span className={styles.optLabel}>并发</span>
                <Select size="small" value={concurrency} options={CONCURRENCY_OPTIONS} onChange={(v) => setConcurrency(Number(v))} style={{ width: 105 }} />
              </label>
              <label className={styles.opt}>
                <span className={styles.optLabel}>浏览器</span>
                <Select size="small" value={browser} options={BROWSER_OPTIONS} onChange={(v) => setBrowser(String(v))} style={{ width: 115 }} />
              </label>
              <label className={styles.optCheck}>
                <Checkbox checked={stopOnError} onChange={(v) => setStopOnError(Boolean(v))} />
                <span>首条失败即停止</span>
              </label>
            </div>

            <div className={styles.runFoot}>
              <button
                type="button"
                className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary} ${styles.runBtn}`}
                disabled={starting || !selectedIds.length}
                onClick={() => void handleRun()}
              >
                <IconThunderbolt /> {starting ? '提交中…' : `开始执行（${selectedIds.length} 条）`}
              </button>
              {activeBatchId ? (
                <span className={pageStyles.muted}>当前跟踪批次 #{activeBatchId}</span>
              ) : (
                <span className={pageStyles.muted}>提交后下方会实时显示每条用例进度</span>
              )}
            </div>
          </div>

          {/* 右：测试计划与轮次 */}
          <div className={pageStyles.card}>
            <div className={pageStyles.cardHead}>
              <div>
                <div className={pageStyles.cardTitle}>测试计划与轮次</div>
                <div className={pageStyles.cardSub}>直接运行计划生成一轮；也可以对已有轮次启动、取消或重跑。</div>
              </div>
              {plans.length > 0 ? (
                <Select
                  size="small"
                  value={activePlanId ?? undefined}
                  placeholder="选择计划"
                  onChange={(v) => setActivePlanId(Number(v))}
                  style={{ width: 190 }}
                >
                  {plans.map((p) => (
                    <Select.Option key={p.id} value={p.id}>
                      {p.name}
                    </Select.Option>
                  ))}
                </Select>
              ) : null}
            </div>

            {plans.length === 0 ? (
              <EmptyState icon="🗓️" title="还没有测试计划" desc="在「测试计划」中创建计划并添加用例后，可在这里一键运行。" />
            ) : plan ? (
              <>
                <div className={styles.planMeta}>
                  <div className={styles.planMetaItem}>
                    <span className={styles.planMetaLabel}>状态</span>
                    <span className={`${pageStyles.tag} ${statusTone(plan.status)}`}>{STATUS_LABEL[plan.status] || plan.status}</span>
                  </div>
                  <div className={styles.planMetaItem}>
                    <span className={styles.planMetaLabel}>用例</span>
                    <span className={pageStyles.mono}>{planItems.length || plan.stats?.total || 0} 条</span>
                  </div>
                  <div className={styles.planMetaItem}>
                    <span className={styles.planMetaLabel}>进度</span>
                    <span className={pageStyles.mono}>{plan.stats?.progress ?? 0}%</span>
                  </div>
                  <div className={styles.planMetaItem}>
                    <span className={styles.planMetaLabel}>轮次</span>
                    <span className={pageStyles.mono}>{cycles.length}</span>
                  </div>
                  <div className={pageStyles.toolbarSpacer} />
                  <Tooltip content="按该计划的全部用例新建一轮并立即开始">
                    <button
                      type="button"
                      className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`}
                      disabled={starting || planLoading}
                      onClick={() => void handleRunPlan()}
                    >
                      <IconPlayArrow /> 运行计划
                    </button>
                  </Tooltip>
                </div>

                <div className={styles.cycleList}>
                  {cycles.length === 0 ? (
                    <div className={styles.muted}>还没有轮次；点击「运行计划」创建并启动第一轮。</div>
                  ) : (
                    cycles.map((c) => (
                      <div key={c.id} className={styles.cycleRow}>
                        <div className={styles.cycleMain}>
                          <span className={styles.cycleName}>{c.name}</span>
                          <span className={`${pageStyles.tag} ${statusTone(c.status)}`}>{STATUS_LABEL[c.status] || c.status}</span>
                          <span className={pageStyles.muted}>
                            {c.case_count ?? 0} 条 · 通过 {c.passed ?? 0} / 失败 {c.failed ?? 0}
                          </span>
                        </div>
                        <div className={styles.cycleActions}>
                          {c.status === 'planned' ? (
                            <button type="button" className={pageStyles.actionBtn} disabled={starting} onClick={() => void handleStartCycle(c)}>
                              <IconPlayArrow /> 启动
                            </button>
                          ) : null}
                          {c.status === 'running' ? (
                            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionDanger}`} onClick={() => void handleCancelCycle(c)}>
                              <IconStop /> 取消
                            </button>
                          ) : null}
                          {c.batch_id ? (
                            <>
                              <button
                                type="button"
                                className={pageStyles.actionBtn}
                                onClick={() => {
                                  setDetail(null);
                                  setActiveBatchId(Number(c.batch_id));
                                }}
                              >
                                查看批次
                              </button>
                              <button
                                type="button"
                                className={pageStyles.actionBtn}
                                onClick={() => navigate(`/harness/reports?batch=${c.batch_id}`)}
                              >
                                报告
                              </button>
                            </>
                          ) : null}
                        </div>
                      </div>
                    ))
                  )}
                </div>
                {planItems.length > 0 ? (
                  <div className={styles.planCases}>
                    {planItems.slice(0, 8).map((it) => (
                      <span key={it.id} className={styles.planCaseChip} title={it.case_name}>
                        {it.case_name}
                      </span>
                    ))}
                    {planItems.length > 8 ? <span className={pageStyles.muted}>等 {planItems.length} 条</span> : null}
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        </div>

        {/* 实时批次详情 */}
        {activeBatchId ? (
          <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
            <div className={pageStyles.cardHead}>
              <div>
                <div className={pageStyles.cardTitle}>
                  批次 #{activeBatchId}
                  {detail?.name ? <span className={styles.batchTitleName}> · {detail.name}</span> : null}
                </div>
                <div className={pageStyles.cardSub}>
                  {detail ? (
                    <span className={styles.liveLine}>
                      <span className={`${pageStyles.tag} ${statusTone(detail.status)}`}>{STATUS_LABEL[detail.status] || detail.status}</span>
                      <span>
                        已结束 {done} / {total} · 通过 {passed} · 失败 {failed}
                      </span>
                      {active ? <span className={styles.livePulse}>实时刷新中</span> : null}
                    </span>
                  ) : (
                    '正在读取批次…'
                  )}
                </div>
              </div>
              <div className={pageStyles.headActions}>
                {active ? (
                  <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionDanger}`} onClick={() => void handleStop()}>
                    <IconStop /> 停止批次
                  </button>
                ) : null}
                <button type="button" className={pageStyles.actionBtn} onClick={() => loadDetail(activeBatchId)} disabled={detailLoading}>
                  <IconRefresh className={detailLoading ? styles.spinning : ''} /> 刷新
                </button>
                <button
                  type="button"
                  className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`}
                  onClick={() => navigate(`/harness/reports?batch=${activeBatchId}`)}
                >
                  打开报告
                </button>
              </div>
            </div>

            <div className={styles.progressTrack}>
              <div className={styles.progressFill} style={{ width: `${progressPct}%` }} />
            </div>
            <div className={styles.progressMeta}>
              <span>进度 {progressPct}%</span>
              <span>并发 {detail?.parallelism ?? concurrency}</span>
              <span>分片 {detail?.shard_count ?? 1}</span>
              {detail?.started_at ? <span>开始 {String(detail.started_at).replace('T', ' ').slice(11, 19)}</span> : null}
              {detail?.finished_at ? <span>结束 {String(detail.finished_at).replace('T', ' ').slice(11, 19)}</span> : null}
            </div>

            {detailLoading && !detail ? (
              <LoadingBlock text="正在读取批次进度…" />
            ) : runs.length === 0 ? (
              <EmptyState icon="⏳" title="还没有执行记录" desc="批次可能刚提交或仍在排队；稍等几秒会自动刷新。" />
            ) : (
              <Table columns={runColumns} data={runs} rowKey={(r: RunItem) => String(r.run_id ?? r.id ?? r.case_id)} pagination={false} />
            )}

            {detail && (failed > 0 || (summary.failure_kinds && Object.keys(summary.failure_kinds).length > 0)) ? (
              <div className={styles.failSummary}>
                <div className={styles.failSummaryHead}>
                  <IconExclamationCircle /> 失败摘要
                </div>
                <div className={styles.failSummaryBody}>
                  {Object.entries(summary.failure_kinds || {}).map(([k, v]) => (
                    <span key={k} className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>
                      {failureKindLabel(k)} {String(v)}
                    </span>
                  ))}
                  {summary.real_defects != null ? (
                    <span className={`${pageStyles.tag} ${pageStyles.tagRed}`}>真实缺陷 {String(summary.real_defects)}</span>
                  ) : null}
                  {summary.retry_batch_id ? (
                    <span className={pageStyles.muted}>已自动重试：批次 #{String(summary.retry_batch_id)}</span>
                  ) : null}
                </div>
                {active ? (
                  <div className={styles.failHint}>
                    批次结束后可让 Harness 分析失败原因：
                    <button
                      type="button"
                      className={styles.linkBtn}
                      onClick={() =>
                        void askHarness(
                          `请分析批次 #${activeBatchId} 的失败原因：读取报告与失败明细，区分环境/数据/断言/脚本问题，并给出下一步建议。`,
                          { batch_id: activeBatchId },
                        )
                      }
                    >
                      让 Harness 诊断
                    </button>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* 最近批次 */}
        <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
          <div className={pageStyles.cardHead}>
            <div>
              <div className={pageStyles.cardTitle}>最近批次</div>
              <div className={pageStyles.cardSub}>最近的执行批次；点「查看」在下方看每条用例，点「报告」进入报告页。</div>
            </div>
            <button type="button" className={pageStyles.cardLink} onClick={() => navigate('/harness/reports')}>
              全部报告 →
            </button>
          </div>
          {reports.length === 0 ? (
            <EmptyState icon="📭" title="还没有执行记录" desc="在上方选择用例并开始执行后，批次会出现在这里。" />
          ) : (
            <Table columns={recentColumns} data={reports} rowKey={(b: BatchItem) => String(b.id ?? b.batch_id)} pagination={false} />
          )}
        </div>

        <div className={styles.footNote}>
          <IconClockCircle /> 批次进度每 1.8 秒自动刷新；终态后停止轮询并刷新计划轮次与概览。
        </div>
      </div>

      <CasePickerModal
        visible={pickerOpen}
        cases={allCases}
        initialSelected={selectedIds}
        onClose={() => setPickerOpen(false)}
        onConfirm={addCases}
      />
      <HarnessPanel sessionId={sessionId} onClose={() => setSessionId(null)} onChanged={handleChanged} />
    </div>
  );
}
