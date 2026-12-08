import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Card, Empty, Message, Select, Space, Table, Tag, Typography } from '@arco-design/web-react';
import { IconBug, IconPlayArrow, IconPause, IconForward, IconRefresh, IconStop } from '@arco-design/web-react/icon';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';

type Env = { id: number; name: string };
type CaseRow = { id: number; name: string };
type Step = { order: number; description: string; action?: string; done?: boolean };
type LogLine = { level: string; message: string; ts: string };

const WS_BASE = location.origin.replace(/^http/, 'ws');

export default function DebuggerPage() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<{ id: number; name: string }[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>();
  const [envs, setEnvs] = useState<Env[]>([]);
  const [environmentId, setEnvironmentId] = useState<number | undefined>();
  const [cases, setCases] = useState<CaseRow[]>([]);
  const [caseId, setCaseId] = useState<number | undefined>();
  const [steps, setSteps] = useState<Step[]>([]);
  const [state, setState] = useState('IDLE');
  const [current, setCurrent] = useState<number | null>(null);
  const [breakpoints, setBreakpoints] = useState<number[]>([]);
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [sessionId, setSessionId] = useState<string>('');
  const wsRef = useRef<WebSocket | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    apiGet<{ items: { id: number; name: string }[] }>('/api/projects/?size=200')
      .then((r) => {
        const list = (r.items || (r as unknown as { id: number; name: string }[])) as { id: number; name: string }[];
        setProjects(list);
        const saved = Number(localStorage.getItem('debugger.projectId') || 0);
        const preferred = globalProjectId || saved;
        setProjectId(list.some((p) => p.id === preferred) ? preferred : list[0]?.id);
      })
      .catch(() => setProjects([]));
  }, []);

  useEffect(() => {
    if (!globalProjectId) return;
    setProjectId(globalProjectId);
  }, [globalProjectId]);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('debugger.projectId', String(projectId));
    apiGet<Env[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvs(list || []);
      setEnvironmentId(list?.[0]?.id);
    }).catch(() => setEnvs([]));
    apiGet<{ items: CaseRow[] }>(`/api/testcases/project/${projectId}/testcases?size=100&case_kind=ui`)
      .then((r) => { setCases(r.items || []); setCaseId(undefined); })
      .catch(() => setCases([]));
  }, [projectId]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logs]);

  const closeWs = useCallback(() => {
    wsRef.current?.close();
    wsRef.current = null;
  }, []);

  useEffect(() => () => closeWs(), [closeWs]);

  const appendLog = (level: string, message: string) => {
    setLogs((prev) => [...prev.slice(-200), { level, message, ts: new Date().toLocaleTimeString() }]);
  };

  const connect = (sid: string) => {
    closeWs();
    const ws = new WebSocket(`${WS_BASE}/api/debug/ws/${sid}`);
    wsRef.current = ws;
    ws.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      if (data.type === 'snapshot') {
        setSteps(data.steps || []);
        setState(data.state || 'RUNNING');
        setBreakpoints(data.breakpoints || []);
        setCurrent(data.current_order ?? null);
      } else if (data.type === 'state') {
        setState(data.state);
        setCurrent(data.current_order ?? null);
        setSteps((prev) => prev.map((s) => ({ ...s, done: (data.done || []).includes(s.order) })));
      } else if (data.type === 'step_result') {
        setSteps((prev) => prev.map((s) => (s.order === data.order ? { ...s, done: true } : s)));
      } else if (data.type === 'log') {
        appendLog(data.level || 'info', data.message);
      } else if (data.type === 'done') {
        appendLog('info', `调试结束：${data.status}`);
        setState(data.status);
      }
    };
    ws.onerror = () => appendLog('error', '调试 WebSocket 连接失败');
  };

  const start = async () => {
    if (!caseId) return Message.warning('请选择用例');
    try {
      const resp = await apiPost<{ session_id: string; steps: Step[]; state: string }>('/api/debug/sessions', {
        case_id: caseId,
        environment_id: environmentId || null,
        breakpoints,
      });
      setSessionId(resp.session_id);
      setSteps(resp.steps || []);
      setState(resp.state || 'RUNNING');
      setLogs([]);
      connect(resp.session_id);
      appendLog('info', '调试会话已创建');
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '创建调试会话失败');
    }
  };

  const send = (cmd: string, extra: Record<string, unknown> = {}) => {
    if (!sessionId) return;
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ cmd, ...extra }));
    } else {
      apiPost(`/api/debug/sessions/${sessionId}/command`, { cmd, ...extra }).catch(() => undefined);
    }
  };

  const toggleBreakpoint = (order: number) => {
    const enabled = !breakpoints.includes(order);
    setBreakpoints((prev) => (enabled ? [...prev, order] : prev.filter((x) => x !== order)));
    send('breakpoint', { step_order: order, enabled });
  };

  const columns = useMemo(() => [
    {
      title: '步骤', dataIndex: 'order', width: 64,
      render: (v: number) => <Tag color={breakpoints.includes(v) ? 'red' : 'gray'}>{v}</Tag>,
    },
    { title: '描述', dataIndex: 'description', ellipsis: true },
    { title: '动作', dataIndex: 'action', width: 130, render: (v?: string) => v || '-' },
    {
      title: '状态', width: 110,
      render: (_: unknown, row: Step) => (
        row.done ? <Tag color="green">已完成</Tag>
          : current === row.order ? <Tag color="blue">执行中</Tag> : <Tag>待执行</Tag>
      ),
    },
    {
      title: '断点', width: 90,
      render: (_: unknown, row: Step) => (
        <Button size="mini" type={breakpoints.includes(row.order) ? 'primary' : 'text'}
          onClick={() => toggleBreakpoint(row.order)}>
          {breakpoints.includes(row.order) ? '已断点' : '断点'}
        </Button>
      ),
    },
  ], [breakpoints, current]);

  return (
    <div style={{ padding: 16 }}>
      <Card title={<Space><IconBug />调试器</Space>} extra={<Tag color={state === 'RUNNING' ? 'green' : state === 'PAUSED' ? 'orange' : 'gray'}>{state}</Tag>}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Select style={{ width: 180 }} placeholder="环境（可选）" allowClear value={environmentId}
            onChange={setEnvironmentId} options={envs.map((e) => ({ label: e.name, value: e.id }))} />
          <Select style={{ width: 260 }} placeholder="UI 用例" value={caseId} onChange={setCaseId} showSearch
            options={cases.map((c) => ({ label: `#${c.id} ${c.name}`, value: c.id }))} />
          <Button type="primary" icon={<IconPlayArrow />} onClick={start} disabled={!caseId}>开始调试</Button>
        </Space>
        <Space wrap style={{ marginBottom: 12 }}>
          <Button icon={<IconPause />} onClick={() => send('pause')} disabled={!sessionId}>暂停</Button>
          <Button icon={<IconPlayArrow />} onClick={() => send('continue')} disabled={!sessionId}>继续</Button>
          <Button icon={<IconForward />} onClick={() => send('next')} disabled={!sessionId}>单步</Button>
          <Button icon={<IconRefresh />} onClick={() => send('retry')} disabled={!sessionId}>重试当前步骤</Button>
          <Button status="danger" icon={<IconStop />} onClick={() => send('stop')} disabled={!sessionId}>停止</Button>
          <Button onClick={() => send('until', { step_order: (current || 0) + 5 })} disabled={!sessionId}>运行到后续步骤</Button>
        </Space>
        <Table rowKey="order" data={steps} columns={columns as any} pagination={false} size="small" />
        <Typography.Title heading={6} style={{ marginTop: 16 }}>调试日志</Typography.Title>
        <div ref={logRef} style={{ height: 260, overflow: 'auto', background: '#0b1020', color: '#d6e2ff', padding: 10, borderRadius: 6, fontFamily: 'monospace', fontSize: 12 }}>
          {logs.length === 0 ? <Empty description="暂无日志" /> : logs.map((l, i) => (
            <div key={i} style={{ color: l.level === 'error' ? '#ff7b72' : l.level === 'warning' ? '#e3b341' : '#d6e2ff' }}>
              [{l.ts}] {l.message}
            </div>
          ))}
        </div>
        {sessionId && <Typography.Text type="secondary" style={{ marginTop: 8, display: 'block' }}>会话：{sessionId}</Typography.Text>}
      </Card>
    </div>
  );
}
