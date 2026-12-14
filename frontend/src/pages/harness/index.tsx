import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button, Empty, Message, Progress, Select, Space, Table, Tabs, Tag, Tooltip, Typography,
} from '@arco-design/web-react';
import {
  IconCheckCircle, IconClockCircle, IconCloseCircle, IconExclamationCircle,
  IconPlayArrow, IconRefresh, IconStop, IconThunderbolt,
} from '@arco-design/web-react/icon';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';
import styles from './index.module.less';

type Project = { id: number; name: string };
type Env = { id: number; name: string };
type CaseRow = { id: number; name: string };
type NodeRow = {
  node_id: string; order: number; action: string; description: string;
  status: string; error?: string; duration?: number; evidence?: string[];
};
type Approval = {
  run_id: string; node_id: string; order: number; action: string;
  description: string; status: string; comment?: string;
  case_name?: string; project_id?: number;
};
type RunRow = {
  run_id: string; case_id: number; case_name: string; project_id: number;
  status: string; error?: string; cursor: number; steps_done: number;
  steps_total: number; created_at: string; approval?: Approval | null;
};
type TraceEvent = { type: string; ts: string; [key: string]: unknown };
type ToolRow = { name: string; description: string; category: string; mutates: boolean };

const RUNNING = ['RUNNING', 'STOPPING'];
const WAITING = ['WAITING_APPROVAL'];
const DONE = ['FINISHED', 'FAILED', 'STOPPED'];

const statusColor: Record<string, string> = {
  FINISHED: '#00b42a', FAILED: '#f53f3f', STOPPED: '#ff7d00', RUNNING: '#165dff',
  WAITING_APPROVAL: '#ffb400', PENDING: '#86909c', STOPPING: '#ff7d00',
};
const statusLabel: Record<string, string> = {
  FINISHED: '已完成', FAILED: '失败', STOPPED: '已停止', RUNNING: '运行中',
  WAITING_APPROVAL: '待审批', PENDING: '等待', STOPPING: '停止中',
};

const eventColor: Record<string, string> = {
  run_started: '#165dff', run_finished: '#00b42a', run_failed: '#f53f3f',
  run_stopped: '#ff7d00', step_start: '#4080ff', step_end: '#00b42a',
  step_failed: '#f53f3f', tool_call: '#722ed1', observation: '#13c2c2',
  approval_required: '#ffb400', approval_granted: '#00b42a',
  approval_rejected: '#f53f3f', heal: '#ff7d00', warning: '#ff7d00',
  replay_goto: '#86909c', resume_from: '#165dff',
};

const eventLabel: Record<string, string> = {
  run_started: 'RUN START', run_finished: 'RUN FINISH', run_failed: 'RUN FAIL',
  run_stopped: 'RUN STOP', step_start: 'STEP START', step_end: 'STEP END',
  step_failed: 'STEP FAIL', tool_call: 'TOOL CALL', observation: 'OBSERVE',
  approval_required: 'APPROVAL', approval_granted: 'APPROVED',
  approval_rejected: 'REJECTED', heal: 'HEAL', warning: 'WARN',
  replay_goto: 'REPLAY', resume_from: 'RESUME',
};

function truncate(s: string, n = 160) {
  return s.length > n ? `${s.slice(0, n)}…` : s;
}

