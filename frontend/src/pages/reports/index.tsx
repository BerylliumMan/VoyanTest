import React, { useEffect, useState, useCallback, useRef } from 'react';
import {
  Card, Table, Tag, Spin, Button, Modal, Descriptions, Message, Space, Select, Input, Tooltip, Empty,
} from '@arco-design/web-react';
import { IconEye, IconDown, IconRight, IconLoading, IconDownload, IconDelete, IconMessage } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiRequest } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';
import { useHistory } from 'react-router-dom';
import { renderEvidenceLinks } from '@/utils/evidenceLinks';
import useLocale from '@/utils/useLocale';
import RunDetail from './RunDetail';
import ApiStepDetail from './ApiStepDetail';
import styles from './style/index.module.less';
import type { StepDetail, RunItem } from './types';

interface BatchItem {
  id: number; name: string; project_id: number; project_name: string;
  status: string; total_cases: number; passed: number; failed: number;
  created_at: string; started_at: string; finished_at: string;
  triggered_by?: string;
  /** 该批次包含的用例类型：["ui"] / ["api"] / 两者=混合 */
  case_kinds?: string[];
}

interface BatchDetail {
  id: number; name: string; project_id: number; project_name: string;
  status: string; total_cases: number; passed: number; failed: number;
  created_at: string; started_at: string; finished_at: string;
  /** 031（US5）：仅失败重跑的来源批次（报告页互跳） */
  parent_batch_id?: number | null;
  parent_batch_name?: string | null;
  /** 042：因 Flaky 隔离而跳过的用例数 */
  quarantined_count?: number;
  /** 049：本批次是否由自动重试创建 */
  auto_retry?: boolean;
  /** 049：收尾时缓存的失败分类计数 */
  failure_summary?: {
    total?: number; passed?: number; failed?: number;
    kinds?: Record<string, number>; real_defects?: number;
  } | null;
  /** 051：并行/分片观测字段 */
  parallelism?: number | null;
  shard_count?: number | null;
  shard_plan?: Record<string, unknown> | null;
  browser?: string | null;
  device_profile?: Record<string, unknown> | null;
  runs: RunItem[];
}

const STATUS_COLORS: Record<string, string> = {
  pending: 'blue', running: 'blue', paused: 'orangered', passed: 'green',
  failed: 'red', skipped: 'orange', cancelled: 'gray', partial: 'orange',
  info: 'gray',
};

