import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Message } from '@arco-design/web-react';
import {
  IconArrowRight, IconBulb, IconCheckCircleFill, IconClockCircle, IconDesktop, IconExclamationCircle,
  IconFile, IconHistory, IconRefresh, IconRobot, IconSafe, IconThunderbolt,
} from '@arco-design/web-react/icon';
import { useHistory, useLocation } from 'react-router-dom';
import { useHarness } from '../shell/context';
import { AiDigest, HarnessBar } from '../shell/shared';
import {
  apiGet, createSession, fetchResources, type ChangeItem, type ResourcesData,
} from '../api';
import TaskWorkspace from './TaskWorkspace';
import styles from './home.module.less';

/* ───────────────────────────── 常量 ───────────────────────────── */

const ORIGIN = typeof window !== 'undefined' ? window.location.origin : '';

const EXAMPLE_PROMPTS = [
  {
    label: '登录冒烟',
    text: `打开 ${ORIGIN}/login，用 admin / Admin@2024 登录，确认进入工作台并截图留证，最后用 finish 汇报冒烟结果。`,
  },
  {
    label: '执行与诊断',
    text: '从当前项目挑 1 条 API 用例，读取后在可用环境里执行并查看结果；如果失败，结合报告分析原因并给出修复建议。',
  },
  {
    label: '用例体检',
    text: '读取当前项目的用例列表，抽查用例步骤与断言，挑出 3 条最值得补断言或补步骤的用例并说明理由，只读不改。',
  },
  {
    label: '知识检索',
    text: '检索项目知识库中关于登录、环境和接口认证的经验，总结成 3 条执行注意事项。',
  },
];

const LOOP_STEPS = [
  { no: '01', title: '理解目标', desc: '拆解任务与验收点', icon: <IconBulb /> },
  { no: '02', title: '真实验证', desc: '浏览器 / 接口执行', icon: <IconThunderbolt /> },
  { no: '03', title: '审批留证', desc: '高风险先确认，截图留存', icon: <IconSafe /> },
  { no: '04', title: '复盘沉淀', desc: '失败分析、知识复用', icon: <IconRobot /> },
];

type Tone = 'amber' | 'blue' | 'red' | 'green' | 'violet' | 'cyan' | 'slate' | 'indigo';

const TONE_CLASS: Record<Tone, string> = {
  amber: styles.toneAmber,
  blue: styles.toneBlue,
  red: styles.toneRed,
  green: styles.toneGreen,
  violet: styles.toneViolet,
  cyan: styles.toneCyan,
  slate: styles.toneSlate,
  indigo: styles.toneIndigo,
};

const TODO_KIND: Record<string, { label: string; cls: string }> = {
  approval: { label: '审批', cls: styles.tkApproval },
  approval_more: { label: '审批', cls: styles.tkApproval },
  report: { label: '报告', cls: styles.tkReport },
  plan_task: { label: '待办', cls: styles.tkTask },
};

const REPORT_STATUS: Record<string, { label: string; cls: string }> = {
  passed: { label: '通过', cls: styles.stPassed },
  partial: { label: '部分通过', cls: styles.stPartial },
  failed: { label: '失败', cls: styles.stFailed },
  running: { label: '运行中', cls: styles.stRunning },
  queued: { label: '排队中', cls: styles.stQueued },
  cancelled: { label: '已取消', cls: styles.stCancelled },
  error: { label: '异常', cls: styles.stFailed },
};

const CHANGE_TYPE: Record<string, string> = {
  case: '用例',
  case_step: '步骤',
  profile: 'Profile',
  knowledge: '知识',
  session: '任务',
  batch: '批次',
  approval: '审批',
  element: '元素',
  report: '报告',
};

/* ───────────────────────────── 工具 ───────────────────────────── */

function timeAgo(iso?: string | null): string {
  if (!iso) return '—';
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return '—';
  const diff = Date.now() - t;
  if (diff < 60_000) return '刚刚';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  const d = new Date(iso);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

function greeting(): string {
  const h = new Date().getHours();
  if (h < 6) return '夜深了';
  if (h < 12) return '上午好';
  if (h < 18) return '下午好';
  return '晚上好';
}

function truncate(text: string, max = 44): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  return clean.length > max ? `${clean.slice(0, max)}…` : clean;
}

