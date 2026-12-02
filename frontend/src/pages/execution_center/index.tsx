import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Card, Grid, Message, Progress, Space, Spin, Switch, Table, Tag } from '@arco-design/web-react';
import { useHistory } from 'react-router-dom';
import axios from 'axios';
import { useGlobalProject } from '@/utils/globalProject';
import logger from '@/utils/logger';

const { Row, Col } = Grid;

interface BatchItem {
  id: number;
  name: string;
  project_id?: number;
  project_name?: string;
  status: string;
  total_cases: number;
  passed: number;
  failed: number;
  created_at?: string;
  started_at?: string;
  finished_at?: string;
  case_kinds?: string[];
}

interface Metrics {
  batches?: Record<string, number>;
  runs?: Record<string, number>;
  workers_live?: number;
  queue?: { queued: number; running: number };
  browser_instances?: number;
}

const STATUS_LABEL: Record<string, { color: string; text: string }> = {
  running: { color: 'blue', text: '运行中' },
  pending: { color: 'gray', text: '排队中' },
  paused: { color: 'orangered', text: '已暂停' },
  passed: { color: 'green', text: '全部通过' },
  partial: { color: 'orange', text: '部分通过' },
  failed: { color: 'red', text: '失败' },
  cancelled: { color: 'gray', text: '已取消' },
};

function StatusTag({ status }: { status: string }) {
  const meta = STATUS_LABEL[status] || { color: 'gray', text: status || '--' };
  return <Tag color={meta.color}>{meta.text}</Tag>;
}

function KpiCard({ title, value, hint }: { title: string; value: React.ReactNode; hint?: string }) {
  return (
    <Card>
      <div style={{ color: 'var(--color-text-2)', fontSize: 13 }}>{title}</div>
      <div style={{ fontSize: 28, fontWeight: 600, lineHeight: 1.4 }}>{value}</div>
      <div style={{ color: 'var(--color-text-3)', fontSize: 12 }}>{hint || ' '}</div>
    </Card>
  );
}

