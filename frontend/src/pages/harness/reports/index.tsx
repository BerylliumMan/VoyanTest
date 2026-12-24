import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Input, Message, Modal, Table, Tooltip } from '@arco-design/web-react';
import {
  IconCopy,
  IconExclamationCircle,
  IconLink,
  IconRefresh,
  IconRobot,
  IconThunderbolt,
} from '@arco-design/web-react/icon';
import { useHarness } from '../shell/context';
import {
  AiDigest,
  EmptyState,
  HarnessPanel,
  LoadingBlock,
} from '../shell/shared';
import {
  type BatchItem,
  type ReportDetail,
  type RunItem,
  STATUS_LABEL,
  analyzeReport,
  createSession,
  errorMessage,
  fetchReport,
  fetchReports,
  fmtDuration,
  shareReport,
} from '../api';
import pageStyles from '../pages.module.less';
import styles from './report.module.less';

const TERMINAL = new Set(['passed', 'partial', 'failed', 'cancelled']);

const STATUS_FILTERS = [
  { key: '', label: '全部' },
  { key: 'failed', label: '失败' },
  { key: 'passed', label: '通过' },
  { key: 'running', label: '运行中' },
];

function statusTone(status?: string | null): string {
  switch (status) {
    case 'passed':
      return pageStyles.tagGreen;
    case 'failed':
      return pageStyles.tagRed;
    case 'partial':
      return pageStyles.tagBlue;
    case 'running':
      return pageStyles.tagBlue;
    case 'queued':
      return pageStyles.tagSlate;
    case 'cancelled':
      return pageStyles.tagSlate;
    default:
      return pageStyles.tagSlate;
  }
}

function runTone(run: RunItem): string {
  if (run.status === 'passed') return pageStyles.tagGreen;
  if (run.status === 'failed') return pageStyles.tagRed;
  if (run.status === 'running') return pageStyles.tagBlue;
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
  return kind ? map[kind] || kind : '未知';
}

function passRate(detail: ReportDetail | null): number {
  if (!detail) return 0;
  const total = Number(detail.total_cases ?? 0);
  if (!total) return 0;
  return Math.round((Number(detail.passed ?? 0) / total) * 100);
}

/* ───────────────────────── 分享弹层 ───────────────────────── */

function ShareModal({
  info,
  onClose,
}: {
  info: { batchId: number; url: string; pdfUrl: string; token: string } | null;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState('');
  if (!info) return null;
  const copy = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
      Message.success('已复制到剪贴板');
      window.setTimeout(() => setCopied(''), 1600);
    } catch {
      Message.warning('复制失败，请手动选择复制');
    }
  };
  return (
    <Modal
      visible={Boolean(info)}
      title={`分享报告 · 批次 #${info.batchId}`}
      onCancel={onClose}
      footer={null}
      unmountOnExit
      style={{ width: 600 }}
    >
      <div className={styles.shareBody}>
        <div className={styles.shareHint}>
          <IconLink /> 只读链接可在未登录浏览器打开；已有分享链接会复用，不会重复生成。
        </div>
        <div className={styles.shareRow}>
          <div className={styles.shareLabel}>只读报告（HTML）</div>
          <div className={styles.shareLine}>
            <Input value={info.url} readOnly />
            <button type="button" className={pageStyles.actionBtn} onClick={() => copy('html', info.url)}>
              <IconCopy /> {copied === 'html' ? '已复制' : '复制'}
            </button>
            <a className={pageStyles.actionBtn} href={info.url} target="_blank" rel="noreferrer">
              打开
            </a>
          </div>
        </div>
        <div className={styles.shareRow}>
          <div className={styles.shareLabel}>PDF 报告</div>
          <div className={styles.shareLine}>
            <Input value={info.pdfUrl} readOnly />
            <button type="button" className={pageStyles.actionBtn} onClick={() => copy('pdf', info.pdfUrl)}>
              <IconCopy /> {copied === 'pdf' ? '已复制' : '复制'}
            </button>
            <a className={pageStyles.actionBtn} href={info.pdfUrl} target="_blank" rel="noreferrer">
              打开
            </a>
          </div>
        </div>
        <div className={styles.shareFoot}>分享链接含访问令牌，请勿公开转发给无关人员。</div>
      </div>
    </Modal>
  );
}