/* ───────────────────────────── 指标卡 ───────────────────────────── */

interface MetricCardProps {
  icon: React.ReactNode;
  label: string;
  value: React.ReactNode;
  unit?: string;
  hint: string;
  tone: Tone;
  onClick: () => void;
  progress?: number;
  alert?: boolean;
}

function MetricCard({ icon, label, value, unit, hint, tone, onClick, progress, alert }: MetricCardProps) {
  return (
    <button
      type="button"
      className={`${styles.metric} ${TONE_CLASS[tone]} ${alert ? styles.metricAlert : ''}`}
      onClick={onClick}
      title={hint}
    >
      <span className={styles.metricTop}>
        <span className={styles.metricIcon}>{icon}</span>
        <span className={styles.metricLabel}>{label}</span>
        <span className={styles.metricArrow}><IconArrowRight /></span>
      </span>
      <span className={styles.metricValueRow}>
        <span className={styles.metricValue}>{value}</span>
        {unit && <span className={styles.metricUnit}>{unit}</span>}
      </span>
      {typeof progress === 'number' && (
        <span className={styles.metricProgress}>
          <span style={{ width: `${Math.max(0, Math.min(100, progress))}%` }} />
        </span>
      )}
      <span className={styles.metricHint}>{hint}</span>
    </button>
  );
}

/* ───────────────────────────── 页面 ───────────────────────────── */