export default function ExecutionCenter() {
  const history = useHistory();
  const [globalProjectId] = useGlobalProject();
  const [metrics, setMetrics] = useState<Metrics>({});
  const [running, setRunning] = useState<BatchItem[]>([]);
  const [recent, setRecent] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const timer = useRef<number | null>(null);

  const load = useCallback(async () => {
    const params = globalProjectId ? { project_id: globalProjectId } : {};
    try {
      const [m, n, r, pb, pz, rec] = await Promise.all([
        axios.get('/api/metrics'),
        axios.get('/api/nodes'),
        axios.get('/api/reports/batches', { params: { ...params, status: 'running', page: 1, size: 20 } }),
        axios.get('/api/reports/batches', { params: { ...params, status: 'pending', page: 1, size: 20 } }),
        axios.get('/api/reports/batches', { params: { ...params, status: 'paused', page: 1, size: 20 } }),
        axios.get('/api/reports/batches', { params: { ...params, page: 1, size: 8 } }),
      ]);
      const merged: Metrics = { ...m.data };
      merged.browser_instances = n.data?.browser_instances ?? merged.browser_instances;
      setMetrics(merged);
      const byId = new Map<number, BatchItem>();
      [...(r.data?.items || []), ...(pb.data?.items || []), ...(pz.data?.items || [])].forEach((b: BatchItem) => byId.set(b.id, b));
      setRunning(Array.from(byId.values()).sort((a, b) => b.id - a.id));
      setRecent(rec.data?.items || []);
    } catch (err) {
      logger.error('Failed to load execution center:', err);
    } finally {
      setLoading(false);
    }
  }, [globalProjectId]);

  useEffect(() => { setLoading(true); load(); }, [load]);

  useEffect(() => {
    if (!autoRefresh) return undefined;
    timer.current = window.setInterval(load, 5000);
    return () => { if (timer.current) window.clearInterval(timer.current); };
  }, [autoRefresh, load]);

  const control = async (batchId: number, action: 'pause' | 'resume' | 'stop' | 'rerun-failed') => {
    try {
      const res = await axios.post(`/api/reports/batches/${batchId}/${action}`);
      if (action === 'rerun-failed') {
        const newId = res.data?.batch_id || res.data?.id;
        Message.success(newId ? `已创建重跑批次 #${newId}` : '已创建重跑批次');
      } else {
        Message.success({ pause: '已暂停', resume: '已继续', stop: '已停止' }[action]);
      }
      await load();
    } catch (err: any) {
      Message.error(err?.response?.data?.detail || '操作失败');
    }
  };

  const percent = (b: BatchItem) => {
    if (!b.total_cases) return 0;
    return Math.round((((b.passed || 0) + (b.failed || 0)) / b.total_cases) * 100);
  };

  const actionButtons = (b: BatchItem) => (
    <Space size="mini" wrap>
      {b.status === 'running' && (
        <>
          <Button size="mini" onClick={() => control(b.id, 'pause')}>暂停</Button>
          <Button size="mini" status="danger" onClick={() => control(b.id, 'stop')}>停止</Button>
        </>
      )}
      {b.status === 'paused' && (
        <>
          <Button size="mini" type="primary" onClick={() => control(b.id, 'resume')}>继续</Button>
          <Button size="mini" status="danger" onClick={() => control(b.id, 'stop')}>停止</Button>
        </>
      )}
      {b.status === 'pending' && (
        <Button size="mini" status="danger" onClick={() => control(b.id, 'stop')}>取消</Button>
      )}
      <Button size="mini" onClick={() => history.push(`/reports?batch_id=${b.id}`)}>报告</Button>
      {(b.status === 'failed' || b.status === 'partial') && (
        <Button size="mini" onClick={() => control(b.id, 'rerun-failed')}>重跑失败</Button>
      )}
    </Space>
  );

  const columns = [
    { title: '批次', dataIndex: 'id', width: 90, render: (id: number, b: BatchItem) => `#${id} ${b.name || ''}` },
    { title: '项目', dataIndex: 'project_name', width: 140, ellipsis: true },
    { title: '状态', dataIndex: 'status', width: 100, render: (s: string) => <StatusTag status={s} /> },
    {
      title: '进度', width: 180,
      render: (_: unknown, b: BatchItem) => (
        <Space>
          <Progress percent={percent(b)} size="small" style={{ width: 80 }} />
          <span style={{ fontSize: 12, color: 'var(--color-text-3)' }}>{percent(b)}% ({(b.passed || 0) + (b.failed || 0)}/{b.total_cases || 0})</span>
        </Space>
      ),
    },
    { title: '开始时间', dataIndex: 'started_at', width: 170, render: (v?: string) => v ? new Date(v).toLocaleString() : '-' },
    { title: '操作', width: 260, render: (_: unknown, b: BatchItem) => actionButtons(b) },
  ];

  if (loading) return <Spin loading style={{ display: 'block', margin: '80px auto' }} />;

  const batches = metrics.batches || {};
  const runningCount = (batches.running || 0) + (batches.paused || 0);

  return (
    <div style={{ padding: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <Space>
          <span style={{ fontSize: 18, fontWeight: 600 }}>执行中心</span>
          <Tag color="arcoblue">{globalProjectId ? '当前项目' : '全部项目'}</Tag>
        </Space>
        <Space>
          <span style={{ color: 'var(--color-text-3)' }}>自动刷新（5s）</span>
          <Switch checked={autoRefresh} onChange={setAutoRefresh} />
          <Button onClick={load}>立即刷新</Button>
        </Space>
      </div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}><KpiCard title="运行中批次" value={runningCount} hint={`排队 ${metrics.batches?.pending || 0}`} /></Col>
        <Col span={6}><KpiCard title="队列" value={`${metrics.queue?.queued || 0} / ${metrics.queue?.running || 0}`} hint="排队 / 执行中任务" /></Col>
        <Col span={6}><KpiCard title="在线 Worker" value={metrics.workers_live || 0} hint="心跳 40s 内" /></Col>
        <Col span={6}><KpiCard title="浏览器实例" value={metrics.browser_instances || 0} hint="当前进程可回收" /></Col>
      </Row>
      <Card title="运行中 / 排队批次" style={{ marginBottom: 16 }} extra={<span style={{ color: 'var(--color-text-3)' }}>共 {running.length} 个</span>}>
        <Table
          data={running}
          rowKey="id"
          size="small"
          pagination={false}
          columns={columns as any}
          noDataElement={<div style={{ padding: 24, textAlign: 'center', color: 'var(--color-text-3)' }}>暂无运行中的批次</div>}
        />
      </Card>
      <Card title="最近批次" extra={<Button type="text" size="small" onClick={() => history.push('/reports')}>查看全部</Button>}>
        <Table
          data={recent}
          rowKey="id"
          size="small"
          pagination={false}
          columns={[
            { title: '批次', dataIndex: 'id', width: 90, render: (id: number, b: BatchItem) => `#${id} ${b.name || ''}` },
            { title: '项目', dataIndex: 'project_name', width: 150, ellipsis: true },
            { title: '状态', dataIndex: 'status', width: 110, render: (s: string) => <StatusTag status={s} /> },
            { title: '通过/失败/总数', width: 160, render: (_: unknown, b: BatchItem) => `${b.passed || 0} / ${b.failed || 0} / ${b.total_cases || 0}` },
            { title: '完成时间', dataIndex: 'finished_at', width: 180, render: (v?: string) => v ? new Date(v).toLocaleString() : '-' },
            { title: '操作', width: 120, render: (_: unknown, b: BatchItem) => <Button size="mini" onClick={() => history.push(`/reports?batch_id=${b.id}`)}>查看报告</Button> },
          ]}
        />
      </Card>
    </div>
  );
}