/* ───────────────────────── 主页面 ───────────────────────── */

export default function ReportsPage() {
  const { projectId, navigate, refreshOverview } = useHarness();
  const location = useLocation();

  const [items, setItems] = useState<BatchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState('');
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState('');

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ReportDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [shareLoading, setShareLoading] = useState(false);
  const [shareInfo, setShareInfo] = useState<{ batchId: number; url: string; pdfUrl: string; token: string } | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [digestKey, setDigestKey] = useState(0);
  const [now, setNow] = useState(Date.now());

  const queryApplied = useRef(false);

  const loadList = useCallback(async () => {
    if (!projectId) {
      setItems([]);
      setTotal(0);
      return;
    }
    setListLoading(true);
    setListError('');
    try {
      const res = await fetchReports({
        project_id: projectId,
        page,
        size: 20,
        ...(statusFilter ? { status: statusFilter } : {}),
      });
      setItems(res.items || []);
      setTotal(Number(res.total ?? 0));
    } catch (e) {
      setListError(errorMessage(e));
    } finally {
      setListLoading(false);
    }
  }, [projectId, page, statusFilter]);

  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    setPage(1);
    setSelectedId(null);
    setDetail(null);
    queryApplied.current = false;
  }, [projectId, statusFilter]);

  /* 自动选中：URL ?batch= 优先，否则第一条 */
  useEffect(() => {
    if (!items.length) return;
    if (queryApplied.current) return;
    const q = new URLSearchParams(location.search);
    const bid = q.get('batch');
    if (bid && /^\d+$/.test(bid)) {
      setSelectedId(Number(bid));
      queryApplied.current = true;
      return;
    }
    if (selectedId == null) {
      const first = Number(items[0].id ?? items[0].batch_id);
      if (Number.isFinite(first)) setSelectedId(first);
    }
  }, [items, selectedId, location.search]);

  /* 有 ?batch 但不在当前页时，直接拉详情 */
  useEffect(() => {
    const q = new URLSearchParams(location.search);
    const bid = q.get('batch');
    if (bid && /^\d+$/.test(bid) && selectedId == null) {
      setSelectedId(Number(bid));
      queryApplied.current = true;
    }
  }, [location.search, selectedId]);

  const loadDetail = useCallback(async (id: number, silent = false) => {
    if (!silent) setDetailLoading(true);
    setDetailError('');
    try {
      const d = await fetchReport(id);
      setDetail(d);
    } catch (e) {
      if (!silent) setDetailError(errorMessage(e));
    } finally {
      if (!silent) setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedId == null) {
      setDetail(null);
      return undefined;
    }
    loadDetail(selectedId);
    const t = window.setInterval(() => {
      setNow(Date.now());
      // 仅当列表里该批次仍在运行时轻量刷新
      const row = items.find((b) => Number(b.id ?? b.batch_id) === selectedId);
      if (row && !TERMINAL.has(String(row.status || ''))) {
        loadDetail(selectedId, true);
      }
    }, 3000);
    return () => window.clearInterval(t);
  }, [selectedId, loadDetail, items]);

  const selectedItem = useMemo(() => items.find((b) => Number(b.id ?? b.batch_id) === selectedId) || null, [items, selectedId]);

  const refreshAll = () => {
    loadList();
    if (selectedId != null) loadDetail(selectedId);
    refreshOverview();
    setDigestKey((k) => k + 1);
  };

  const handleSelect = (id: number) => {
    setSelectedId(id);
    setDetail(null);
  };

  const handleAnalyze = async () => {
    if (selectedId == null) return;
    setAnalysisLoading(true);
    try {
      const res = await analyzeReport(selectedId, true);
      const analysis = res?.analysis || res;
      setDetail((prev) => (prev ? { ...prev, analysis } : prev));
      Message.success(analysis?.source === 'llm' ? 'AI 分析完成' : '已生成规则分析');
      loadList();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setAnalysisLoading(false);
    }
  };

  const handleShare = async () => {
    if (selectedId == null) return;
    setShareLoading(true);
    try {
      const res = await shareReport(selectedId);
      const origin = window.location.origin;
      setShareInfo({
        batchId: selectedId,
        token: res.token,
        url: res.url.startsWith('http') ? res.url : `${origin}${res.url}`,
        pdfUrl: res.pdf_url.startsWith('http') ? res.pdf_url : `${origin}${res.pdf_url}`,
      });
      loadList();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setShareLoading(false);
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
        surface: 'reports',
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
    refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadList, loadDetail, selectedId, refreshOverview]);

  const analysis = detail?.analysis || null;
  const runs: RunItem[] = detail?.runs || [];
  const failedRuns = detail?.failed_runs || runs.filter((r) => r.status === 'failed');
  const summary = detail?.failure_summary || {};
  const totalCases = Number(detail?.total_cases ?? 0);
  const passed = Number(detail?.passed ?? 0);
  const failed = Number(detail?.failed ?? 0);
  const rate = passRate(detail);
  const active = detail?.status ? !TERMINAL.has(detail.status) : false;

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
      width: 88,
      render: (_: any, r: RunItem) => (
        <span className={`${pageStyles.tag} ${runTone(r)}`}>{STATUS_LABEL[String(r.status || '')] || r.status || '—'}</span>
      ),
    },
    {
      title: '失败分类',
      width: 92,
      render: (_: any, r: RunItem) =>
        r.failure_kind ? (
          <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>{failureKindLabel(r.failure_kind)}</span>
        ) : (
          <span className={pageStyles.muted}>—</span>
        ),
    },
    {
      title: '失败原因',
      render: (_: any, r: RunItem) =>
        r.failure_reason ? (
          <span className={styles.reasonText} title={r.failure_reason}>
            {r.failure_reason}
          </span>
        ) : (
          <span className={pageStyles.muted}>—</span>
        ),
    },
    {
      title: '耗时',
      width: 76,
      render: (_: any, r: RunItem) => <span className={pageStyles.mono}>{fmtDuration(r.started_at, r.finished_at, r.duration_ms)}</span>,
    },
  ];

  return (
    <div className={pageStyles.page}>
      <div className={pageStyles.inner}>
        <div className={pageStyles.pageHead}>
          <div>
            <div className={pageStyles.eyebrow}>REPORTS</div>
            <h1 className={pageStyles.title}>执行报告</h1>
            <p className={pageStyles.sub}>
              看结果、看失败分类、看 AI 分析；把失败交给 Harness 诊断，或生成只读分享链接与 PDF。
            </p>
          </div>
          <div className={pageStyles.headActions}>
            <button type="button" className={pageStyles.actionBtn} onClick={refreshAll} disabled={listLoading}>
              <IconRefresh className={listLoading ? styles.spinning : ''} /> 刷新
            </button>
          </div>
        </div>

        <AiDigest surface="reports" refreshKey={digestKey} />

        <div className={pageStyles.card} style={{ marginBottom: 14 }}>
          <div className={styles.harnessBar}>
            <div className={styles.harnessBarText}>
              <IconRobot /> 遇到失败批次？让 Harness 读取报告、定位根因、给出修复动作，必要时在审批后修改用例并重跑。
            </div>
            <button
              type="button"
              className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`}
              disabled={busy || selectedId == null}
              onClick={() =>
                void askHarness(
                  `请分析批次 #${selectedId} 的失败报告：读取失败明细与已有分析，判断根因，给出可执行的修复建议；如需改动用例或重跑，请先说明计划。`,
                  { batch_id: selectedId },
                )
              }
            >
              <IconRobot /> {busy ? '提交中…' : '让 Harness 分析当前报告'}
            </button>
          </div>
        </div>

        <div className={styles.layout}>
          {/* 左：报告列表 */}
          <div className={styles.sidebar}>
            <div className={pageStyles.card}>
              <div className={pageStyles.cardHead}>
                <div>
                  <div className={pageStyles.cardTitle}>报告列表</div>
                  <div className={pageStyles.cardSub}>共 {total} 个批次</div>
                </div>
              </div>
              <div className={styles.filterRow}>
                {STATUS_FILTERS.map((f) => (
                  <button
                    key={f.key || 'all'}
                    type="button"
                    className={`${pageStyles.chip} ${statusFilter === f.key ? pageStyles.chipActive : ''}`}
                    onClick={() => setStatusFilter(f.key)}
                  >
                    {f.label}
                  </button>
                ))}
              </div>

              {listError ? (
                <div className={pageStyles.errorBox}>
                  <span>{listError}</span>
                  <button type="button" onClick={() => loadList()}>重试</button>
                </div>
              ) : null}

              {listLoading && !items.length ? (
                <LoadingBlock text="正在读取报告…" />
              ) : items.length === 0 ? (
                <EmptyState icon="📄" title="还没有报告" desc="在「执行中心」提交一次执行后，批次报告会出现在这里。" />
              ) : (
                <div className={styles.reportList}>
                  {items.map((b) => {
                    const bid = Number(b.id ?? b.batch_id);
                    const activeItem = selectedId === bid;
                    const isRunning = !TERMINAL.has(String(b.status || ''));
                    return (
                      <button
                        key={bid}
                        type="button"
                        className={`${styles.reportItem} ${activeItem ? styles.reportItemActive : ''}`}
                        onClick={() => handleSelect(bid)}
                      >
                        <div className={styles.reportItemTop}>
                          <span className={styles.reportId}>#{bid}</span>
                          <span className={`${pageStyles.tag} ${statusTone(b.status)}`}>{STATUS_LABEL[b.status] || b.status}</span>
                          {isRunning ? <span className={styles.runningDot} /> : null}
                          <span className={styles.reportTime}>
                            {b.created_at ? String(b.created_at).replace('T', ' ').slice(5, 16) : '—'}
                          </span>
                        </div>
                        <div className={styles.reportName}>{b.name || '未命名批次'}</div>
                        <div className={styles.reportStats}>
                          <span className={styles.statPass}>通过 {b.passed ?? 0}</span>
                          <span className={styles.statFail}>失败 {b.failed ?? 0}</span>
                          <span className={styles.statTotal}>共 {b.total_cases ?? 0}</span>
                        </div>
                        {b.failure_summary?.kinds && Object.keys(b.failure_summary.kinds).length ? (
                          <div className={styles.reportKinds}>
                            {Object.entries(b.failure_summary.kinds).slice(0, 3).map(([k, v]) => (
                              <span key={k} className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>
                                {failureKindLabel(k)} {String(v)}
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              )}

              {total > 20 ? (
                <div className={styles.pagerRow}>
                  <button type="button" className={pageStyles.actionBtn} disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                    上一页
                  </button>
                  <span className={pageStyles.muted}>
                    第 {page} / {Math.max(1, Math.ceil(total / 20))} 页
                  </span>
                  <button
                    type="button"
                    className={pageStyles.actionBtn}
                    disabled={page >= Math.ceil(total / 20)}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    下一页
                  </button>
                </div>
              ) : null}
            </div>
          </div>

          {/* 右：报告详情 */}
          <div className={styles.detailCol}>
            {selectedId == null ? (
              <div className={pageStyles.card}>
                <EmptyState icon="👈" title="选择一份报告" desc="从左侧挑一个批次，查看通过率、失败分类、每条用例结果与 AI 分析。" />
              </div>
            ) : detailLoading && !detail ? (
              <div className={pageStyles.card}>
                <LoadingBlock text="正在读取报告详情…" />
              </div>
            ) : detailError && !detail ? (
              <div className={pageStyles.card}>
                <div className={pageStyles.errorBox}>
                  <span>{detailError}</span>
                  <button type="button" onClick={() => loadDetail(selectedId)}>重试</button>
                </div>
              </div>
            ) : detail ? (
              <>
                <div className={pageStyles.card}>
                  <div className={styles.detailHead}>
                    <div className={styles.detailTitleWrap}>
                      <div className={styles.detailEyebrow}>批次报告</div>
                      <div className={styles.detailTitle}>
                        #{detail.id} · {detail.name || '未命名批次'}
                      </div>
                      <div className={styles.detailMeta}>
                        <span className={`${pageStyles.tag} ${statusTone(detail.status)}`}>{STATUS_LABEL[detail.status] || detail.status}</span>
                        {detail.project_name ? <span>{detail.project_name}</span> : null}
                        <span>
                          {detail.started_at ? String(detail.started_at).replace('T', ' ').slice(0, 16) : '—'}
                          {detail.finished_at ? ` → ${String(detail.finished_at).replace('T', ' ').slice(11, 16)}` : ''}
                        </span>
                        {active ? <span className={styles.liveTag}>运行中，自动刷新</span> : null}
                      </div>
                    </div>
                    <div className={styles.detailActions}>
                      <Tooltip content="重新读取批次与结果">
                        <button type="button" className={pageStyles.actionBtn} onClick={() => loadDetail(detail.id)}>
                          <IconRefresh className={detailLoading ? styles.spinning : ''} /> 刷新
                        </button>
                      </Tooltip>
                      <Tooltip content="重新生成失败分析（调用模型）">
                        <button type="button" className={pageStyles.actionBtn} onClick={() => void handleAnalyze()} disabled={analysisLoading}>
                          <IconThunderbolt /> {analysisLoading ? '分析中…' : '重新分析'}
                        </button>
                      </Tooltip>
                      <button type="button" className={pageStyles.actionBtn} onClick={() => void handleShare()} disabled={shareLoading}>
                        <IconLink /> {shareLoading ? '生成中…' : '分享'}
                      </button>
                      <button
                        type="button"
                        className={pageStyles.actionBtn}
                        onClick={() => window.open(`/reports?batch_id=${detail.id}`, '_blank', 'noopener')}
                      >
                        旧版报告
                      </button>
                    </div>
                  </div>

                  <div className={styles.kpiRow}>
                    <div className={styles.kpi}>
                      <span className={styles.kpiLabel}>通过率</span>
                      <span className={`${styles.kpiValue} ${rate >= 80 ? styles.kpiGood : rate >= 50 ? styles.kpiWarn : styles.kpiBad}`}>{rate}%</span>
                      <span className={styles.kpiSub}>
                        通过 {passed} / 失败 {failed} / 共 {totalCases}
                      </span>
                    </div>
                    <div className={styles.kpi}>
                      <span className={styles.kpiLabel}>失败分类</span>
                      <div className={styles.kpiTags}>
                        {Object.entries(summary.failure_kinds || {}).length ? (
                          Object.entries(summary.failure_kinds || {}).map(([k, v]) => (
                            <span key={k} className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>
                              {failureKindLabel(k)} {String(v)}
                            </span>
                          ))
                        ) : failed ? (
                          <span className={`${pageStyles.tag} ${pageStyles.tagRed}`}>失败 {failed}</span>
                        ) : (
                          <span className={`${pageStyles.tag} ${pageStyles.tagGreen}`}>无失败</span>
                        )}
                      </div>
                      <span className={pageStyles.muted}>
                        {summary.real_defects != null ? `真实缺陷 ${summary.real_defects}` : ''}
                        {summary.retry_batch_id ? ` · 自动重试批次 #${summary.retry_batch_id}` : ''}
                      </span>
                    </div>
                    <div className={styles.kpi}>
                      <span className={styles.kpiLabel}>执行配置</span>
                      <span className={styles.kpiValueSm}>
                        并发 {detail.parallelism ?? 1} · 分片 {detail.shard_count ?? 1}
                      </span>
                      <span className={styles.kpiSub}>
                        {runs.filter((r) => r.status === 'passed').length} 通过 / {runs.filter((r) => r.status === 'failed').length} 失败
                      </span>
                    </div>
                  </div>

                  <div className={styles.detailQuick}>
                    <button
                      type="button"
                      className={pageStyles.actionBtn}
                      onClick={() =>
                        void askHarness(
                          `请针对批次 #${detail.id} 的失败结果，给出下一步动作建议：是否需要修复用例、重跑失败用例或转成回归用例。先说明计划，改动前请求审批。`,
                          { batch_id: detail.id },
                        )
                      }
                    >
                      <IconRobot /> 让 Harness 给修复计划
                    </button>
                    {summary.retry_batch_id ? (
                      <button
                        type="button"
                        className={pageStyles.actionBtn}
                        onClick={() => {
                          const rid = Number(summary.retry_batch_id);
                          if (Number.isFinite(rid)) handleSelect(rid);
                        }}
                      >
                        查看自动重试批次 #{String(summary.retry_batch_id)}
                      </button>
                    ) : null}
                    {active && detail.status ? (
                      <span className={pageStyles.muted}>批次仍在执行，结果会自动刷新。</span>
                    ) : null}
                  </div>
                </div>

                {/* AI 分析 */}
                <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
                  <div className={pageStyles.cardHead}>
                    <div>
                      <div className={pageStyles.cardTitle}>
                        <IconRobot /> 失败分析
                        {analysis?.source ? (
                          <span className={`${pageStyles.tag} ${analysis.source === 'llm' ? pageStyles.tagViolet : pageStyles.tagSlate}`} style={{ marginLeft: 6 }}>
                            {analysis.source === 'llm' ? 'AI 分析' : '规则摘要'}
                          </span>
                        ) : null}
                        {analysis?.stale ? (
                          <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`} style={{ marginLeft: 4 }}>缓存可能过期</span>
                        ) : null}
                      </div>
                      <div className={pageStyles.cardSub}>
                        {analysis?.model ? `模型 ${analysis.model} · ` : ''}
                        {analysis?.generated_at ? `生成于 ${String(analysis.generated_at).replace('T', ' ').slice(0, 16)}` : '尚未分析'}
                      </div>
                    </div>
                    <button type="button" className={pageStyles.actionBtn} onClick={() => void handleAnalyze()} disabled={analysisLoading}>
                      <IconThunderbolt /> {analysisLoading ? '分析中…' : '重新分析'}
                    </button>
                  </div>
                  {!analysis ? (
                    <EmptyState icon="🤖" title="还没有分析结果" desc="点击「重新分析」让模型读取失败明细并生成根因与修复建议。" />
                  ) : (
                    <>
                      <div className={styles.verdict}>{analysis.verdict || '暂无结论'}</div>
                      {Array.isArray(analysis.failures) && analysis.failures.length ? (
                        <div className={styles.failureList}>
                          {analysis.failures.map((f: any, idx: number) => (
                            <div key={`${f.run_id ?? idx}`} className={styles.failureItem}>
                              <div className={styles.failureHead}>
                                <span className={styles.failureCase}>{f.case_name || `用例 #${f.run_id ?? idx}`}</span>
                                {f.failure_kind ? (
                                  <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>{failureKindLabel(f.failure_kind)}</span>
                                ) : null}
                                {f.run_id ? <span className={styles.failureRun}>run #{f.run_id}</span> : null}
                              </div>
                              <div className={styles.failureRow}>
                                <span className={styles.failureLabel}>根因</span>
                                <span className={styles.failureText}>{f.root_cause || '未说明'}</span>
                              </div>
                              <div className={styles.failureRow}>
                                <span className={styles.failureLabel}>建议</span>
                                <span className={styles.failureText}>{f.suggestion || '—'}</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : null}
                      {Array.isArray(analysis.actions) && analysis.actions.length ? (
                        <div className={styles.actionList}>
                          {analysis.actions.map((a: any, idx: number) => (
                            <span key={idx} className={styles.actionChip} title={a.reason || ''}>
                              {a.label || a.tool || '建议动作'}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </>
                  )}
                </div>

                {/* 用例结果 */}
                <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
                  <div className={pageStyles.cardHead}>
                    <div>
                      <div className={pageStyles.cardTitle}>用例结果</div>
                      <div className={pageStyles.cardSub}>
                        共 {runs.length} 条；失败 {failedRuns.length} 条。点击「查看」可看每条失败原因。
                      </div>
                    </div>
                    {failedRuns.length > 0 ? (
                      <button
                        type="button"
                        className={pageStyles.actionBtn}
                        onClick={() =>
                          void askHarness(
                            `请查看批次 #${detail.id} 的 ${failedRuns.length} 条失败用例，判断是环境、鉴权、数据还是断言问题，并给出下一步修复或重跑计划。`,
                            { batch_id: detail.id, failed_only: true },
                          )
                        }
                      >
                        <IconRobot /> 让 Harness 诊断失败
                      </button>
                    ) : null}
                  </div>
                  {runs.length === 0 ? (
                    <EmptyState icon="📋" title="暂无执行明细" desc="该批次可能尚未开始执行。" />
                  ) : (
                    <div className={pageStyles.tableCard}>
                      <Table columns={runColumns} data={runs} rowKey={(r: RunItem) => String(r.run_id ?? r.id ?? r.case_id)} pagination={false} />
                    </div>
                  )}
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>

      <ShareModal info={shareInfo} onClose={() => setShareInfo(null)} />
      <HarnessPanel sessionId={sessionId} onClose={() => setSessionId(null)} onChanged={handleChanged} />
    </div>
  );
}
