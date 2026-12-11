import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button, Card, Drawer, Empty, Message, Select, Space, Table, Tabs, Tag, Typography,
} from '@arco-design/web-react';
import { IconPlayArrow, IconRefresh, IconStop } from '@arco-design/web-react/icon';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';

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

const statusColor: Record<string, string> = {
  FINISHED: 'green', FAILED: 'red', STOPPED: 'orange', RUNNING: 'blue',
  WAITING_APPROVAL: 'gold', PENDING: 'gray', STOPPING: 'orange',
};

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
  const [tab, setTab] = useState('runs');
  const [detail, setDetail] = useState<RunRow | null>(null);
  const [nodes, setNodes] = useState<NodeRow[]>([]);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [loading, setLoading] = useState(false);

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
  }, []);

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('harness.projectId', String(projectId));
    apiGet<Env[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvs(list || []);
      setEnvironmentId(list?.[0]?.id);
    }).catch(() => setEnvs([]));
    apiGet<{ items: CaseRow[] }>(`/api/testcases/project/${projectId}/testcases?size=100&case_kind=ui`)
      .then((r) => setCases(r.items || []))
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
    const timer = setInterval(() => {
      loadRuns();
      loadApprovals();
    }, 4000);
    return () => clearInterval(timer);
  }, [loadRuns, loadApprovals]);

  const openDetail = async (row: RunRow) => {
    setDetail(row);
    setNodes([]);
    setTrace([]);
    try {
      const d = await apiGet<RunRow & { nodes: NodeRow[] }>(`/api/harness/runs/${row.run_id}`);
      setDetail(d);
      setNodes(d.nodes || []);
      const t = await apiGet<{ events: TraceEvent[] }>(`/api/harness/runs/${row.run_id}/trace?limit=200`);
      setTrace(t.events || []);
    } catch {
      Message.error('加载运行详情失败');
    }
  };

  const startRun = async () => {
    if (!caseId) { Message.warning('请选择 UI 用例'); return; }
    setLoading(true);
    try {
      await apiPost('/api/harness/runs', { case_id: caseId, environment_id: environmentId });
      Message.success('已启动 Harness 运行');
      await loadRuns();
    } catch {
      Message.error('启动失败，请确认 Harness 已启用');
    } finally {
      setLoading(false);
    }
  };

  const decide = async (runId: string, approved: boolean) => {
    try {
      await apiPost(`/api/harness/runs/${runId}/approve`, {
        approved, comment: approved ? '前端批准' : '前端拒绝',
      });
      Message.success(approved ? '已批准' : '已拒绝');
      await Promise.all([loadRuns(), loadApprovals()]);
    } catch {
      Message.error('审批失败');
    }
  };

  const runAction = async (runId: string, action: 'stop' | 'resume') => {
    try {
      await apiPost(`/api/harness/runs/${runId}/${action}`, {});
      Message.success(action === 'stop' ? '已请求停止' : '已恢复');
      await loadRuns();
    } catch {
      Message.error(action === 'stop' ? '停止失败' : '恢复失败');
    }
  };

  const runColumns = useMemo(() => [
    {
      title: '运行', dataIndex: 'run_id', width: 120,
      render: (v: string) => <Typography.Text copyable={{ text: v }}>{v.slice(0, 8)}</Typography.Text>,
    },
    { title: '用例', dataIndex: 'case_name', ellipsis: true },
    {
      title: '状态', dataIndex: 'status', width: 130,
      render: (v: string) => <Tag color={statusColor[v] || 'gray'}>{v}</Tag>,
    },
    { title: '进度', width: 90, render: (_: unknown, r: RunRow) => `${r.cursor}/${r.steps_total}` },
    { title: '创建时间', dataIndex: 'created_at', width: 180 },
    {
      title: '操作', width: 220, render: (_: unknown, r: RunRow) => (
        <Space>
          <Button size="mini" onClick={() => openDetail(r)}>详情</Button>
          {['RUNNING', 'WAITING_APPROVAL'].includes(r.status) && (
            <Button size="mini" status="warning" icon={<IconStop />} onClick={() => runAction(r.run_id, 'stop')}>停止</Button>
          )}
          {['FAILED', 'STOPPED'].includes(r.status) && (
            <Button size="mini" icon={<IconPlayArrow />} onClick={() => runAction(r.run_id, 'resume')}>恢复</Button>
          )}
        </Space>
      ),
    },
  ], [runs]);

  const approvalColumns = [
    {
      title: '用例', dataIndex: 'case_name',
      render: (_: unknown, r: Approval) => r.case_name || r.run_id.slice(0, 8),
    },
    { title: '步骤', width: 160, render: (_: unknown, r: Approval) => `#${r.order} ${r.action}` },
    { title: '说明', dataIndex: 'description', ellipsis: true },
    {
      title: '操作', width: 180, render: (_: unknown, r: Approval) => (
        <Space>
          <Button size="mini" type="primary" onClick={() => decide(r.run_id, true)}>批准</Button>
          <Button size="mini" status="danger" onClick={() => decide(r.run_id, false)}>拒绝</Button>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Card style={{ marginBottom: 12 }}>
        <Space wrap>
          <span>项目：</span>
          <Select
            style={{ width: 200 }} value={projectId} showSearch
            options={projects.map((p) => ({ label: p.name, value: p.id }))}
            onChange={(v) => { setProjectId(v as number); setGlobalProjectId(v as number); }}
          />
          <span>环境：</span>
          <Select
            style={{ width: 200 }} value={environmentId}
            options={envs.map((e) => ({ label: e.name, value: e.id }))}
            onChange={(v) => setEnvironmentId(v as number)}
          />
          <span>UI 用例：</span>
          <Select
            style={{ width: 260 }} value={caseId} showSearch
            options={cases.map((c) => ({ label: c.name, value: c.id }))}
            onChange={(v) => setCaseId(v as number)}
          />
          <Button type="primary" loading={loading} onClick={startRun}>启动 Harness</Button>
          <Button icon={<IconRefresh />} onClick={() => { loadRuns(); loadApprovals(); }}>刷新</Button>
        </Space>
      </Card>

      <Card>
        <Tabs activeTab={tab} onChange={setTab}>
          <Tabs.TabPane key="runs" title={`运行记录（${runs.length}）`}>
            <Table
              rowKey="run_id" size="small" columns={runColumns as never} data={runs}
              pagination={{ pageSize: 10 }} noDataElement={<Empty description="暂无 Harness 运行" />}
            />
          </Tabs.TabPane>
          <Tabs.TabPane key="approvals" title={`待审批（${approvals.length}）`}>
            <Table
              rowKey="run_id" size="small" columns={approvalColumns as never} data={approvals}
              pagination={false} noDataElement={<Empty description="没有待审批请求" />}
            />
          </Tabs.TabPane>
          <Tabs.TabPane key="tools" title="工具能力">
            <Table
              rowKey="name" size="small" data={tools} pagination={false}
              columns={[
                { title: '工具', dataIndex: 'name', width: 160 },
                { title: '说明', dataIndex: 'description' },
                { title: '类别', dataIndex: 'category', width: 140 },
                {
                  title: '有副作用', dataIndex: 'mutates', width: 100,
                  render: (v: boolean) => (v ? <Tag color="orange">是</Tag> : <Tag>否</Tag>),
                },
              ]}
            />
          </Tabs.TabPane>
        </Tabs>
      </Card>

      <Drawer
        width={760} visible={!!detail}
        title={detail ? `运行 ${detail.run_id.slice(0, 8)} · ${detail.case_name}` : ''}
        onCancel={() => setDetail(null)} footer={null}
      >
        {detail && (
          <div>
            <Space style={{ marginBottom: 12 }}>
              <Tag color={statusColor[detail.status] || 'gray'}>{detail.status}</Tag>
              <span>进度 {detail.cursor}/{detail.steps_total}</span>
              {detail.error && <Typography.Text type="error">{detail.error}</Typography.Text>}
            </Space>
            {detail.approval?.status === 'pending' && (
              <Card style={{ marginBottom: 12, background: '#fffbe6' }}>
                <Space>
                  <span>等待审批：#{detail.approval.order} {detail.approval.action} {detail.approval.description}</span>
                  <Button size="mini" type="primary" onClick={() => decide(detail.run_id, true)}>批准</Button>
                  <Button size="mini" status="danger" onClick={() => decide(detail.run_id, false)}>拒绝</Button>
                </Space>
              </Card>
            )}
            <Table
              rowKey="node_id" size="small" data={nodes} pagination={false}
              columns={[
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
              ]}
            />
            <Typography.Title heading={6} style={{ marginTop: 16 }}>Trace</Typography.Title>
            <div style={{ maxHeight: 320, overflow: 'auto', fontFamily: 'monospace', fontSize: 12 }}>
              {trace.map((e, i) => (
                <div key={i} style={{ padding: '2px 0', borderBottom: '1px solid #f2f3f5' }}>
                  <Tag size="small">{e.type}</Tag> {e.ts}{' '}
                  {JSON.stringify(Object.fromEntries(
                    Object.entries(e).filter(([k]) => !['type', 'ts', 'run_id'].includes(k)),
                  ))}
                </div>
              ))}
              {!trace.length && <Empty description="暂无 trace" />}
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