function eventText(e: TraceEvent): string {
  const order = e.order as number | undefined;
  switch (e.type) {
    case 'run_started':
      return `运行开始 · 共 ${e.steps_total ?? '-'} 步${e.resume ? '（恢复）' : ''}`;
    case 'run_finished':
      return `运行完成 · 已完成 ${e.steps_done ?? '-'} 步`;
    case 'run_failed':
      return `运行失败：${e.error ?? ''}`;
    case 'run_stopped':
      return `运行停止：${e.reason ?? ''}`;
    case 'step_start':
      return `步骤 #${order} ${e.action ?? ''} · ${e.description ?? ''}`;
    case 'step_end':
      return `步骤 #${order} 完成 · 耗时 ${e.duration ?? '-'}s`;
    case 'step_failed':
      return `步骤 #${order} 失败：${e.error ?? ''}`;
    case 'tool_call':
      return `工具 ${e.action ?? ''} 第 ${e.attempt ?? 1} 次 · ${e.ok ? '成功' : `失败：${e.error ?? ''}`}`;
    case 'observation':
      return `观察：${e.kind ?? ''}${e.url ? ` · ${e.url}` : ''}`;
    case 'approval_required':
      return `步骤 #${order} ${e.action ?? ''} 需要人工审批`;
    case 'approval_granted':
      return `审批通过${e.comment ? `：${e.comment}` : ''}`;
    case 'approval_rejected':
      return `审批拒绝${e.comment ? `：${e.comment}` : ''}`;
    case 'heal':
      return `自愈${e.healed ? '成功' : '尝试'} · 元素 ${e.element_id ?? '-'} → ${e.source ?? '-'}`;
    case 'replay_goto':
      return `回放跳转 · ${e.ok ? '成功' : `失败：${e.error ?? ''}`}`;
    case 'warning':
      return `警告：${e.message ?? ''}`;
    default:
      return JSON.stringify(Object.fromEntries(
        Object.entries(e).filter(([k]) => !['type', 'ts', 'run_id'].includes(k)),
      ));
  }
}

function timeOf(ts: string) {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString('zh-CN', { hour12: false });
}

function RunItem({ run, active, onClick }: { run: RunRow; active: boolean; onClick: () => void }) {
  const pct = run.steps_total ? Math.round((run.steps_done / run.steps_total) * 100) : 0;
  return (
    <div
      className={`${styles.runItem} ${active ? styles.runItemActive : ''}`}
      onClick={onClick}
    >
      <span className={styles.statusBar} style={{ background: statusColor[run.status] || '#c9cdd4' }} />
      <div className={styles.runTop}>
        <span className={styles.runName}>{run.case_name}</span>
        <Tag color={run.status === 'FINISHED' ? 'green' : run.status === 'FAILED' ? 'red'
          : run.status === 'RUNNING' ? 'arcoblue' : run.status === 'WAITING_APPROVAL' ? 'gold' : 'gray'}>
          {statusLabel[run.status] || run.status}
        </Tag>
      </div>
      <div className={styles.progressRow}>
        <Progress
          percent={pct} size="small" showText={false}
          color={statusColor[run.status] || '#165dff'}
        />
      </div>
      <div className={styles.runMeta}>
        <span>{run.run_id.slice(0, 8)} · {run.steps_done}/{run.steps_total}</span>
        <span>{timeOf(run.created_at)}</span>
      </div>
    </div>
  );
}

function TraceList({ events }: { events: TraceEvent[] }) {
  if (!events.length) {
    return <div className={styles.emptyTrace}>暂无 Trace。运行开始后这里会实时显示步骤、工具调用与观察结果。</div>;
  }
  return (
    <div className={styles.trace}>
      {events.map((e, i) => (
        <div className={styles.traceItem} key={`${e.type}-${i}`}>
          <span className={styles.traceDot} style={{ background: eventColor[e.type] || '#94b4ff' }} />
          <div className={styles.traceTop}>
            <span className={styles.traceType}>{eventLabel[e.type] || e.type}</span>
            <span className={styles.traceTime}>{timeOf(e.ts)}</span>
          </div>
          <div className={styles.traceText}>{eventText(e)}</div>
          {(e.data || e.evidence) && (
            <details className={styles.traceDetails}>
              <summary className={styles.traceSummary}>payload</summary>
              <div className={styles.traceData}>
                {e.data ? JSON.stringify(e.data, null, 2) : ''}
                {e.evidence ? `\n${JSON.stringify(e.evidence)}` : ''}
              </div>
            </details>
          )}
        </div>
      ))}
    </div>
  );
}

