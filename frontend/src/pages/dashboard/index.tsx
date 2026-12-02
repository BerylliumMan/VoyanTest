import React, { useEffect, useState } from 'react';
import { Button, Card, Empty, Grid, Select, Space, Spin, Table, Tag } from '@arco-design/web-react';
import { IconLoading, IconStorage, IconCheckCircleFill, IconCloseCircleFill, IconList } from '@arco-design/web-react/icon';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import * as echarts from 'echarts/core';
import { BarChart, LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);
import axios from 'axios';
import { useHistory } from 'react-router-dom';
import useLocale from '@/utils/useLocale';
import logger from '@/utils/logger';
import styles from './style/index.module.less';

interface ProjectSummary { id: number; name: string; last_run_status?: string; }
interface DashboardStats { total_runs: number; passed: number; failed: number; pass_rate: number | null; }
interface TrendItem { date: string; label?: string; total: number; passed: number; failed: number; }
interface BatchRun { id: number; name: string; project_name: string; status: string; passed: number; failed?: number; total_cases: number; }
interface TodoItem { plan_item_id: number; plan_id: number; plan_name: string; project_name?: string; case_name: string; status: string; due_date?: string | null; overdue?: boolean; }

const { Row, Col } = Grid;

function Dashboard() {
  const t = useLocale();
  const history = useHistory();
  const [stats, setStats] = useState<DashboardStats>({} as DashboardStats);
  const [trends, setTrends] = useState<TrendItem[]>([]);
  const [recent, setRecent] = useState<BatchRun[]>([]);
  const [todos, setTodos] = useState<TodoItem[]>([]);
  const [failedBatches, setFailedBatches] = useState<BatchRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    const v = Number(localStorage.getItem('global.projectId') || 0);
    return v || undefined;
  });
  // 073：角色化首页（管理员显示系统运行态）
  const [role, setRole] = useState<string>('');
  const [sysMetrics, setSysMetrics] = useState<{ running: number; pending: number; queued: number; workers: number }>({
    running: 0, pending: 0, queued: 0, workers: 0,
  });

  useEffect(() => {
    axios.get('/api/auth/me').then((r) => setRole(r.data?.role || '')).catch(() => undefined);
    axios.get('/api/metrics').then((r) => {
      const d = r.data || {};
      setSysMetrics({
        running: Number(d.batches?.running || 0) + Number(d.batches?.paused || 0),
        pending: Number(d.batches?.pending || 0),
        queued: Number(d.queue?.queued || 0),
        workers: Number(d.workers_live || 0),
      });
    }).catch(() => undefined);
  }, []);

  useEffect(() => {
    axios.get('/api/projects/').then((res) => setProjects(res.data || [])).catch(() => {});
  }, []);

  const fetchData = (pid?: number) => {
    setLoading(true);
    const params = pid ? { project_id: pid } : {};
    Promise.all([
      axios.get('/api/reports/statistics', { params }),
      axios.get('/api/reports/trends', { params: { ...params, days: 7 } }),
      axios.get('/api/reports/batches', { params: { ...params, page: 1, size: 5 } }),
      axios.get('/api/my/tasks', { params: { ...params, filter: 'todo', page: 1, size: 5 } }),
      axios.get('/api/reports/batches', { params: { ...params, status: 'failed', page: 1, size: 5 } }),
    ]).then(([statsRes, trendsRes, batchesRes, todoRes, failedRes]) => {
      setStats(statsRes.data);
      setTrends(trendsRes.data.data || []);
      setRecent(batchesRes.data.items || []);
      setTodos(todoRes.data.items || []);
      setFailedBatches(failedRes.data.items || []);
    }).catch((err) => { logger.error('Failed to load dashboard data:', err); }).finally(() => setLoading(false));
  };

  useEffect(() => { fetchData(projectId); }, [projectId]);

  // 071：顶部全局项目切换器联动
  useEffect(() => {
    const handler = (e: Event) => {
      const id = (e as CustomEvent).detail as number | undefined;
      setProjectId(id);
    };
    window.addEventListener('global-project-change', handler as EventListener);
    return () => window.removeEventListener('global-project-change', handler as EventListener);
  }, []);

  if (loading) return <Spin loading className={styles['loading-spin']} />;

  return (
    <div>
      <div className={styles.header}>
        <Select
          placeholder={t['select.project']} className={styles['select-project']} allowClear
          value={projectId}
          onChange={(val) => {
            const id = val as number | undefined;
            setProjectId(id);
            if (id) localStorage.setItem('global.projectId', String(id));
            else localStorage.removeItem('global.projectId');
            window.dispatchEvent(new CustomEvent('global-project-change', { detail: id }));
          }}
          options={projects.map((p: ProjectSummary) => ({ label: p.name, value: p.id }))}
          showSearch
        />
      </div>
      {/* 071：工作台任务化入口 */}
      <Card style={{ marginBottom: 16 }}>
        <Space wrap>
          <Button type="primary" onClick={() => history.push('/testcases/functional')}>新建用例</Button>
          <Button onClick={() => history.push('/recordings')}>录制回放</Button>
          <Button onClick={() => history.push('/gen')}>AI 生成</Button>
          <Button onClick={() => history.push('/api_test/definitions')}>接口定义</Button>
          <Button onClick={() => history.push('/reports')}>执行报告</Button>
        </Space>
      </Card>
      {role === 'admin' && (
        <Card
          title="系统运行状态"
          style={{ marginBottom: 16 }}
          extra={<Button type="text" size="small" onClick={() => history.push('/execution_center')}>进入执行中心</Button>}
        >
          <Space size="large" wrap>
            <span>运行中批次：<b>{sysMetrics.running}</b></span>
            <span>排队批次：<b>{sysMetrics.pending}</b></span>
            <span>队列任务：<b>{sysMetrics.queued}</b></span>
            <span>在线 Worker：<b>{sysMetrics.workers}</b></span>
          </Space>
        </Card>
      )}
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={12}>
          <Card
            title={`我的待办${todos.length ? `（${todos.length}）` : ''}`}
            extra={<Button type="text" size="small" onClick={() => history.push('/my_tasks')}>查看全部</Button>}
          >
            {todos.length ? todos.map((item) => (
              <div key={item.plan_item_id} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderBottom: '1px solid var(--color-border-2)' }}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginRight: 12 }}>{item.case_name}</span>
                <span style={{ flexShrink: 0 }}>
                  {item.overdue ? <Tag color="red">已逾期</Tag> : <Tag color="blue">{item.plan_name}</Tag>}
                </span>
              </div>
            )) : <Empty description="暂无待办" />}
          </Card>
        </Col>
        <Col span={12}>
          <Card
            title={`失败待处理${failedBatches.length ? `（${failedBatches.length}）` : ''}`}
            extra={<Button type="text" size="small" onClick={() => history.push('/reports')}>查看全部</Button>}
          >
            {failedBatches.length ? failedBatches.map((b) => (
              <div
                key={b.id}
                style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderBottom: '1px solid var(--color-border-2)', cursor: 'pointer' }}
                onClick={() => history.push(`/reports?batch_id=${b.id}`)}
              >
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginRight: 12 }}>#{b.id} {b.name}</span>
                <span style={{ flexShrink: 0 }}><Tag color="red">失败 {b.failed || 0}/{b.total_cases || 0}</Tag></span>
              </div>
            )) : <Empty description="暂无失败批次" />}
          </Card>
        </Col>
      </Row>
      <Row gutter={16} className={styles['stats-row']}>
        <Col span={6}>
          <Card hoverable className={styles['stat-card']}>
            <div className={styles['stat-card-content']}>
              <div className={`${styles['stat-icon-container']} ${styles['stat-icon-primary']}`}>
                <IconStorage />
              </div>
              <div className={styles['stat-text']}>
                <div className={styles['stat-label']}>{t['total.runs']}</div>
                <div className={styles['stat-value']}>{stats.total_runs || 0}</div>
              </div>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card hoverable className={styles['stat-card']}>
            <div className={styles['stat-card-content']}>
              <div className={`${styles['stat-icon-container']} ${styles['stat-icon-success']}`}>
                <IconCheckCircleFill />
              </div>
              <div className={styles['stat-text']}>
                <div className={styles['stat-label']}>{t['passed']}</div>
                <div className={styles['stat-value']}>{stats.passed || 0}</div>
              </div>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card hoverable className={styles['stat-card']}>
            <div className={styles['stat-card-content']}>
              <div className={`${styles['stat-icon-container']} ${styles['stat-icon-danger']}`}>
                <IconCloseCircleFill />
              </div>
              <div className={styles['stat-text']}>
                <div className={styles['stat-label']}>{t['failed']}</div>
                <div className={styles['stat-value']}>{stats.failed || 0}</div>
              </div>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card hoverable className={styles['stat-card']}>
            <div className={styles['stat-card-content']}>
              <div className={`${styles['stat-icon-container']} ${styles['stat-icon-primary']}`}>
                <IconList />
              </div>
              <div className={styles['stat-text']}>
                <div className={styles['stat-label']}>{t['pass.rate']}</div>
                <div className={styles['stat-value']}>
                  {stats.pass_rate != null ? `${stats.pass_rate.toFixed(1)}%` : '--'}
                </div>
              </div>
            </div>
          </Card>
        </Col>
      </Row>

      <Row gutter={16} className={styles.rowFlex}>
        <Col span={12} className={styles.colFlex}>
          <Card title={t['trend.7days']} className={styles.flexCard}>
            {trends.length ? (
              <ReactEChartsCore
                echarts={echarts}
                option={{
                  tooltip: { trigger: 'axis' },
                  grid: { left: 40, right: 20, top: 20, bottom: 50 },
                  xAxis: { type: 'category', data: trends.map((d) => d.label || d.date?.slice(5) || ''), axisLabel: { fontSize: 11, rotate: 45 } },
                  yAxis: { type: 'value', minInterval: 1 },
                  series: [
                    { name: '通过', type: 'bar', stack: 'total', data: trends.map((d) => d.passed), itemStyle: { color: '#00b42a' } },
                    { name: '失败', type: 'bar', stack: 'total', data: trends.map((d) => d.failed), itemStyle: { color: '#f53f3f' } },
                  ],
                  legend: { bottom: 0, icon: 'roundRect', itemWidth: 8 },
                }}
                style={{ height: 200 }}
              />
            ) : <div className={styles['empty-state']}>{t['no.data']}</div>}
          </Card>
        </Col>
        <Col span={12} className={styles.colFlex}>
          <Card title={t['recent.runs']} className={styles.flexCard}>
            {recent.length ? (
              <Table
                data={recent} rowKey="id" pagination={false} size="small"
                columns={[
                  { title: t['batch'], dataIndex: 'name', ellipsis: true },
                  { title: t['project'], dataIndex: 'project_name', width: 100, ellipsis: true },
                  { title: t['status'], dataIndex: 'status', width: 100,
 render: (_: unknown, r: BatchRun) => {
                       const s = r.status;
                       const failed = r.failed || 0;
                       if (s === 'running' || s === 'pending') {
                         return <Tag color="blue"><IconLoading className={styles.iconMarginRight} />{t['running']}</Tag>;
                       }
                       if (s === 'paused') return <Tag color="orangered">{t['paused']}</Tag>;
                       if (s === 'cancelled') return <Tag color="gray">{t['cancelled']}</Tag>;
                       // 有通过也有失败 → 部分通过（优先于 status=failed）
                       if (s === 'partial' || ((r.passed || 0) > 0 && failed > 0)) {
                         return <Tag color="orange">{t['partial.passed']}</Tag>;
                       }
                       if (s === 'passed' || (r.passed === r.total_cases && r.total_cases > 0)) {
                         return <Tag color="green">{t['all.passed']}</Tag>;
                       }
                       if (s === 'failed') return <Tag color="red">{t['all.failed']}</Tag>;
                       if (r.total_cases > 0 && (r.passed || 0) + failed < r.total_cases) {
                         return <Tag color="blue"><IconLoading className={styles.iconMarginRight} />{t['running']}</Tag>;
                       }
                       if (r.total_cases > 0) return <Tag color="red">{t['all.failed']}</Tag>;
                       return <Tag color="gray">--</Tag>;
                     } },
                   { title: t['passed.total'], width: 100,
                     render: (_: unknown, r: BatchRun) => `${r.passed || 0}/${r.total_cases || 0}` },
                ]}
              />
            ) : <div className={styles['empty-state']}>{t['no.data']}</div>}
          </Card>
        </Col>
      </Row>
    </div>
  );
}

export default Dashboard;