const Reports: React.FC = () => {
  const history = useHistory();
  const t = useLocale();

  const STATUS_LABELS: Record<string, string> = {
    pending: t['step.waiting'],
    running: t['running'],
    paused: t['paused'],
    passed: t['passed'],
    failed: t['failed'],
    cancelled: t['cancelled'],
    skipped: t['skipped'],
    info: t['info'],
  };

  // 049：失败类别展示口径（与后端 failure_triage.FAILURE_KINDS 对齐）
  const FAILURE_KIND_META: Record<string, { label: string; color: string }> = {
    env: { label: '环境', color: 'orange' },
    auth: { label: '鉴权', color: 'gold' },
    data: { label: '数据', color: 'cyan' },
    assertion: { label: '断言', color: 'red' },
    locator: { label: '定位', color: 'magenta' },
    script: { label: '脚本', color: 'purple' },
    unknown: { label: '未知', color: 'gray' },
  };

  const getStatusTag = (s: string, animated?: boolean) => (
    <Tag color={STATUS_COLORS[s] || 'blue'}>
      {animated ? <><IconLoading className={styles.iconMarginRight} />{STATUS_LABELS[s] || s}</> : STATUS_LABELS[s] || s}
    </Tag>
  );

  const getBatchStatusTag = (s: string, passed: number, total: number, failed = 0) => {
    if (s === 'running' || s === 'pending') {
      return <Tag color="blue"><IconLoading className={styles.iconMarginRight} />{t['running']}</Tag>;
    }
    if (s === 'paused') {
      return <Tag color="orangered">{t['paused']}</Tag>;
    }
    if (s === 'cancelled') return <Tag color="gray">{t['cancelled']}</Tag>;
    // 有通过也有失败 → 部分通过（优先于 status=failed，避免「全部失败」与汇总矛盾）
    if (s === 'partial' || (passed > 0 && failed > 0)) {
      return <Tag color="orange">{t['partial.passed']}</Tag>;
    }
    if (s === 'passed' || (total > 0 && passed === total)) return <Tag color="green">{t['all.passed']}</Tag>;
    if (s === 'failed') return <Tag color="red">{t['all.failed']}</Tag>;
    // 兜底：已完成数少于总数时仍视为运行中（避免误显示部分通过）
    if (total > 0 && passed + failed < total) {
      return <Tag color="blue"><IconLoading className={styles.iconMarginRight} />{t['running']}</Tag>;
    }
    if (total > 0) return <Tag color="red">{t['all.failed']}</Tag>;
    return <Tag color="gray">--</Tag>;
  };

  const [data, setData] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);
  const [detail, setDetail] = useState<BatchDetail | null>(null);
  const [detailVisible, setDetailVisible] = useState(false);
  // 031（US5）：仅失败重跑进行中
  const [rerunning, setRerunning] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  // 049：批次失败分类汇总（含自动重试批次）与详情内筛选
  const [detailSummary, setDetailSummary] = useState<{
    kinds?: Record<string, number>;
    real_defects?: number;
    retry_batch_id?: number | null;
    retry_batch_status?: string | null;
    auto_retry?: boolean;
  } | null>(null);
  const [kindFilter, setKindFilter] = useState('');
  const [selectedRun, setSelectedRun] = useState<RunItem | null>(null);
  const [runVisible, setRunVisible] = useState(false);
  const [expandedRuns, setExpandedRuns] = useState<Set<number>>(new Set());
  const [aiRuns, setAiRuns] = useState<Record<number, { analysis?: any; contract?: any; defect?: any; loading?: string }>>({});
  const [defectTexts, setDefectTexts] = useState<Record<number, string>>({});
  const [diagnosis, setDiagnosis] = useState<any>(null);
  const [diagnosisLoading, setDiagnosisLoading] = useState(false);
  const [pollingBatchId, setPollingBatchId] = useState<number | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const [compareVisible, setCompareVisible] = useState(false);
  const [compareA, setCompareA] = useState<number | undefined>();
  const [compareB, setCompareB] = useState<number | undefined>();
  const [compareResult, setCompareResult] = useState<any>(null);
  const [insightsVisible, setInsightsVisible] = useState(false);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [insightsData, setInsightsData] = useState<any>(null);
  const [globalProjectId] = useGlobalProject();

  const getCookie = (name: string) => {
    const match = document.cookie.match(new RegExp('(^| )' + name + '=([^;]+)'));
    return match ? match[2] : null;
  };

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const data = await apiRequest<{ items?: BatchItem[]; total?: number }>(
        { method: 'GET', url: '/api/reports/batches', params: { page, size: pageSize, ...(globalProjectId ? { project_id: globalProjectId } : {}) } },
        { showSuccess: false, showError: false }
      );
      setData(data.items || []);
      setTotal(data.total || 0);
    } catch {
      setData([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, globalProjectId]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  useEffect(() => {
    setPage(1);
  }, [globalProjectId]);

  const loadFailureSummary = (batchId: number) => {
    axios.get(`/api/reports/batches/${batchId}/failure-summary`)
      .then((res) => setDetailSummary(res.data))
      .catch(() => setDetailSummary(null));
  };

  const refreshBatchDetail = async (batchId: number) => {
    try {
      const updated = await apiRequest<BatchDetail>(
        { method: 'GET', url: `/api/reports/batches/${batchId}` },
        { showSuccess: false, showError: false }
      );
      setDetail(updated);
      // 暂停时仍轮询；终态才停，摘要只需在终态请求一次（运行中由本地 runs 现算）
      if (!['running', 'paused'].includes(updated.status)) {
        setPollingBatchId(null);
        loadFailureSummary(batchId);
      }
    } catch {
      setPollingBatchId(null);
    }
  };

  const handleBatchControl = async (batchId: number, action: 'pause' | 'resume' | 'stop') => {
    try {
      await apiRequest(
        { method: 'POST', url: `/api/reports/batches/${batchId}/${action}` },
        { showSuccess: false, showError: true }
      );
      const msgKey = action === 'pause' ? 'batch.pause.ok' : action === 'resume' ? 'batch.resume.ok' : 'batch.stop.ok';
      Message.success(t[msgKey]);
      await refreshBatchDetail(batchId);
      fetchData();
      if (action === 'resume') {
        setPollingBatchId(batchId);
      }
    } catch {
      Message.error(t['batch.control.failed']);
    }
  };

  useEffect(() => {
    if (pollingBatchId !== null) {
      const sessionId = getCookie('session_id');
      if (!sessionId) {
        setPollingBatchId(null);
        return;
      }

      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      // 同源 WebSocket 连接自动携带 cookie，不再通过 URL 传递 session_id
      const wsUrl = `${protocol}//${window.location.host}/ws/logs/${pollingBatchId}`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      let wsActive = true;

      ws.onopen = () => {
        wsActive = true;
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === 'run_complete' || msg.type === 'step_complete'
            || msg.type === 'batch_paused' || msg.type === 'batch_resumed'
            || msg.type === 'batch_cancelled') {
            refreshBatchDetail(pollingBatchId);
          }
        } catch { /* ignore parse errors */ }
      };

      ws.onclose = () => {
        wsActive = false;
        wsRef.current = null;
        if (pollingBatchId !== null) {
          pollRef.current = setInterval(() => {
            refreshBatchDetail(pollingBatchId);
          }, 3000);
        }
      };

      ws.onerror = () => {
        wsActive = false;
        wsRef.current = null;
        if (pollingBatchId !== null) {
          pollRef.current = setInterval(() => {
            refreshBatchDetail(pollingBatchId);
          }, 3000);
        }
      };
    }
    return () => {
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [pollingBatchId]);

  const viewBatch = async (batchId: number) => {
    setDetailLoading(true);
    setDetailVisible(true);
    setDetail(null);
    try {
      const res = await axios.get(`/api/reports/batches/${batchId}`);
      setDetail(res.data);
      setKindFilter('');
      loadFailureSummary(batchId);
      if (res.data.status === 'running') {
        setPollingBatchId(batchId);
      }
    } catch {
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  };

  /** 052：定位器自愈 —— 先只读分析，确认后清理学习定位器并重跑该用例。 */
  const handleSetVisualBaseline = async (run: RunItem) => {
    try {
      const data = await apiRequest<{ width?: number; height?: number }>(
        {
          method: 'POST',
          url: `/api/visual/cases/${run.case_id}/baseline`,
          data: { run_id: run.run_id },
        },
        { showSuccess: false }
      );
      Message.success(`已设为视觉基线${data?.width ? `（${data.width}×${data.height}）` : ''}`);
    } catch {
      // apiRequest 已提示
    }
  };

  const handleSelfHeal = async (run: RunItem) => {
    try {
      const res = await axios.get(`/api/reports/runs/${run.run_id}/self-heal`);
      const data = res.data || {};
      if (!data.can_auto_heal) {
        Message.info(data.suggestion || '该失败暂不支持自动自愈');
        return;
      }
      Modal.confirm({
        title: '定位器自愈',
        content: `将清理 ${data.candidates?.length || 0} 个过期定位器，并重跑「${run.case_name}」一次。`,
        okText: '清理并重跑',
        onOk: async () => {
          const out = await axios.post(`/api/reports/runs/${run.run_id}/self-heal`);
          const body = out.data || {};
          Message.success(`已清理 ${body.cleared || 0} 个定位器，重跑批次 #${body.retry_batch_id}`);
          if (detail) await viewBatch(detail.id);
        },
      });
    } catch (err: any) {
      Message.error(err?.response?.data?.detail || '自愈分析失败');
    }
  };

  /** 031（US5）：仅失败重跑 —— 用原批次失败用例创建新批次并直接打开其详情。 */
  const handleRerunFailed = async () => {
    if (!detail) return;
    setRerunning(true);
    try {
      const data = await apiRequest<{ batch_id: number; total: number; parent_batch_id: number }>(
        { method: 'POST', url: `/api/reports/batches/${detail.id}/rerun-failed` },
        { showSuccess: false, showError: true }
      );
      Message.success(t['batch.rerun_failed.ok'].replace('{total}', String(data.total)));
      setPollingBatchId(data.batch_id);
      await refreshBatchDetail(data.batch_id);
      fetchData();
    } catch {
      Message.error(t['batch.rerun_failed.failed']);
    } finally {
      setRerunning(false);
    }
  };

  /** 打开指定批次详情（供来源批次互跳） */
  const openBatchDetail = async (batchId: number) => {
    setDetailVisible(true);
    await refreshBatchDetail(batchId);
  };

  // 034：/reports?batch_id= 直达批次详情（对话运行卡片跳转）
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const bid = Number(params.get('batch_id'));
    if (Number.isFinite(bid) && bid > 0) {
      openBatchDetail(bid);
      window.history.replaceState({}, '', window.location.pathname);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleCloseDetail = () => {
    setDetailVisible(false);
    setPollingBatchId(null);
    setDetail(null);
    setDetailSummary(null);
    setKindFilter('');
  };

  const viewRun = (run: RunItem) => {
    setSelectedRun(run);
    setRunVisible(true);
  };

  const toggleRun = (runId: number) => {
    setExpandedRuns((prev) => {
      const next = new Set(prev);
      if (next.has(runId)) next.delete(runId);
      else next.add(runId);
      return next;
    });
  };

  const runAi = async (run: RunItem, kind: 'analysis' | 'contract' | 'defect') => {
    const runId = run.run_id;
    const isApi = run.case_kind === 'api' || run.steps?.some((s: StepDetail) => (s as any).request);
    setAiRuns((prev) => ({ ...prev, [runId]: { ...prev[runId], loading: kind } }));
    try {
      if (kind === 'defect') {
        const res = await axios.post('/api/quality/defect-reports', {
          project_id: detail?.project_id,
          run_id: runId,
        });
        setAiRuns((prev) => ({ ...prev, [runId]: { ...prev[runId], defect: res.data, loading: undefined } }));
        setDefectTexts((prev) => ({ ...prev, [runId]: res.data?.result?.markdown || '' }));
        return;
      }
      const url = kind === 'analysis'
        ? (isApi ? '/api/api-test/ai/analyze-failure' : '/api/quality/failure-analysis')
        : '/api/api-test/ai/check-contract';
      const res = await axios.post(url, { run_id: runId });
      setAiRuns((prev) => ({ ...prev, [runId]: { ...prev[runId], [kind]: res.data, loading: undefined } }));
    } catch (err: any) {
      Message.error(err?.response?.data?.detail || 'AI 分析失败');
      setAiRuns((prev) => ({ ...prev, [runId]: { ...prev[runId], loading: undefined } }));
    }
  };

  const handleDiagnosis = async (run: RunItem) => {
    setDiagnosisLoading(true);
    try {
      const res = await axios.get(`/api/reports/runs/${run.run_id}/diagnosis`);
      setDiagnosis(res.data);
    } catch (err: any) {
      Message.error(err?.response?.data?.detail || 'AI 诊断失败');
    } finally {
      setDiagnosisLoading(false);
    }
  };

  const openInsights = async () => {
    if (!detail) return;
    setInsightsVisible(true);
    setInsightsLoading(true);
    try {
      const res = await axios.post('/api/quality/insights', {
        project_id: detail.project_id,
        days: 14,
      });
      setInsightsData(res.data);
    } catch (err: any) {
      Message.error(err?.response?.data?.detail || '失败洞察生成失败');
      setInsightsData(null);
    } finally {
      setInsightsLoading(false);
    }
  };

  const handleExport = async (batchId: number, batchName: string) => {
    try {
      const res = await axios.get(`/api/reports/batches/${batchId}/export`, {
        responseType: 'blob',
      });
      const blob = new Blob([res.data], { type: 'text/html;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const safeName = (batchName || String(batchId)).replace(/[\\/:*?"<>|]+/g, '_');
      a.download = `report_${safeName}.html`;
      a.click();
      URL.revokeObjectURL(url);
    } catch { Message.error(t['export.failed']); }
  };

  const handleDelete = (batchId: number, batchName: string) => {
    Modal.confirm({
      title: t['confirm.delete.item'],
      content: `${t['delete']} "${batchName}"?`,
      okText: t['delete'],
      cancelText: t['cancel'],
      okButtonProps: { status: 'danger' },
      onOk: async () => {
        try {
          await axios.delete(`/api/reports/batches/${batchId}`);
          Message.success(t['deleted']);
          fetchData();
        } catch { Message.error(t['delete.failed']); }
      },
    });
  };

  const columns = [
    { title: t['batch'], dataIndex: 'name', width: 200, ellipsis: true },
    { title: t['project'], dataIndex: 'project_name', width: 150, ellipsis: true },
    {
      title: '类型', width: 100,
      render: (_: unknown, r: BatchItem) => {
        const kinds = r.case_kinds || [];
        if (kinds.length === 0) return <span className={styles.resultMeta}>--</span>;
        if (kinds.length > 1) return <Tag color="orange">混合</Tag>;
        return kinds[0] === 'api'
          ? <Tag color="purple">接口</Tag>
          : kinds[0] === 'ui'
            ? <Tag color="arcoblue">UI</Tag>
            : <Tag color="gray">功能</Tag>;
      },
    },
    {
      title: t['status'], width: 120,
      render: (_: unknown, r: BatchItem) => getBatchStatusTag(r.status, r.passed, r.total_cases, r.failed),
    },
    {
      title: t['result'], width: 180,
      render: (_: unknown, r: BatchItem) => (
        <span>
          <Tag color="green">{t['passed'] + ' ' + r.passed}</Tag>
          <Tag color="red" className={styles.tagMarginLeft}>{t['failed'] + ' ' + r.failed}</Tag>
          <span className={styles.resultMeta}>{`/ ${r.total_cases} ${t['case.count']}`}</span>
        </span>
      ),
    },
    { title: t['exec.time'], dataIndex: 'created_at', width: 180,
      render: (v: string) => v ? new Date(v).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '--' },
    { title: t['executor'], dataIndex: 'triggered_by', width: 120, ellipsis: true,
      render: (v: string | undefined) => v || '--' },
    {
      title: t['actions'], width: 280,
      render: (_: unknown, r: BatchItem) => (
        <Space>
          <Button type="primary" size="small" icon={<IconEye />} onClick={() => viewBatch(r.id)}>
            {t['detail']}
          </Button>
          <Button size="small" icon={<IconDownload />} onClick={() => handleExport(r.id, r.name)}>
            {t['export']}
          </Button>
          <Button size="small" status="danger" icon={<IconDelete />} onClick={() => handleDelete(r.id, r.name)}>
            {t['delete']}
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Card className={styles['card-full']}>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginBottom: 12 }}>
          <Button onClick={() => history.push('/quality?tab=flaky')}>Flaky 隔离</Button>
          <Button onClick={() => { setCompareVisible(true); setCompareResult(null); }}>对比批次</Button>
        </div>
        <Spin loading={loading} className={styles['spin-full']}>
          <Table
            columns={columns} data={data} rowKey="id" stripe
            scroll={{ x: 900 }}
            pagination={{
              total, current: page, pageSize,
              onChange: (p, ps) => { setPage(p); setPageSize(ps); },
              showTotal: true,
              sizeOptions: [20, 50, 100],
              sizeCanChange: true,
            }}
          />
        </Spin>
      </Card>

      {/* Batch Detail Modal */}
      <Modal
        visible={detailVisible} onCancel={handleCloseDetail}
        title={
          detail
            ? t['batch.detail'].replace('{name}', String(detail.name || detail.id))
            : t['loading']
        }
        footer={
          <Space>
            {detail && (
              <Button
                icon={<IconMessage />}
                onClick={() => {
                  const bid = detail.id;
                  window.location.href = `/chat?batch_id=${bid}&prompt=${encodeURIComponent(`请分析批次 #${bid} 的失败原因`)}`;
                }}
              >
                在对话中分析
              </Button>
            )}
            {detail?.status === 'running' && (
              <>
                <Button onClick={() => handleBatchControl(detail.id, 'pause')}>{t['batch.pause']}</Button>
                <Button status="danger" onClick={() => handleBatchControl(detail.id, 'stop')}>{t['batch.stop']}</Button>
              </>
            )}
            {detail && (detail.status === 'passed' || detail.status === 'failed' || detail.status === 'partial' || detail.status === 'cancelled') && (detail.failed ?? 0) > 0 && (
              <Button type="primary" status="warning" onClick={handleRerunFailed} loading={rerunning}>
                {t['batch.rerun_failed']}
              </Button>
            )}
            {detail?.status === 'paused' && (
              <>
                <Button type="primary" onClick={() => handleBatchControl(detail.id, 'resume')}>{t['batch.resume']}</Button>
                <Button status="danger" onClick={() => handleBatchControl(detail.id, 'stop')}>{t['batch.stop']}</Button>
              </>
            )}
            {detail && (
              <Button onClick={openInsights} loading={insightsLoading}>失败洞察</Button>
            )}
            <Button onClick={handleCloseDetail}>{t['close']}</Button>
          </Space>
        }
        className={styles.modalWide}
      >
        <Spin loading={detailLoading}>
          {detail && (
            <div>
              <Descriptions
                column={3}
                data={[
                  { label: t['project'], value: detail.project_name },
                  { label: t['status'], value: getBatchStatusTag(detail.status, detail.passed, detail.total_cases, detail.failed) },
                  { label: t['case.count'], value: detail.total_cases },
                  ...(detail.quarantined_count
                    ? [{ label: '已隔离跳过', value: detail.quarantined_count }]
                    : []),
                  ...(detail.parent_batch_id
                    ? [{
                        label: t['batch.source_batch'],
                        value: (
                          <a onClick={() => openBatchDetail(Number(detail.parent_batch_id))}>
                            {detail.parent_batch_name || `#${detail.parent_batch_id}`}
                          </a>
                        ),
                      }]
                    : []),
                  { label: t['passed'], value: detail.passed },
                  { label: t['failed'], value: detail.failed },
                  { label: t['start.time'], value: detail.started_at ? new Date(detail.started_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '--' },
                ]}
                className={styles.descriptionsMargin}
              />

              {(() => {
                const localCounts: Record<string, number> = {};
                (detail.runs || []).forEach((r) => {
                  if (r.status !== 'failed') return;
                  const k = r.failure_kind || 'unknown';
                  localCounts[k] = (localCounts[k] || 0) + 1;
                });
                const remoteKinds = detailSummary?.kinds;
                const counts = remoteKinds && Object.keys(remoteKinds).length
                  ? remoteKinds
                  : localCounts;
                const entries = Object.entries(counts).filter(([, n]) => Number(n) > 0);
                const retryId = detailSummary?.retry_batch_id || null;
                if (!entries.length && !detail.auto_retry && !retryId) return null;
                return (
                  <div style={{ margin: '0 0 12px', display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
                    <span className={styles.resultMeta}>失败分类：</span>
                    {entries.map(([kind, count]) => (
                      <Tag key={kind} size="small" color={FAILURE_KIND_META[kind]?.color || 'gray'}>
                        {`${FAILURE_KIND_META[kind]?.label || kind} ${count}`}
                      </Tag>
                    ))}
                    {detailSummary?.real_defects ? (
                      <Tag size="small" color="red">{`真实缺陷 ${detailSummary.real_defects}`}</Tag>
                    ) : null}
                    {detail.auto_retry ? <Tag size="small" color="green">环境重试批次</Tag> : null}
                    {detail.parallelism && detail.parallelism > 1 ? (
                      <Tag size="small" color="arcoblue">{`并发 ×${detail.parallelism}`}</Tag>
                    ) : null}
                    {detail.shard_count && detail.shard_count > 1 ? (
                      <Tag size="small" color="cyan">{`分片 ${detail.shard_count}`}</Tag>
                    ) : null}
                    {detail.browser ? <Tag size="small" color="purple">{`浏览器 ${detail.browser}`}</Tag> : null}
                    {detail.device_profile?.preset ? (
                      <Tag size="small" color="magenta">{`设备 ${String(detail.device_profile.preset)}`}</Tag>
                    ) : null}
                    {retryId ? (
                      <a onClick={() => openBatchDetail(Number(retryId))}>{`查看重试批次 #${retryId}`}</a>
                    ) : null}
                  </div>
                );
              })()}

              {detail.runs && detail.runs.length > 0 ? (
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <h4 className={styles['run-section-title']}>{t['case.steps']}</h4>
                    <Select
                      allowClear
                      size="small"
                      placeholder="按失败类别筛选"
                      style={{ width: 160 }}
                      value={kindFilter || undefined}
                      onChange={(v) => setKindFilter(String(v || ''))}
                      options={Object.entries(FAILURE_KIND_META).map(([value, meta]) => ({ value, label: meta.label }))}
                    />
                  </div>
                  {kindFilter && detail.runs.filter((r) => (r.failure_kind || 'unknown') === kindFilter).length === 0 ? (
                    <Empty description="没有该失败类别的用例" />
                  ) : null}
                  {(kindFilter
                    ? detail.runs.filter((r) => (r.failure_kind || 'unknown') === kindFilter)
                    : detail.runs
                  ).map((run) => {
                    const expanded = expandedRuns.has(run.run_id);
                    const isRunning = run.status === 'running';
                    return (
                    <Card key={run.run_id} className={`${styles['batch-card']} ${styles.runCardBody}`} style={{
                      borderLeft: `3px solid ${
                        run.status === 'passed' ? 'var(--color-success-6)' :
                        run.status === 'failed' ? 'var(--color-danger-6)' :
                        run.status === 'running' ? 'var(--color-primary-6)' :
                        'var(--color-border-2)'
                      }`,
                    }}
                    >
                      <div className={styles['batch-header']}
                        onClick={() => toggleRun(run.run_id)}
                        role="button" tabIndex={0}
                        onKeyDown={(e) => e.key === 'Enter' && toggleRun(run.run_id)}
                      >
                        {expanded ? <IconDown /> : <IconRight />}
                        <span className={styles['batch-name']}>{run.case_name}</span>
                        {run.case_kind ? (
                          <Tag color={run.case_kind === 'api' ? 'purple' : run.case_kind === 'ui' ? 'arcoblue' : 'gray'} size="small">
                            {run.case_kind === 'api' ? '接口' : run.case_kind === 'ui' ? 'UI' : '功能'}
                          </Tag>
                        ) : null}
                        {run.dataset_group ? (
                          <Tag color="arcoblue" size="small">
                            {`第 ${run.dataset_group} 组`}
                          </Tag>
                        ) : null}
                        {run.worker_label ? (
                          <Tag size="small" color="gray">{run.worker_label}</Tag>
                        ) : null}
                        {run.visual_diff ? (
                          <Tooltip content={`阈值 ${(run.visual_diff.threshold * 100).toFixed(1)}%`}>
                            <Tag color={run.visual_diff.passed ? 'green' : 'orange'} size="small">
                              {`视觉差异 ${(run.visual_diff.ratio * 100).toFixed(1)}%`}
                            </Tag>
                          </Tooltip>
                        ) : null}
                        {run.visual_diff?.diff_image_path ? (
                          <a
                            href={`/api/visual/runs/${run.id}/diff`}
                            target="_blank"
                            rel="noreferrer"
                            style={{ marginLeft: 6, fontSize: 12 }}
                          >
                            差异图
                          </a>
                        ) : null}
                        {run.failure_kind ? (
                          <Tooltip content={run.failure_reason || `失败类别：${FAILURE_KIND_META[run.failure_kind]?.label || run.failure_kind}`}>
                            <Tag color={FAILURE_KIND_META[run.failure_kind]?.color || 'gray'} size="small">
                              {FAILURE_KIND_META[run.failure_kind]?.label || run.failure_kind}
                            </Tag>
                          </Tooltip>
                        ) : null}
                        {getStatusTag(run.status, isRunning)}
                        <Button
                          size="mini"
                          type="text"
                          style={{ marginLeft: 6 }}
                          onClick={(e) => { e.stopPropagation(); viewRun(run); }}
                        >
                          详情
                        </Button>
                        <span className={styles['batch-time']}>
                          {run.status === 'running' ? t['step.executing'] : run.duration ? `${run.duration.toFixed(1)}s` : ''}
                          {!isRunning && run.steps?.length ? ` · ${t['steps'].replace('{count}', String(run.steps.length))}` : ''}
                        </span>
                      </div>
                      {expanded && (
                        <div style={{ margin: '8px 0 4px 24px' }}>
                          <Space size="small">
                            {run.status === 'failed' && (
                              <Button size="mini" loading={aiRuns[run.run_id]?.loading === 'analysis'}
                                onClick={() => runAi(run, 'analysis')}>
                                AI 分析失败原因
                              </Button>
                            )}
                            {run.status === 'failed' && (
                              <Button size="mini" onClick={() => handleSelfHeal(run)}>
                                定位器自愈
                              </Button>
                            )}
                            {run.status === 'failed' && (
                              <Button size="mini" loading={diagnosisLoading} onClick={() => handleDiagnosis(run)}>
                                AI 诊断
                              </Button>
                            )}
                            <Button size="mini" onClick={async () => {
                              try {
                                const res = await axios.get(`/api/reports/runs/${run.run_id}/evidence`, { responseType: 'blob' });
                                const url = URL.createObjectURL(res.data as Blob);
                                const link = document.createElement('a');
                                link.href = url;
                                link.download = `run-${run.run_id}-evidence.zip`;
                                link.click();
                                URL.revokeObjectURL(url);
                              } catch (e: unknown) {
                                const err = e as { response?: { data?: { detail?: string } } };
                                Message.error(err.response?.data?.detail || '证据包下载失败');
                              }
                            }}>
                              证据包
                            </Button>
                            {run.status === 'passed' && run.case_id ? (
                              <Button size="mini" onClick={() => handleSetVisualBaseline(run)}>
                                设为视觉基线
                              </Button>
                            ) : null}
                            {run.status === 'failed' && (
                              <Button size="mini" loading={aiRuns[run.run_id]?.loading === 'defect'}
                                onClick={() => runAi(run, 'defect')}>
                                生成缺陷报告
                              </Button>
                            )}
                            {run.steps?.some((s: StepDetail) => (s as any).request) && (
                              <Button size="mini" loading={aiRuns[run.run_id]?.loading === 'contract'}
                                onClick={() => runAi(run, 'contract')}>
                                契约检测
                              </Button>
                            )}
                          </Space>
                          {aiRuns[run.run_id]?.analysis && (
                            <Card size="small" style={{ marginTop: 8 }} title="AI 失败归因"
                              extra={<Tag color={aiRuns[run.run_id].analysis.stale ? 'orange' : 'green'}>
                                {aiRuns[run.run_id].analysis.stale ? '可能过期' : '已生成'}
                              </Tag>}>
                              <div style={{ fontSize: 13 }}>
                                <b>根因：</b>{aiRuns[run.run_id].analysis.result?.root_cause || '--'}
                              </div>
                              <div style={{ fontSize: 13, marginTop: 4 }}>
                                {aiRuns[run.run_id].analysis.result?.summary}
                              </div>
                              {(aiRuns[run.run_id].analysis.result?.suggestions || []).length > 0 && (
                                <ul style={{ margin: '6px 0 0 18px', fontSize: 13 }}>
                                  {(aiRuns[run.run_id].analysis.result.suggestions || []).map((s: any, i: number) => (
                                    <li key={i}>
                                      {s.action || s.summary || JSON.stringify(s)}
                                      {s.detail ? `：${s.detail}` : ''}
                                    </li>
                                  ))}
                                </ul>
                              )}
                              {(aiRuns[run.run_id].analysis.result?.evidence || []).length > 0 && (
                                <div style={{ marginTop: 6, fontSize: 12, color: 'var(--color-text-3)' }}>
                                  {aiRuns[run.run_id].analysis.result.evidence.map((e: any, i: number) => (
                                    <div key={i}>证据{i + 1}：{e.ref || e.source} — {e.quote || e.detail || ''}</div>
                                  ))}
                                </div>
                              )}
                            </Card>
                          )}
                          {aiRuns[run.run_id]?.contract && (
                            <Card size="small" style={{ marginTop: 8 }} title="契约检测"
                              extra={<Tag color={aiRuns[run.run_id].contract.result?.breaking ? 'red' : 'green'}>
                                {aiRuns[run.run_id].contract.result?.breaking ? '破坏性' : '兼容'}
                              </Tag>}>
                              <div style={{ fontSize: 13 }}>{aiRuns[run.run_id].contract.result?.summary}</div>
                              {(aiRuns[run.run_id].contract.result?.findings || []).map((f: any, i: number) => (
                                <div key={i} style={{ fontSize: 12, marginTop: 4 }}>
                                  {f.path}：期望 {String(f.expected)}，实际 {String(f.actual)}（{f.kind}）
                                </div>
                              ))}
                            </Card>
                          )}
                          {aiRuns[run.run_id]?.defect && (
                            <Card size="small" style={{ marginTop: 8 }} title="缺陷报告草稿"
                              extra={
                                <Space size="mini">
                                  <Button size="mini" onClick={async () => {
                                    try {
                                      await navigator.clipboard.writeText(defectTexts[run.run_id] || '');
                                      Message.success('已复制 Markdown');
                                    } catch { Message.error('复制失败'); }
                                  }}>复制 Markdown</Button>
                                  <Button size="mini" onClick={() => {
                                    const a = document.createElement('a');
                                    a.href = `/api/quality/defect-reports/${aiRuns[run.run_id].defect.analysis_id}/evidence.zip`;
                                    a.download = `defect_${run.run_id}.zip`;
                                    a.click();
                                  }}>下载证据包</Button>
                                </Space>
                              }>
                              <Input.TextArea
                                value={defectTexts[run.run_id] ?? ''}
                                onChange={(v) => setDefectTexts((prev) => ({ ...prev, [run.run_id]: v }))}
                                autoSize={{ minRows: 8, maxRows: 20 }}
                              />
                            </Card>
                          )}
                        </div>
                      )}
                      {expanded && run.dataset_row && (
                        <div style={{ fontSize: 12, color: 'var(--color-text-3)', margin: '4px 0 8px 24px' }}>
                          {`数据：${Object.entries(run.dataset_row).map(([k, v]) => `${k}=${String(v)}`).join(' · ')}`}
                        </div>
                      )}
                      {expanded && run.steps && run.steps.length > 0 && (
                        <div className={styles.stepTopMargin}>
                          {run.steps.map((step: StepDetail, idx: number) => (
                            <Card key={idx} className={`${styles['step-card']}${step.success === undefined && isRunning ? ` ${styles['step-dimmed']}` : ''} ${styles.stepCardBody}`}
                            >
                              <div className={styles['step-header']}>
                                <Tag className={styles.stepIndexTag}>
                                  {step.step_number || idx + 1}
                                </Tag>
                                <span className={styles['step-description']}>
                                  {renderEvidenceLinks(step.original_description || step.description)}
                                </span>
                                {step.status
                                  ? getStatusTag(step.status === 'skipped' ? 'skipped' : step.status === 'info' ? 'info' : step.success ? 'passed' : 'failed')
                                  : step.success !== undefined
                                    ? getStatusTag(step.success ? 'passed' : 'failed')
                                    : isRunning
                                      ? <Tag color="blue"><IconLoading className={styles.iconMarginRightSmall} />{t['step.waiting']}</Tag>
                                      : getStatusTag('failed')
                                }
                              </div>
                              {step.error && (
                                <div className={styles['step-error']}>
                                  {step.error}
                                </div>
                              )}
                              {step.action && (
                                <div className={styles['step-detail']}>
                                  &gt; {step.action}
                                </div>
                              )}
                              {step.screenshot_path && (
                                <div className={styles.screenshotWrapper}>
                                  <img
                                    src={`/${step.screenshot_path}`}
                                    alt={t['screenshot'].replace('{num}', String(step.step_number ?? ''))}
                                    className={styles['step-screenshot']}
                                  />
                                </div>
                              )}
                              <ApiStepDetail step={step} />
                            </Card>
                          ))}
                        </div>
                      )}
                      {expanded && (!run.steps || run.steps.length === 0) && (
                        <div className={styles.stepEmptyText}>
                          {isRunning ? t['step.executing'] : t['no.steps']}
                        </div>
                      )}
                    </Card>
                    );
                  })}
                </div>
              ) : (
                <div className={styles['no-data']}>{t['no.runs']}</div>
              )}
            </div>
          )}
        </Spin>
      </Modal>

      {/* Run Detail Modal */}
      <RunDetail
        visible={runVisible}
        run={selectedRun}
        projectId={globalProjectId || null}
        onClose={() => setRunVisible(false)}
      />

      <Modal title="失败洞察" visible={insightsVisible} onCancel={() => setInsightsVisible(false)} footer={null} style={{ width: 1000 }}>
        <Spin loading={insightsLoading}>
          {insightsData?.result ? (
            <div>
              <div style={{ fontSize: 13, marginBottom: 8 }}>
                窗口 {insightsData.result.window_days} 天 · 失败 {insightsData.result.total_failures} 次 ·
                {insightsData.result.ai_available ? ' AI 已解释' : ' 仅确定性统计'}
              </div>
              <div style={{ fontWeight: 600, margin: '10px 0 6px' }}>问题组（相同失败签名 ≥2 次）</div>
              <Table
                rowKey="signature"
                size="small"
                pagination={false}
                data={insightsData.result.groups || []}
                columns={[
                  { title: '问题', dataIndex: 'title', render: (_: any, r: any) => r.title || r.summary },
                  { title: '类型', dataIndex: 'kind_hint', width: 110 },
                  { title: '运行数', dataIndex: 'run_count', width: 80 },
                  { title: '用例数', width: 80, render: (_: any, r: any) => (r.case_ids || []).length },
                  { title: '建议', dataIndex: 'next_action', width: 240 },
                ]}
              />
              <div style={{ fontWeight: 600, margin: '14px 0 6px' }}>单次失败（新出现/未聚类）</div>
              <Table
                rowKey="run_id"
                size="small"
                pagination={{ pageSize: 8 }}
                data={insightsData.result.singletons || []}
                columns={[
                  { title: '运行', dataIndex: 'run_id', width: 80 },
                  { title: '用例', dataIndex: 'case_id', width: 80 },
                  { title: '摘要', dataIndex: 'summary' },
                  { title: '类型', dataIndex: 'kind_hint', width: 110 },
                ]}
              />
              <div style={{ fontWeight: 600, margin: '14px 0 6px' }}>Flaky 用例</div>
              <Table
                rowKey="case_id"
                size="small"
                pagination={false}
                data={insightsData.result.flaky || []}
                columns={[
                  { title: '用例', dataIndex: 'case_id', width: 80 },
                  { title: '运行数', dataIndex: 'runs', width: 80 },
                  { title: '通过率', dataIndex: 'pass_rate', width: 90 },
                  { title: '最近失败', dataIndex: 'last_failed_at' },
                ]}
              />
            </div>
          ) : (
            <div style={{ color: 'var(--color-text-3)' }}>暂无失败数据</div>
          )}
        </Spin>
      </Modal>


      <Modal title="AI 失败诊断" visible={!!diagnosis} onCancel={() => setDiagnosis(null)} footer={null} style={{ width: 760 }}>
        {diagnosis && (
          <div>
            <Space style={{ marginBottom: 10 }}>
              <Tag color="purple">置信度 {Math.round((diagnosis.confidence || 0) * 100)}%</Tag>
              <Tag>{diagnosis.source === 'llm' ? 'LLM' : '规则回退'}</Tag>
              {diagnosis.needs_human ? <Tag color="orange">建议人工确认</Tag> : null}
            </Space>
            <Descriptions column={1} data={[
              { label: '分类', value: diagnosis.category },
              { label: '结论', value: diagnosis.summary },
              { label: '根因', value: diagnosis.root_cause },
              { label: '建议', value: (diagnosis.suggestions || []).map((x: string, i: number) => <div key={i}>· {x}</div>) },
            ]} />
            {(diagnosis.warnings || []).length ? (
              <div style={{ color: 'var(--color-text-3)', marginTop: 8 }}>{diagnosis.warnings.join('; ')}</div>
            ) : null}
          </div>
        )}
      </Modal>

      {/* Compare Modal */}
      <Modal title="报告对比" visible={compareVisible} onCancel={() => setCompareVisible(false)} footer={null}>
        <Space style={{ marginBottom: 16 }}>
          <Select placeholder="批次 A" style={{ width: 200 }} value={compareA} onChange={setCompareA}>
            {data.map((b: any) => <Select.Option key={b.id} value={b.id}>{b.name}</Select.Option>)}
          </Select>
          <Select placeholder="批次 B" style={{ width: 200 }} value={compareB} onChange={setCompareB}>
            {data.map((b: any) => <Select.Option key={b.id} value={b.id}>{b.name}</Select.Option>)}
          </Select>
          <Button type="primary" onClick={async () => {
            if (!compareA || !compareB) return;
            try {
              const r = await axios.post(`/api/reports/compare?batch_a=${compareA}&batch_b=${compareB}`);
              setCompareResult(r.data);
            } catch { Message.error('对比失败'); }
          }}>对比</Button>
        </Space>
        {compareResult && (
          <Descriptions column={2} data={[
            { label: '批次 A', value: `${compareResult.a.name} (${compareResult.a.status})` },
            { label: '批次 B', value: `${compareResult.b.name} (${compareResult.b.status})` },
            { label: '通过 diff', value: <span style={{ color: (compareResult.passed_diff || 0) >= 0 ? 'green' : 'red' }}>{compareResult.passed_diff}</span> },
            { label: '失败 diff', value: <span style={{ color: (compareResult.failed_diff || 0) <= 0 ? 'green' : 'red' }}>{compareResult.failed_diff}</span> },
          ]} />
        )}
      </Modal>
    </div>
  );
};

export default Reports;