export default function HomeOverview() {
  const history = useHistory();
  const location = useLocation();
  const { projectId, projects, projectName, user, overview, refreshOverview, navigate } = useHarness();

  const [sessionId, setSessionId] = useState<string | null>(() => new URLSearchParams(location.search).get('session'));
  const [resources, setResources] = useState<ResourcesData | null>(null);
  const [changes, setChanges] = useState<ChangeItem[]>([]);
  const [refreshing, setRefreshing] = useState(false);
  const [digestKey, setDigestKey] = useState(0);

  /* 地址栏 ?session= 同步（深链 / 壳层跳转） */
  useEffect(() => {
    setSessionId(new URLSearchParams(location.search).get('session'));
  }, [location.search]);

  const loadSide = useCallback(async () => {
    const [res, ch] = await Promise.all([
      fetchResources(projectId).catch(() => null),
      apiGet<{ items: ChangeItem[]; count?: number }>('/api/harness/changes', {
        ...(projectId ? { project_id: projectId } : {}),
        limit: 5,
      }).catch(() => ({ items: [] as ChangeItem[] })),
    ]);
    if (res?.data) setResources(res.data);
    setChanges(ch?.items || []);
  }, [projectId]);

  useEffect(() => {
    void loadSide();
  }, [loadSide, overview?.generated_at]);

  const handleRefresh = useCallback(async () => {
    setRefreshing(true);
    refreshOverview();
    setDigestKey((k) => k + 1);
    try {
      await loadSide();
    } finally {
      window.setTimeout(() => setRefreshing(false), 320);
    }
  }, [loadSide, refreshOverview]);

  const scrollToWorkspace = useCallback(() => {
    window.setTimeout(() => {
      document.getElementById('harness-workspace')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
  }, []);

  const handleRun = useCallback(
    async (text: string) => {
      const pid = projectId ?? projects[0]?.id ?? null;
      if (!pid) throw new Error('还没有可用项目，请先在「项目管理」中创建项目');
      const res = await createSession({
        goal: text,
        project_id: pid,
        profile_name: 'test-engineer',
        title: truncate(text, 60),
        surface: 'tasks',
        auto_start: true,
      });
      if (!res?.id) throw new Error('任务创建失败，请稍后重试');
      Message.success('Harness 已接手，任务正在工作台展开');
      history.replace({ pathname: '/harness', search: `?session=${res.id}` });
      setSessionId(res.id);
      refreshOverview();
      scrollToWorkspace();
    },
    [history, projectId, projects, refreshOverview, scrollToWorkspace],
  );

  const handleSessionChange = useCallback((id: string | null) => {
    setSessionId(id);
  }, []);

  const handleWorkspaceChanged = useCallback(() => {
    refreshOverview();
    void loadSide();
  }, [loadSide, refreshOverview]);

  const ready = Boolean(overview);
  const health = overview?.asset_health || {};
  const pending = overview?.pending_approvals ?? 0;
  const running = overview?.running_sessions ?? 0;
  const queued = overview?.queued_sessions ?? 0;
  const total = health.total ?? 0;
  const noAssert = health.no_assert ?? 0;
  const noSteps = health.no_steps ?? 0;
  const neverRun = health.never_run ?? 0;
  const recentlyFailing = health.recently_failing ?? 0;
  const stepsTotal = health.steps_total ?? 0;
  const stepsWith = health.steps_with_assertions ?? 0;
  const assertionsTotal = health.assertions_total ?? 0;
  const coverage = stepsTotal > 0 ? Math.round((stepsWith / stepsTotal) * 100) : 0;
  const todo = overview?.todo || [];
  const recentReports = overview?.recent_reports || [];
  const latestChange = changes[0];

  const workersOnline = resources?.workers_online ?? 0;
  const workersTotal = resources?.workers_total ?? 0;
  const browsersBusy = resources?.browsers_busy ?? 0;
  const browsersTotal = resources?.browsers_total ?? 0;
  const queueRunning = resources?.queue_running ?? 0;
  const queueQueued = resources?.queue_queued ?? 0;

  const cards = useMemo<MetricCardProps[]>(
    () => [
      {
        icon: <IconExclamationCircle />,
        label: '待审批',
        value: ready ? pending : '—',
        unit: ready ? '项' : undefined,
        hint: pending > 0 ? '高风险动作等待确认后继续执行' : '审批队列干净，无需人工介入',
        tone: 'amber',
        alert: pending > 0,
        onClick: () => navigate('/harness/approvals'),
      },
      {
        icon: <IconThunderbolt />,
        label: '运行中',
        value: ready ? running : '—',
        unit: ready ? `运行 · ${queued} 排队` : undefined,
        hint: `${queued} 个任务排队中 · 总览每 20 秒自动刷新`,
        tone: 'blue',
        onClick: () => navigate('/harness/execution'),
      },
      {
        icon: <IconExclamationCircle />,
        label: '近期失败',
        value: ready ? recentlyFailing : '—',
        unit: ready ? '条' : undefined,
        hint: '近 7 天失败运行记录，点击查看报告并复盘',
        tone: 'red',
        alert: recentlyFailing > 0,
        onClick: () => navigate('/harness/reports'),
      },
      {
        icon: <IconSafe />,
        label: '无断言',
        value: ready ? noAssert : '—',
        unit: ready ? '条' : undefined,
        hint: `共 ${total} 条用例 · 无步骤 ${noSteps} 条`,
        tone: 'violet',
        onClick: () => navigate('/harness/assets?filter=no_assert'),
      },
      {
        icon: <IconClockCircle />,
        label: '未执行',
        value: ready ? neverRun : '—',
        unit: ready ? '条' : undefined,
        hint: '从未产生过执行记录的用例，建议先做一轮基线',
        tone: 'slate',
        onClick: () => navigate('/harness/assets?filter=never_run'),
      },
      {
        icon: <IconCheckCircleFill />,
        label: '断言覆盖',
        value: ready ? `${coverage}%` : '—',
        unit: ready ? `${stepsWith}/${stepsTotal} 步` : undefined,
        hint: `${assertionsTotal} 条断言 · ${stepsTotal} 个步骤`,
        tone: 'green',
        progress: ready ? coverage : undefined,
        onClick: () => navigate('/harness/assets?tab=assertions'),
      },
      {
        icon: <IconDesktop />,
        label: '执行资源',
        value: resources ? `${workersOnline}/${workersTotal}` : '—',
        unit: resources ? 'Worker 在线' : undefined,
        hint: `浏览器 ${browsersBusy}/${browsersTotal} 占用 · 队列 ${queueRunning} 运行 / ${queueQueued} 排队`,
        tone: 'cyan',
        onClick: () => navigate('/harness/execution'),
      },
      {
        icon: <IconHistory />,
        label: '最近修改',
        value: ready ? changes.length : '—',
        unit: ready ? '条' : undefined,
        hint: latestChange
          ? `${CHANGE_TYPE[latestChange.entity_type] || latestChange.entity_type} · ${truncate(latestChange.summary || latestChange.action || '', 30)}`
          : '暂无写入记录 · 点击查看变更历史',
        tone: 'indigo',
        onClick: () => navigate('/harness/assets?tab=changes'),
      },
    ],
    [
      browsersBusy, browsersTotal, changes.length, coverage, latestChange, navigate, noAssert, noSteps, neverRun,
      pending, queueQueued, queueRunning, ready, recentlyFailing, resources, running, stepsTotal, stepsWith, total,
      workersOnline, workersTotal,
    ],
  );

  const displayName = user?.nickname || user?.username || '';

  return (
    <div className={styles.homeScroll}>
      <div className={styles.homeInner}>
        {/* ── Hero ───────────────────────────────────── */}
        <section className={styles.hero}>
          <div className={styles.heroGlow} aria-hidden />
          <div className={styles.heroLeft}>
            <div className={styles.heroTop}>
              <div className={styles.eyebrow}>
                <span className={styles.liveDot} />
                HARNESS STUDIO
                {displayName ? <span className={styles.heroHello}>· {greeting()}，{displayName}</span> : null}
              </div>
              <button
                type="button"
                className={styles.heroRefresh}
                onClick={handleRefresh}
                title="刷新数据"
                aria-label="刷新数据"
              >
                <IconRefresh className={refreshing ? styles.spinning : ''} />
              </button>
            </div>
            <h1 className={styles.heroTitle}>
              把测试意图，<br />
              直接变成<span className={styles.heroAccent}>可验证的结果。</span>
            </h1>
            <p className={styles.heroSub}>
              说一句话，Harness 自己读用例、开浏览器、跑接口、分析失败。每个动作、每条证据、每次审批，
              都留在同一条可回放的任务轨迹里。
            </p>
            <div className={styles.heroChips}>
              <span className={styles.heroChip}><IconRobot /> 自主规划执行</span>
              <span className={styles.heroChip}><IconSafe /> 审批与留证</span>
              <span className={styles.heroChip}><IconFile /> 证据可回放</span>
              {projectName && (
                <span className={styles.heroProject}>
                  <span className={styles.heroProjectDot} /> 当前项目 · {projectName}
                </span>
              )}
            </div>
          </div>
          <div className={styles.loopCard}>
            <div className={styles.loopHead}>
              <span>HARNESS LOOP</span>
              <span className={styles.loopLive}><span className={styles.loopLiveDot} /> 实时编排</span>
            </div>
            <div className={styles.loopGrid}>
              {LOOP_STEPS.map((step) => (
                <div key={step.no} className={styles.loopStep}>
                  <span className={styles.loopIcon}>{step.icon}</span>
                  <div className={styles.loopText}>
                    <div className={styles.loopTitle}><em>{step.no}</em> {step.title}</div>
                    <div className={styles.loopDesc}>{step.desc}</div>
                  </div>
                </div>
              ))}
            </div>
            <div className={styles.loopFoot}>
              <IconBulb />
              <span>每个动作留证 · 关键操作审批 · 经验自动沉淀</span>
            </div>
          </div>
        </section>

        {/* ── 指挥台 ─────────────────────────────────── */}
        <div className={styles.barSlot}>
          <HarnessBar
            surface="工作台"
            placeholder="描述你要完成的测试任务，例如：对登录页做冒烟测试，验证 admin 登录并截图留证…"
            examples={EXAMPLE_PROMPTS}
            onRun={handleRun}
          />
        </div>

        {/* ── AI 摘要 ────────────────────────────────── */}
        <div className={styles.digestSlot}>
          <AiDigest surface="tasks" refreshKey={digestKey} />
        </div>

        {/* ── 指标卡 ─────────────────────────────────── */}
        <div className={styles.metricsGrid}>
          {cards.map((card) => (
            <MetricCard key={card.label} {...card} />
          ))}
        </div>

        {/* ── 待办 & 最近报告 ─────────────────────────── */}
        <div className={styles.bottomGrid}>
          <section className={styles.panelCard}>
            <div className={styles.panelHead}>
              <div>
                <div className={styles.panelEyebrow}>NEEDS YOU</div>
                <h3 className={styles.panelTitle}>待你处理</h3>
              </div>
              <span className={styles.panelCount}>{todo.length}</span>
            </div>
            {todo.length === 0 ? (
              <div className={styles.emptyNote}>
                <IconCheckCircleFill className={styles.emptyOk} />
                <span>当前没有需要你处理的事项，项目状态良好。</span>
                <button type="button" className={styles.textBtn} onClick={() => navigate('/harness/assets')}>
                  看看用例资产 <IconArrowRight />
                </button>
              </div>
            ) : (
              <div className={styles.todoList}>
                {todo.slice(0, 6).map((item, idx) => {
                  const kind = TODO_KIND[item.kind] || { label: '提醒', cls: styles.tkTask };
                  return (
                    <button
                      key={`${item.kind}-${idx}-${item.target}`}
                      type="button"
                      className={styles.todoRow}
                      onClick={() => navigate(item.target)}
                    >
                      <span className={`${styles.todoKind} ${kind.cls}`}>{kind.label}</span>
                      <span className={styles.todoLabel}>{item.label}</span>
                      {item.due_date && <span className={styles.todoDue}>{item.due_date}</span>}
                      <IconArrowRight className={styles.rowArrow} />
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          <section className={styles.panelCard}>
            <div className={styles.panelHead}>
              <div>
                <div className={styles.panelEyebrow}>RECENT RUNS</div>
                <h3 className={styles.panelTitle}>最近执行报告</h3>
              </div>
              <button type="button" className={styles.panelLink} onClick={() => navigate('/harness/reports')}>
                全部报告 <IconArrowRight />
              </button>
            </div>
            {recentReports.length === 0 ? (
              <div className={styles.emptyNote}>
                <IconFile className={styles.emptyIcon} />
                <span>还没有执行报告。</span>
                <button type="button" className={styles.textBtn} onClick={() => navigate('/harness/execution')}>
                  去执行中心 <IconArrowRight />
                </button>
              </div>
            ) : (
              <div className={styles.reportList}>
                {recentReports.slice(0, 5).map((report) => {
                  const bid = report.batch_id || report.id;
                  const st = REPORT_STATUS[report.status] || { label: report.status || '未知', cls: styles.stCancelled };
                  const totalCases = report.total_cases ?? ((report.passed || 0) + (report.failed || 0));
                  return (
                    <button
                      key={bid}
                      type="button"
                      className={styles.reportRow}
                      onClick={() => navigate(`/harness/reports/${bid}`)}
                    >
                      <span className={`${styles.reportStatus} ${st.cls}`}>{st.label}</span>
                      <span className={styles.reportMain}>
                        <span className={styles.reportTitle}>{report.name || `批次 #${bid}`}</span>
                        <span className={styles.reportMeta}>
                          #{bid} · {timeAgo(report.finished_at || report.created_at)}
                        </span>
                      </span>
                      <span className={styles.reportNums}>
                        <b>{report.passed ?? 0}</b>
                        <span>/{totalCases}</span>
                      </span>
                      <IconArrowRight className={styles.rowArrow} />
                    </button>
                  );
                })}
              </div>
            )}
          </section>
        </div>

        {/* ── 任务工作台 ─────────────────────────────── */}
        <section id="harness-workspace" className={styles.workspaceSection}>
          <div className={styles.workspaceHead}>
            <div>
              <div className={styles.panelEyebrow}>TASK WORKSPACE</div>
              <h2 className={styles.workspaceTitle}>任务工作台</h2>
              <p className={styles.workspaceSub}>
                选中一条任务，查看实时轨迹、关键审批、截图证据与结论；左侧可切换协作任务与项目知识库。
              </p>
            </div>
            <div className={styles.workspaceTag}>
              <span className={styles.liveDot} /> 由 Harness 自主推进
            </div>
          </div>
          <div className={styles.workspaceCard}>
            <TaskWorkspace
              embedded
              sessionId={sessionId}
              onSessionChange={handleSessionChange}
              onChanged={handleWorkspaceChanged}
            />
          </div>
        </section>
      </div>
    </div>
  );
}