export default function HarnessPage() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>();
  const [envs, setEnvs] = useState<Env[]>([]);
  const [environmentId, setEnvironmentId] = useState<number | undefined>();
  const [cases, setCases] = useState<CaseRow[]>([]);
  const [caseId, setCaseId] = useState<number | undefined>();
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [tools, setTools] = useState<ToolRow[]>([]);
  const [statusFilter, setStatusFilter] = useState<'all' | 'running' | 'waiting' | 'done'>('all');
  const [detail, setDetail] = useState<RunRow | null>(null);
  const [nodes, setNodes] = useState<NodeRow[]>([]);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    apiGet<{ items: Project[] } | Project[]>('/api/projects/?size=200')
      .then((r) => {
        const list = Array.isArray(r) ? r : (r.items || []);
        setProjects(list);
        const saved = Number(localStorage.getItem('harness.projectId') || 0);
        const preferred = globalProjectId || saved;
        setProjectId(list.some((p) => p.id === preferred) ? preferred : list[0]?.id);
      })
      .catch(() => setProjects([]));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('harness.projectId', String(projectId));
    apiGet<Env[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvs(list || []);
      setEnvironmentId((cur) => cur || list?.[0]?.id);
    }).catch(() => setEnvs([]));
    apiGet<{ items: CaseRow[] }>(`/api/testcases/project/${projectId}/testcases?page=1&size=200&case_kind=ui`)
      .then((r) => {
        const items = r.items || [];
        setCases(items);
        setCaseId((cur) => (items.some((c) => c.id === cur) ? cur : items[0]?.id));
      })
      .catch(() => setCases([]));
  }, [projectId]);

  const loadRuns = useCallback(async () => {
    if (!projectId) return;
    try {
      const r = await apiGet<{ items: RunRow[] }>(`/api/harness/runs?project_id=${projectId}`);
      setRuns(r.items || []);
    } catch { setRuns([]); }
  }, [projectId]);

  const loadApprovals = useCallback(async () => {
    try {
      const r = await apiGet<{ items: Approval[] }>('/api/harness/approvals');
      setApprovals(r.items || []);
    } catch { setApprovals([]); }
  }, []);

  useEffect(() => { loadRuns(); loadApprovals(); }, [loadRuns, loadApprovals]);

  useEffect(() => {
    apiGet<{ items: ToolRow[] }>('/api/harness/tools')
      .then((r) => setTools(r.items || []))
      .catch(() => setTools([]));
  }, []);

  useEffect(() => {
    const timer = setInterval(() => { loadRuns(); loadApprovals(); }, 3000);
    return () => clearInterval(timer);
  }, [loadRuns, loadApprovals]);

  const loadDetail = useCallback(async (runId: string, silent = false) => {
    try {
      const d = await apiGet<RunRow & { nodes: NodeRow[] }>(`/api/harness/runs/${runId}`);
      setDetail(d);
      setNodes(d.nodes || []);
      const t = await apiGet<{ events: TraceEvent[] }>(`/api/harness/runs/${runId}/trace?limit=200`);
      setTrace(t.events || []);
    } catch {
      if (!silent) Message.error('加载运行详情失败');
    }
  }, []);

  useEffect(() => {
    if (!runs.length) { setDetail(null); setNodes([]); setTrace([]); return; }
    setDetail((cur) => {
      const next = cur ? runs.find((r) => r.run_id === cur.run_id) : undefined;
      return next || runs[0];
    });
  }, [runs]);

  useEffect(() => {
    if (detail?.run_id) loadDetail(detail.run_id, true);
  }, [detail?.run_id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!detail?.run_id) return;
    const timer = setInterval(() => {
      if (runs.some((r) => r.run_id === detail.run_id && RUNNING.includes(r.status))
        || WAITING.includes(detail.status)) {
        loadDetail(detail.run_id, true);
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [detail?.run_id, detail?.status, runs, loadDetail]);

  const startRun = async () => {
    if (!caseId) { Message.warning('请先选择 UI 用例'); return; }
    setStarting(true);
    try {
      await apiPost('/api/harness/runs', { case_id: caseId, environment_id: environmentId });
      Message.success('已启动 Harness 运行');
      await loadRuns();
    } catch {
      Message.error('启动失败，请确认 Harness 已启用');
    } finally {
      setStarting(false);
    }
  };

  const decide = async (runId: string, approved: boolean) => {
    try {
      await apiPost(`/api/harness/runs/${runId}/approve`, {
        approved, comment: approved ? '前端批准' : '前端拒绝',
      });
      Message.success(approved ? '已批准' : '已拒绝');
      await Promise.all([loadRuns(), loadApprovals()]);
      if (detail?.run_id) await loadDetail(detail.run_id, true);
    } catch { Message.error('审批失败'); }
  };

  const runAction = async (runId: string, action: 'stop' | 'resume') => {
    try {
      await apiPost(`/api/harness/runs/${runId}/${action}`, {});
      Message.success(action === 'stop' ? '已请求停止' : '已恢复');
      await loadRuns();
    } catch { Message.error(action === 'stop' ? '停止失败' : '恢复失败'); }
  };

  const filteredRuns = useMemo(() => runs.filter((r) => {
    if (statusFilter === 'running') return RUNNING.includes(r.status);
    if (statusFilter === 'waiting') return WAITING.includes(r.status);
    if (statusFilter === 'done') return DONE.includes(r.status);
    return true;
  }), [runs, statusFilter]);

  const runningCount = runs.filter((r) => RUNNING.includes(r.status)).length;
  const waitingCount = approvals.length;
  const finished = runs.filter((r) => DONE.includes(r.status));
  const passed = finished.filter((r) => r.status === 'FINISHED').length;
  const successRate = finished.length ? `${Math.round((passed / finished.length) * 100)}%` : '—';
  const projectName = projects.find((p) => p.id === projectId)?.name || '未选择项目';

  const nodeColumns = [
    { title: '#', dataIndex: 'order', width: 50 },
    { title: '动作', dataIndex: 'action', width: 110 },
    { title: '说明', dataIndex: 'description', ellipsis: true },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (
        <Tag color={v === 'DONE' ? 'green' : v === 'FAILED' ? 'red' : v === 'SKIPPED' ? 'orange' : 'gray'}>{v}</Tag>
      ),
    },
    { title: '耗时(s)', dataIndex: 'duration', width: 80 },
    { title: '错误', dataIndex: 'error', ellipsis: true },
  ];

  return (
    <div className={styles.page}>
      <div className={styles.hero}>
        <div className={styles.heroGrid} />
        <div className={styles.heroLeft}>
          <div className={styles.heroKicker}>AGENT EXECUTION HARNESS</div>
          <h2 className={styles.heroTitle}>Harness 执行内核</h2>
          <div className={styles.heroSub}>
            受控的智能体执行循环：步骤图 → 工具调用 → 结果校验 → 审批闸门 → Trace 落盘。
            每一步可观测、可审批、可恢复、可回放。
          </div>
        </div>
        <div className={styles.heroRight}>
          <div className={styles.engineBadge}>
            <span className={styles.pulse} /> ENGINE READY
          </div>
          <div className={styles.badgeRow}>
            <span className={styles.miniBadge}>{tools.length || 12} TOOLS</span>
            <span className={styles.miniBadge}>APPROVAL · ON</span>
            <span className={styles.miniBadge}>TRACE · JSONL</span>
            <span className={styles.miniBadge}>CHECKPOINT · ON</span>
          </div>
        </div>
      </div>

      <div className={styles.kpis}>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}><IconPlayArrow /> 运行中</div>
          <div className={styles.kpiValue} style={{ color: runningCount ? '#165dff' : undefined }}>{runningCount}</div>
          <div className={styles.kpiHint}>当前项目活跃执行</div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}><IconExclamationCircle /> 待审批</div>
          <div className={styles.kpiValue} style={{ color: waitingCount ? '#ffb400' : undefined }}>{waitingCount}</div>
          <div className={styles.kpiHint}>需要人工确认的步骤</div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}><IconCheckCircle /> 已完成</div>
          <div className={styles.kpiValue}>{finished.length}</div>
          <div className={styles.kpiHint}>成功 {passed} · 失败 {finished.length - passed}</div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}><IconThunderbolt /> 成功率</div>
          <div className={styles.kpiValue}>{successRate}</div>
          <div className={styles.kpiHint}>最近 {finished.length} 次运行</div>
        </div>
      </div>

      <div className={styles.launcher}>
        <span className={styles.projectPill}>◆ {projectName}</span>
        <span className={styles.launcherLabel}>环境</span>
        <Select
          style={{ width: 180 }} value={environmentId} placeholder="选择环境"
          options={envs.map((e) => ({ label: e.name, value: e.id }))}
          onChange={(v) => setEnvironmentId(v as number)}
        />
        <span className={styles.launcherLabel}>UI 用例</span>
        <Select
          style={{ width: 300 }} value={caseId} showSearch placeholder="选择 UI 用例"
          options={cases.map((c) => ({ label: c.name, value: c.id }))}
          onChange={(v) => setCaseId(v as number)}
        />
        <Button
          className={styles.launchBtn} type="primary" loading={starting}
          icon={<IconPlayArrow />} onClick={startRun}
        >
          启动 Harness
        </Button>
        <Button icon={<IconRefresh />} onClick={() => { loadRuns(); loadApprovals(); }}>刷新</Button>
      </div>

      {approvals.length > 0 && (
        <div className={styles.approvalBar}>
          <IconExclamationCircle style={{ color: '#ff7f00', fontSize: 16 }} />
          <b>有 {approvals.length} 个步骤等待审批</b>
          <span style={{ color: '#86909c', fontSize: 12 }}>
            {approvals[0].case_name || approvals[0].run_id.slice(0, 8)} · #{approvals[0].order} {approvals[0].action}
            {approvals[0].description ? ` · ${approvals[0].description}` : ''}
          </span>
          <Button size="mini" type="primary" onClick={() => decide(approvals[0].run_id, true)}>批准</Button>
          <Button size="mini" status="danger" onClick={() => decide(approvals[0].run_id, false)}>拒绝</Button>
          <Button size="mini" onClick={() => loadDetail(approvals[0].run_id)}>查看运行</Button>
        </div>
      )}

      <div className={styles.main}>
        <div className={styles.queueCard}>
          <div className={styles.queueHead}>
            <span className={styles.queueTitle}>运行队列</span>
            <Tag>{runs.length}</Tag>
          </div>
          <div className={styles.chipRow}>
            {([
              ['all', '全部'], ['running', '运行中'], ['waiting', '待审批'], ['done', '已结束'],
            ] as const).map(([key, label]) => (
              <span
                key={key}
                className={`${styles.chip} ${statusFilter === key ? styles.chipActive : ''}`}
                onClick={() => setStatusFilter(key)}
              >
                {label}
              </span>
            ))}
          </div>
          <div className={styles.runList}>
            {filteredRuns.map((r) => (
              <RunItem
                key={r.run_id} run={r} active={detail?.run_id === r.run_id}
                onClick={() => loadDetail(r.run_id)}
              />
            ))}
            {!filteredRuns.length && (
              <div className={styles.emptyBox}>
                <Empty description="暂无运行记录" />
                <div style={{ fontSize: 12, marginTop: 6 }}>选择环境与用例后启动一次 Harness 运行</div>
              </div>
            )}
          </div>
        </div>

        <div className={styles.detailCard}>
          {detail ? (
            <>
              <div className={styles.detailHead}>
                <div>
                  <div className={styles.detailTitle}>
                    {detail.case_name}
                    <Tag color={detail.status === 'FINISHED' ? 'green' : detail.status === 'FAILED' ? 'red'
                      : detail.status === 'RUNNING' ? 'arcoblue' : detail.status === 'WAITING_APPROVAL' ? 'gold' : 'gray'}>
                      {statusLabel[detail.status] || detail.status}
                    </Tag>
                    {RUNNING.includes(detail.status) && <IconClockCircle style={{ color: '#165dff' }} />}
                  </div>
                  <div className={styles.detailSub}>
                    run {detail.run_id.slice(0, 8)} · 进度 {detail.cursor}/{detail.steps_total}
                    {detail.error ? ` · ${truncate(detail.error, 80)}` : ''}
                  </div>
                </div>
                <Space>
                  {RUNNING.includes(detail.status) && (
                    <Button size="small" status="warning" icon={<IconStop />}
                      onClick={() => runAction(detail.run_id, 'stop')}>停止</Button>
                  )}
                  {['FAILED', 'STOPPED'].includes(detail.status) && (
                    <Button size="small" type="primary" icon={<IconPlayArrow />}
                      onClick={() => runAction(detail.run_id, 'resume')}>恢复</Button>
                  )}
                </Space>
              </div>
              <div className={styles.detailBody}>
                {detail.approval?.status === 'pending' && (
                  <div className={styles.approvalBar}>
                    <IconExclamationCircle style={{ color: '#ff7f00' }} />
                    <span>等待审批：#{detail.approval.order} {detail.approval.action} {detail.approval.description}</span>
                    <Button size="mini" type="primary" onClick={() => decide(detail.run_id, true)}>批准</Button>
                    <Button size="mini" status="danger" onClick={() => decide(detail.run_id, false)}>拒绝</Button>
                  </div>
                )}
                <Tabs defaultActiveTab="trace">
                  <Tabs.TabPane key="trace" title={`Trace（${trace.length}）`}>
                    <TraceList events={trace} />
                  </Tabs.TabPane>
                  <Tabs.TabPane key="nodes" title={`步骤（${nodes.length}）`}>
                    <Table
                      rowKey="node_id" size="small" pagination={false} data={nodes}
                      columns={nodeColumns as never}
                      noDataElement={<Empty description="暂无步骤" />}
                    />
                  </Tabs.TabPane>
                </Tabs>
              </div>
            </>
          ) : (
            <div className={styles.emptyTrace} style={{ padding: '110px 20px' }}>
              <Empty description="从左侧选择一次运行，查看 Trace 与步骤证据" />
            </div>
          )}
        </div>
      </div>

      <div className={styles.toolsCard} style={{ marginTop: 14 }}>
        <div className={styles.toolsHead}>
          <IconThunderbolt style={{ color: '#165dff' }} />
          <b>工具能力</b>
          <span style={{ color: '#86909c', fontSize: 12 }}>
            共 {tools.length} 个受控工具 · 有副作用的动作默认进入审批闸门
          </span>
        </div>
        <div className={styles.toolsGrid}>
          {tools.map((t) => (
            <div className={styles.toolCard} key={t.name}>
              <div className={styles.toolName}>{t.name}</div>
              <div className={styles.toolDesc}>{t.description || '无描述'}</div>
              <div className={styles.toolMeta}>
                <Tag size="small">{t.category}</Tag>
                {t.mutates ? <Tag size="small" color="orange">mutates</Tag> : <Tag size="small" color="green">read-only</Tag>}
              </div>
            </div>
          ))}
          {!tools.length && <div className={styles.emptyTrace}>暂无工具信息</div>}
        </div>
      </div>
    </div>
  );
}
