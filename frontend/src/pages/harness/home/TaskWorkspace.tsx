import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Input, Message, Select, Spin, Tag, Tooltip } from '@arco-design/web-react';
import {
  IconArrowLeft, IconCheck, IconClose, IconCloseCircle, IconDownload, IconExclamationCircle,
  IconFile, IconImage, IconPause, IconPlayArrow, IconPlus, IconRefresh, IconRobot, IconSend,
  IconStop, IconThunderbolt, IconUser,
} from '@arco-design/web-react/icon';
import { useHistory, useLocation } from 'react-router-dom';
import axios from 'axios';
import { useGlobalProject } from '@/utils/globalProject';
import { KnowledgePanel, SessionP1Actions, TeamPanel } from './p1';
import styles from './workspace.module.less';

/* ───────────────────────────── 类型 ───────────────────────────── */

interface ProjectItem {
  id: number;
  name: string;
  description?: string | null;
}

interface ProfileItem {
  id: number;
  name: string;
  display_name: string;
  description?: string;
}

interface SessionItem {
  id: string;
  title: string;
  goal: string;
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

interface SessionDetail extends SessionItem {
  recent_events: EventItem[];
  pending_approvals: ApprovalItem[];
}

interface EventItem {
  id?: number;
  seq: number;
  type: string;
  payload?: any;
  summary?: string | null;
  created_at?: string;
}

interface ApprovalItem {
  id: number;
  session_id: string;
  tool_name: string;
  arguments: any;
  status: string;
  comment?: string | null;
  created_at?: string;
}

interface ArtifactItem {
  id: number;
  kind: string;
  name: string;
  path?: string | null;
  meta?: any;
  created_at?: string;
}

interface UserInfo {
  id: number;
  username: string;
  role: string;
}

type TimelineItem =
  | { kind: 'thought'; seq: number; text: string }
  | { kind: 'tool'; seq: number; name: string; args: any; ok?: boolean; summary?: string; running?: boolean; durationMs?: number }
  | { kind: 'user'; seq: number; text: string }
  | { kind: 'system'; seq: number; text: string }
  | { kind: 'error'; seq: number; text: string }
  | { kind: 'finish'; seq: number; status: string; summary: string; turns?: number; toolCalls?: number; error?: string | null };

const STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  paused: '已暂停',
  waiting_approval: '等待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已停止',
  interrupted: '已中断',
  stopping: '停止中',
};

const ACTIVE_STATUSES = ['queued', 'running', 'paused', 'waiting_approval', 'stopping'];

/* ───────────────────────────── 小工具 ───────────────────────────── */

function fmtTime(value?: string | null): string {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  return sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function safeJson(value: any, max = 400): string {
  try {
    const s = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
    return s.length > max ? `${s.slice(0, max)}…` : s;
  } catch {
    return String(value ?? '');
  }
}

function errText(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback;
}

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((p, i) => {
    if (p.startsWith('**') && p.endsWith('**') && p.length > 4) return <strong key={i}>{p.slice(2, -2)}</strong>;
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2) return <code key={i}>{p.slice(1, -1)}</code>;
    return <span key={i}>{p}</span>;
  });
}

/** 轻量 Markdown 渲染（仅标题/列表/加粗/行内代码/分隔线），不使用 innerHTML，避免 XSS。 */
function Markdown({ text }: { text: string }) {
  const nodes = useMemo(() => {
    const out: React.ReactNode[] = [];
    let list: React.ReactNode[] = [];
    const flush = () => {
      if (list.length) {
        out.push(<ul key={`ul-${out.length}`} className={styles.mdList}>{list}</ul>);
        list = [];
      }
    };
    text.split('\n').forEach((raw, i) => {
      const line = raw.trimEnd();
      if (!line.trim()) {
        flush();
        return;
      }
      if (line.startsWith('# ')) {
        flush();
        out.push(<h2 key={i}>{renderInline(line.slice(2))}</h2>);
      } else if (line.startsWith('## ')) {
        flush();
        out.push(<h3 key={i}>{renderInline(line.slice(3))}</h3>);
      } else if (line.startsWith('### ')) {
        flush();
        out.push(<h4 key={i}>{renderInline(line.slice(4))}</h4>);
      } else if (line.trim() === '---') {
        flush();
        out.push(<hr key={i} />);
      } else if (/^[-*] /.test(line.trim())) {
        list.push(<li key={i}>{renderInline(line.trim().slice(2))}</li>);
      } else if (/^\d+\.\s/.test(line.trim())) {
        list.push(<li key={i}>{renderInline(line.trim().replace(/^\d+\.\s/, ''))}</li>);
      } else {
        flush();
        out.push(<p key={i}>{renderInline(line)}</p>);
      }
    });
    flush();
    return out;
  }, [text]);
  return <div className={styles.markdown}>{nodes}</div>;
}

function buildTimeline(events: EventItem[]): TimelineItem[] {
  const items: TimelineItem[] = [];
  let pending: { name: string; args: any; seq: number } | null = null;
  for (const ev of events) {
    const p = ev.payload || {};
    if (ev.type === 'thought') {
      const text = String(p.content || ev.summary || '').trim();
      if (text) items.push({ kind: 'thought', seq: ev.seq, text });
    } else if (ev.type === 'tool_call') {
      pending = { name: String(p.name || 'tool'), args: p.arguments || {}, seq: ev.seq };
    } else if (ev.type === 'tool_result') {
      items.push({
        kind: 'tool',
        seq: ev.seq,
        name: String(p.name || pending?.name || 'tool'),
        args: pending?.args || {},
        ok: Boolean(p.ok),
        summary: String(p.summary || ''),
        durationMs: typeof p.duration_ms === 'number' ? p.duration_ms : undefined,
      });
      pending = null;
    } else if (ev.type === 'user_message' || ev.type === 'steering') {
      items.push({ kind: 'user', seq: ev.seq, text: String(p.content || ev.summary || '') });
    } else if (ev.type === 'approval_required') {
      items.push({ kind: 'system', seq: ev.seq, text: `等待人工审批：${p.tool || ''}` });
    } else if (ev.type === 'approval_result') {
      const st = String(p.status || '');
      const label = st === 'approved' ? '已批准' : st === 'rejected' || st === 'denied' ? '已拒绝' : st || '已处理';
      items.push({ kind: 'system', seq: ev.seq, text: `审批${label}：${p.tool || ''}` });
    } else if (ev.type === 'approval_decided') {
      items.push({ kind: 'system', seq: ev.seq, text: String(ev.summary || '审批已处理') });
    } else if (ev.type === 'session_paused') {
      items.push({ kind: 'system', seq: ev.seq, text: '用户暂停了任务' });
    } else if (ev.type === 'session_resumed') {
      items.push({ kind: 'system', seq: ev.seq, text: '用户恢复了任务' });
    } else if (ev.type === 'session_stopped') {
      items.push({ kind: 'system', seq: ev.seq, text: '用户停止了任务' });
    } else if (ev.type === 'browser_ready') {
      items.push({ kind: 'system', seq: ev.seq, text: '浏览器已就绪' });
    } else if (ev.type === 'error') {
      items.push({ kind: 'error', seq: ev.seq, text: String(p.error || ev.summary || '执行出错') });
    } else if (ev.type === 'session_finished') {
      items.push({
        kind: 'finish',
        seq: ev.seq,
        status: String(p.status || 'completed'),
        summary: String(p.summary || ''),
        turns: typeof p.turns === 'number' ? p.turns : undefined,
        toolCalls: typeof p.tool_calls === 'number' ? p.tool_calls : undefined,
        error: p.error || null,
      });
    }
  }
  if (pending) {
    items.push({ kind: 'tool', seq: pending.seq, name: pending.name, args: pending.args, running: true });
  }
  return items;
}

/* ───────────────────────────── 页面 ───────────────────────────── */

export interface TaskWorkspaceProps {
  /** 嵌入 Harness Studio 首页（去掉旧侧栏品牌/页脚/首页，仅保留任务栏 + 工作区） */
  embedded?: boolean;
  /** 受控会话 ID；未传时由内部维护 */
  sessionId?: string | null;
  /** 会话切换回调（嵌入壳层同步） */
  onSessionChange?: (id: string | null) => void;
  /** 数据变更回调（审批/控制后让外层概览刷新） */
  onChanged?: () => void;
}

export default function TaskWorkspace({
  embedded = false,
  sessionId,
  onSessionChange,
  onChanged,
}: TaskWorkspaceProps = {}) {
  const history = useHistory();
  const location = useLocation();
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [panel, setPanel] = useState<'tasks' | 'teams' | 'knowledge'>('tasks');

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [profiles, setProfiles] = useState<ProfileItem[]>([]);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [user, setUser] = useState<UserInfo | null>(null);
  const [health, setHealth] = useState<'checking' | 'ok' | 'down'>('checking');

  const [selectedId, setSelectedId] = useState<string | undefined>(sessionId || undefined);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [goal, setGoal] = useState('');
  const [profileName, setProfileName] = useState('test-engineer');
  const [creating, setCreating] = useState(false);
  const [steerText, setSteerText] = useState('');
  const [sendingSteer, setSendingSteer] = useState(false);
  const [approvalComment, setApprovalComment] = useState('');
  const [decidingId, setDecidingId] = useState<number | null>(null);
  const [confirmStop, setConfirmStop] = useState(false);
  const [busyControl, setBusyControl] = useState(false);

  const [expandedThoughts, setExpandedThoughts] = useState<Record<number, boolean>>({});
  const [previewShot, setPreviewShot] = useState<ArtifactItem | null>(null);
  const [reportText, setReportText] = useState('');
  const [reportError, setReportError] = useState('');
  const [reportLoading, setReportLoading] = useState(false);
  const [showReport, setShowReport] = useState(false);

  const goalRef = useRef<HTMLTextAreaElement>(null);
  const timelineRef = useRef<HTMLDivElement>(null);
  const initRef = useRef(false);
  const stickRef = useRef(true);

  const projectId = globalProjectId;
  const selectedProfile = profiles.find((p) => p.name === profileName);
  const timeline = useMemo(() => buildTimeline(events), [events]);
  const screenshots = useMemo(() => artifacts.filter((a) => a.kind === 'screenshot'), [artifacts]);
  const reportArtifact = useMemo(() => artifacts.find((a) => a.kind === 'report'), [artifacts]);
  const latestShot = screenshots[0];
  const isActive = Boolean(selectedId && detail && ACTIVE_STATUSES.includes(detail.status));
  const pendingApprovals = detail?.pending_approvals || [];
  const isTerminal = Boolean(detail && ['completed', 'failed', 'cancelled', 'interrupted'].includes(detail.status));

  const projectOptions = useMemo(
    () => projects.map((p) => ({ label: p.name, value: p.id })),
    [projects]
  );
  const profileOptions = useMemo(
    () => profiles.map((p) => ({ label: p.display_name, value: p.name })),
    [profiles]
  );

  const examples = useMemo(() => {
    const origin = typeof window !== 'undefined' ? window.location.origin : 'http://127.0.0.1:8002';
    return [
      {
        title: '登录流程测试',
        desc: '打开登录页 → 填账号 → 确认进入工作台 → 截图留证',
        profile: 'test-engineer',
        goal: `对当前 VoyanTest 做一次登录流程测试：\n1) 用 browser_goto 打开 ${origin}/login；\n2) 用 browser_snapshot 观察页面，填写账号 admin、密码 Admin@2024 并点击登录；\n3) 确认登录成功、进入工作台后，用 browser_screenshot 截图留证（命名 login-flow）；\n4) 用 finish 汇总测试范围、步骤、结果与证据。`,
      },
      {
        title: '平台用例回归',
        desc: '读取用例 → 执行平台用例（需审批）→ 汇总结果与报告',
        profile: 'test-engineer',
        goal: '回归项目 47 的 API 自检用例（用例 805，环境 55）：\n1) 用 platform_get_case 读取用例 805 的步骤；\n2) 用 platform_list_environments 确认环境 55 的 base_url；\n3) 用 platform_run_case 执行（case_id=805, environment_id=55），等待审批；\n4) 用 platform_batch_status 读取批次结果，失败则用 platform_get_run_report 分析；\n5) 用 finish 输出「测试范围 / 结果 / 证据 / 风险与建议」。',
      },
      {
        title: '探索式测试',
        desc: '空值校验、错误密码提示、正确登录，找出问题并给证据',
        profile: 'test-engineer',
        goal: `对当前 VoyanTest 登录页 ${origin}/login 做探索式测试：\n1) 直接点击登录，观察空值校验提示；\n2) 输入 admin / 错误密码，观察错误提示；\n3) 输入正确账号 admin / Admin@2024 登录，确认进入工作台；\n4) 每个关键状态用 browser_screenshot 截图留证；\n5) 用 finish 输出发现的问题、严重程度与证据。`,
      },
    ];
  }, []);

  /* ── 数据加载 ── */

  async function loadProjects() {
    try {
      const r = await axios.get('/api/projects/');
      const list: ProjectItem[] = Array.isArray(r.data) ? r.data : r.data?.items || [];
      setProjects(list);
      if (!globalProjectId && list.length) setGlobalProjectId(list[0].id);
    } catch {
      /* 静默：由页面其他部分兜底 */
    }
  }

  async function loadProfiles() {
    try {
      const r = await axios.get('/api/agent/profiles');
      const list: ProfileItem[] = r.data?.items || [];
      setProfiles(list);
      if (list.length && !list.some((p) => p.name === 'test-engineer')) {
        setProfileName((cur) => (list.some((p) => p.name === cur) ? cur : list[0].name));
      }
    } catch {
      /* ignore */
    }
  }

  async function loadSessions() {
    try {
      const r = await axios.get('/api/agent/sessions', { params: { limit: 50 } });
      setSessions(r.data?.items || []);
    } catch {
      /* ignore */
    }
  }

  async function loadSession(id: string) {
    try {
      const [d, ev, ar] = await Promise.all([
        axios.get(`/api/agent/sessions/${id}`),
        axios.get(`/api/agent/sessions/${id}/events`, { params: { limit: 500 } }),
        axios.get(`/api/agent/sessions/${id}/artifacts`),
      ]);
      setDetail(d.data);
      setEvents(ev.data?.items || []);
      setArtifacts(ar.data?.items || []);
    } catch (e: any) {
      if (e?.response?.status === 404) {
        Message.error('任务不存在或无权访问');
        clearSelection();
      }
    }
  }

  async function loadHealth() {
    try {
      await axios.get('/health');
      setHealth('ok');
    } catch {
      setHealth('down');
    }
  }

  /* ── 初始化 ── */

  useEffect(() => {
    if (initRef.current) return;
    initRef.current = true;
    loadProjects();
    loadProfiles();
    loadSessions();
    loadHealth();
    axios.get('/api/auth/me').then((r) => setUser(r.data)).catch(() => undefined);
    const initial = sessionId || new URLSearchParams(location.search).get('session');
    if (initial) {
      setSelectedId(initial);
      setLoadingDetail(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* 壳层切换会话（例如命令面板/首页）时同步 */
  useEffect(() => {
    if (sessionId === undefined) return;
    setSelectedId((prev) => {
      const next = sessionId || undefined;
      return prev === next ? prev : next;
    });
  }, [sessionId]);

  /* 选中会话：加载详情 + 轮询 */
  useEffect(() => {
    if (!selectedId) return undefined;
    let alive = true;
    setLoadingDetail(true);
    const tick = async () => {
      if (!alive) return;
      await loadSession(selectedId);
      if (alive) setLoadingDetail(false);
      loadSessions();
    };
    tick();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  useEffect(() => {
    if (!selectedId || !isActive) return undefined;
    const timer = window.setInterval(() => {
      loadSession(selectedId);
      loadSessions();
    }, 1400);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, isActive]);

  /* 报告产物：读取文本用于预览 */
  useEffect(() => {
    if (!selectedId || !reportArtifact) {
      setReportText('');
      setReportError('');
      setShowReport(false);
      return;
    }
    let alive = true;
    setReportLoading(true);
    setReportError('');
    axios
      .get(`/api/agent/sessions/${selectedId}/artifacts/${reportArtifact.id}/file`, {
        params: { inline: 1 },
        responseType: 'text',
        transformResponse: [(data) => data],
      })
      .then((r) => {
        if (alive) setReportText(typeof r.data === 'string' ? r.data : String(r.data || ''));
      })
      .catch(() => {
        if (alive) setReportError('报告读取失败，可点击下载查看');
      })
      .finally(() => {
        if (alive) setReportLoading(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, reportArtifact?.id]);

  /* 新事件到达时自动滚动到底部；任务结束时强制展示结论（用户主动上翻后不再打扰） */
  useEffect(() => {
    const el = timelineRef.current;
    if (!el) return;
    if (stickRef.current || isTerminal) {
      el.scrollTop = el.scrollHeight;
    }
  }, [events.length, detail?.status, isTerminal]);

  function handleTimelineScroll() {
    const el = timelineRef.current;
    if (!el) return;
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }

  /* 切换会话时重置局部 UI 状态 */
  useEffect(() => {
    setApprovalComment('');
    setConfirmStop(false);
    setSteerText('');
    setPreviewShot(null);
    setExpandedThoughts({});
    stickRef.current = true;
  }, [selectedId]);

  /* ── 操作 ── */

  function selectSession(id: string) {
    setPanel('tasks');
    setSelectedId(id);
    history.replace({ pathname: '/harness', search: `?session=${id}` });
    onSessionChange?.(id);
  }

  function clearSelection() {
    setSelectedId(undefined);
    setDetail(null);
    setEvents([]);
    setArtifacts([]);
    setLoadingDetail(false);
    history.replace({ pathname: '/harness' });
    onSessionChange?.(null);
    window.setTimeout(() => goalRef.current?.focus(), 50);
  }

  async function startSession() {
    const text = goal.trim();
    if (!text) {
      Message.warning('请先描述你的测试目标');
      goalRef.current?.focus();
      return;
    }
    if (creating) return;
    const pid = projectId || projects[0]?.id;
    if (!pid) {
      Message.warning('还没有可用项目，请先在「项目管理」中创建项目');
      return;
    }
    setCreating(true);
    try {
      const r = await axios.post('/api/agent/sessions', {
        goal: text,
        project_id: pid,
        profile_name: profileName || 'test-engineer',
        title: text.replace(/\s+/g, ' ').trim().slice(0, 60),
        auto_start: true,
      });
      const id = r.data?.id;
      if (!id) throw new Error('创建任务失败');
      setGoal('');
      setSelectedId(id);
      setDetail(null);
      setEvents([]);
      setArtifacts([]);
      setLoadingDetail(true);
      history.replace({ pathname: '/harness', search: `?session=${id}` });
      await loadSessions();
    } catch (e: any) {
      Message.error(errText(e, '创建任务失败'));
    } finally {
      setCreating(false);
    }
  }

  async function sendSteer() {
    const text = steerText.trim();
    if (!text || !selectedId || sendingSteer) return;
    setSendingSteer(true);
    try {
      await axios.post(`/api/agent/sessions/${selectedId}/messages`, { content: text });
      setSteerText('');
      Message.success('已发送，Agent 将在下一轮读取');
      await loadSession(selectedId);
    } catch (e: any) {
      Message.error(errText(e, '发送失败'));
    } finally {
      setSendingSteer(false);
    }
  }

  async function decide(approvalId: number, approved: boolean) {
    if (decidingId !== null) return;
    setDecidingId(approvalId);
    try {
      await axios.post(`/api/agent/approvals/${approvalId}/decision`, {
        approved,
        comment: approvalComment.trim(),
      });
      setApprovalComment('');
      Message.success(approved ? '已批准，Agent 继续执行' : '已拒绝该工具调用');
      if (selectedId) await loadSession(selectedId);
      await loadSessions();
    } catch (e: any) {
      Message.error(errText(e, '审批失败'));
    } finally {
      setDecidingId(null);
    }
  }

  async function control(action: 'pause' | 'resume' | 'stop') {
    if (!selectedId || busyControl) return;
    if (action === 'stop' && !confirmStop) {
      setConfirmStop(true);
      window.setTimeout(() => setConfirmStop(false), 3500);
      return;
    }
    setBusyControl(true);
    try {
      await axios.post(`/api/agent/sessions/${selectedId}/${action}`);
      setConfirmStop(false);
      await loadSession(selectedId);
      await loadSessions();
    } catch (e: any) {
      Message.error(errText(e, '操作失败'));
    } finally {
      setBusyControl(false);
    }
  }

  async function rerun() {
    if (!detail || creating) return;
    setCreating(true);
    try {
      const r = await axios.post('/api/agent/sessions', {
        goal: detail.goal,
        project_id: detail.project_id || projectId || projects[0]?.id,
        profile_name: detail.profile_name || 'test-engineer',
        title: detail.title,
        auto_start: true,
      });
      const id = r.data?.id;
      if (!id) throw new Error('创建任务失败');
      setSelectedId(id);
      setDetail(null);
      setEvents([]);
      setArtifacts([]);
      setLoadingDetail(true);
      history.replace({ pathname: '/harness', search: `?session=${id}` });
      await loadSessions();
    } catch (e: any) {
      Message.error(errText(e, '重新执行失败'));
    } finally {
      setCreating(false);
    }
  }

  async function logout() {
    try {
      await axios.post('/api/auth/logout');
    } catch {
      /* ignore */
    }
    localStorage.removeItem('userStatus');
    window.location.href = '/login';
  }

  function openExample(ex: { goal: string; profile: string }) {
    setGoal(ex.goal);
    if (profiles.some((p) => p.name === ex.profile)) setProfileName(ex.profile);
    window.setTimeout(() => goalRef.current?.focus(), 30);
  }

  /* ── 渲染 ── */

  const statusLabel = detail ? STATUS_LABEL[detail.status] || detail.status : '';
  const statusClass = detail ? styles[`status_${detail.status}`] || '' : '';

  return (
    <div className={embedded ? styles.embedRoot : styles.page}>
      {/* 侧栏 */}
      <aside className={styles.sidebar}>
        {!embedded && (
          <div className={styles.brand}>
            <div className={styles.brandMark}>V</div>
            <div className={styles.brandText}>
              <div className={styles.brandName}>VoyanTest</div>
              <div className={styles.brandSub}>HARNESS WORKSPACE</div>
            </div>
          </div>
        )}

        <div className={styles.p1Nav}>
          {([
            { key: 'tasks', label: '测试任务' },
            { key: 'teams', label: '协作任务' },
            { key: 'knowledge', label: '知识库' },
          ] as const).map((item) => (
            <button
              key={item.key}
              type="button"
              className={`${styles.p1NavItem} ${panel === item.key ? styles.p1NavItemActive : ''}`}
              onClick={() => setPanel(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>

        {panel === 'tasks' && (
          <>
            <button type="button" className={styles.newTask} onClick={clearSelection}>
              <IconPlus style={{ fontSize: 16 }} />
              <span>新建测试任务</span>
              <kbd>N</kbd>
            </button>

            <div className={styles.sideLabel}>
              <span>任务</span>
              <Tooltip content="刷新任务列表">
                <button type="button" className={styles.iconBtn} onClick={() => loadSessions()}>
                  <IconRefresh style={{ fontSize: 14 }} />
                </button>
              </Tooltip>
            </div>

            <div className={styles.sessionList}>
              {sessions.length === 0 && (
                <div className={styles.sideEmpty}>
                  <IconRobot style={{ fontSize: 22 }} />
                  <span>还没有测试任务</span>
                  <em>在右侧描述一个测试目标，Harness 会替你执行。</em>
                </div>
              )}
              {sessions.map((s) => {
                const active = s.id === selectedId;
                return (
                  <button
                    key={s.id}
                    type="button"
                    className={`${styles.sessionItem} ${active ? styles.sessionItemActive : ''}`}
                    onClick={() => selectSession(s.id)}
                  >
                    <span className={`${styles.statusDot} ${styles[`status_${s.status}`] || ''}`} />
                    <span className={styles.sessionBody}>
                      <span className={styles.sessionTitle}>{s.title || s.goal || '未命名任务'}</span>
                      <span className={styles.sessionMeta}>
                        {s.project_name || '未选项目'} · {fmtTime(s.created_at)}
                      </span>
                    </span>
                    {s.status === 'waiting_approval' && <span className={styles.waitingPulse} />}
                  </button>
                );
              })}
            </div>
          </>
        )}

        {panel !== 'tasks' && (
          <div className={styles.p1SideHint}>
            {panel === 'teams'
              ? '把测试目标交给一支 Agent 团队：规划、执行、交叉评审，产出可交付报告。'
              : '沉淀项目测试经验；新会话会按目标自动检索并注入上下文。'}
          </div>
        )}

        {!embedded && (
        <div className={styles.sideFooter}>
          <div className={styles.connRow}>
            <span className={`${styles.connDot} ${health === 'ok' ? styles.connOk : health === 'down' ? styles.connDown : ''}`} />
            <span>{health === 'ok' ? '本地引擎已连接' : health === 'down' ? '引擎连接异常' : '连接检测中…'}</span>
          </div>
          <div className={styles.sideProject}>
            <span className={styles.sideProjectLabel}>当前项目</span>
            <Select
              size="small"
              value={projectId}
              options={projectOptions}
              placeholder="选择项目"
              onChange={(v) => setGlobalProjectId(Number(v))}
              style={{ width: '100%' }}
            />
          </div>
          <div className={styles.sideLinks}>
            <a href="/testcases/functional">用例资产</a>
            <a href="/execution_center">执行中心</a>
            <a href="/reports">执行报告</a>
            <a href="/settings">系统设置</a>
          </div>
          <div className={styles.userRow}>
            <span className={styles.avatar}>{(user?.username || 'U').slice(0, 1).toUpperCase()}</span>
            <span className={styles.userName}>{user?.username || '未登录'}</span>
            <span className={styles.userRole}>{user?.role === 'admin' ? '管理员' : '成员'}</span>
            <Tooltip content="退出登录">
              <button type="button" className={styles.iconBtn} onClick={logout}>
                <IconClose style={{ fontSize: 14 }} />
              </button>
            </Tooltip>
          </div>
        </div>
        )}
      </aside>

      {/* 主区 */}
      <main className={styles.main}>
        {panel === 'tasks' && (
        <>
        {embedded && !selectedId && (
          <div className={styles.embedEmpty}>
            <div className={styles.embedEmptyIcon}><IconRobot /></div>
            <div className={styles.embedEmptyTitle}>任务工作台</div>
            <div className={styles.embedEmptyDesc}>
              在上方 AI 指挥台输入测试目标，Harness 会创建会话并在这里展开执行轨迹与审批；也可以从左侧任务列表选择一条最近会话。
            </div>
            <div className={styles.embedEmptyTips}>
              <span><IconRobot /> 自主规划与执行</span>
              <span><IconExclamationCircle /> 高风险动作人工审批</span>
              <span><IconFile /> 截图、报告与结论留证</span>
            </div>
            <div className={styles.embedEmptyActions}>
              <Button type="primary" icon={<IconPlus />} onClick={() => { setPanel('teams'); }}>
                查看协作团队
              </Button>
              <Button icon={<IconFile />} onClick={() => { setPanel('knowledge'); }}>
                浏览项目知识库
              </Button>
            </div>
          </div>
        )}

        {!embedded && !selectedId && (
          <div className={styles.home}>
            <div className={styles.topbar}>
              <div className={styles.topbarLeft}>
                <span className={styles.crumb}>工作台</span>
                <span className={styles.crumbSep}>/</span>
                <span className={styles.crumbActive}>新建任务</span>
              </div>
              <div className={styles.topbarRight}>
                <span className={styles.modelHint}>
                  <IconThunderbolt style={{ fontSize: 13 }} /> 沿用系统模型配置
                </span>
              </div>
            </div>

            <div className={styles.homeScroll}>
              <div className={styles.homeInner}>
                <div className={styles.hero}>
                  <div className={styles.eyebrow}>
                    <span className={styles.eyebrowDot} />
                    AGENTIC TESTING WORKSPACE
                  </div>
                  <h1 className={styles.heroTitle}>
                    把测试目标交给 Harness，
                    <br />
                    在真实浏览器里得到<span className={styles.heroAccent}>可验证的结论</span>。
                  </h1>
                  <p className={styles.heroSub}>
                    Agent 会自己规划步骤、调用浏览器与平台工具、在关键动作前请求你的审批，
                    并把执行轨迹、截图证据与测试报告留在同一处。
                  </p>
                  <div className={styles.chips}>
                    <span className={styles.chip}><IconRobot style={{ fontSize: 14 }} /> 自主规划</span>
                    <span className={styles.chip}><IconCheck style={{ fontSize: 14 }} /> 真实浏览器</span>
                    <span className={styles.chip}><IconThunderbolt style={{ fontSize: 14 }} /> 平台用例执行</span>
                    <span className={styles.chip}><IconFile style={{ fontSize: 14 }} /> 证据与报告</span>
                  </div>
                </div>

                <div className={styles.composer}>
                  <div className={styles.composerHead}>
                    <div className={styles.composerLabel}>
                      <span className={styles.pulse} />
                      描述这次测试
                    </div>
                    <div className={styles.composerPicks}>
                      <Select
                        size="small"
                        value={profileName}
                        options={profileOptions}
                        onChange={(v) => setProfileName(String(v))}
                        placeholder="执行角色"
                        style={{ width: 160 }}
                      />
                      <Select
                        size="small"
                        value={projectId}
                        options={projectOptions}
                        onChange={(v) => setGlobalProjectId(Number(v))}
                        placeholder="选择项目"
                        style={{ width: 180 }}
                      />
                    </div>
                  </div>
                  <Input.TextArea
                    ref={goalRef as any}
                    className={styles.goalInput}
                    value={goal}
                    onChange={(v) => setGoal(v)}
                    placeholder={'例如：验证登录流程，用 admin / Admin@2024 登录，确认进入工作台并截图留证；\n或：回归项目 47 的 API 自检用例（805），读取结果并给出报告。'}
                    autoSize={{ minRows: 4, maxRows: 9 }}
                    onKeyDown={(e: any) => {
                      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                        e.preventDefault();
                        startSession();
                      }
                    }}
                  />
                  <div className={styles.composerFoot}>
                    <div className={styles.composerHint}>
                      {selectedProfile?.description || 'Agent 会规划、执行、留证并汇总报告。'}
                      <span className={styles.kbdHint}>Ctrl / ⌘ + Enter 发送</span>
                    </div>
                    <Button
                      type="primary"
                      className={styles.startBtn}
                      icon={creating ? undefined : <IconSend />}
                      loading={creating}
                      onClick={startSession}
                      disabled={!goal.trim()}
                    >
                      {creating ? '正在创建…' : '开始测试'}
                    </Button>
                  </div>
                </div>

                <div className={styles.sectionRow}>
                  <span className={styles.sectionTitle}>从一个示例开始</span>
                  <span className={styles.sectionHint}>点击填入目标，可继续编辑</span>
                </div>
                <div className={styles.examples}>
                  {examples.map((ex, idx) => (
                    <button
                      key={ex.title}
                      type="button"
                      className={styles.exampleCard}
                      onClick={() => openExample(ex)}
                    >
                      <div className={styles.exampleIndex}>0{idx + 1}</div>
                      <div className={styles.exampleTitle}>{ex.title}</div>
                      <div className={styles.exampleDesc}>{ex.desc}</div>
                      <span className={styles.exampleArrow}>
                        使用模板 <IconSend style={{ fontSize: 12 }} />
                      </span>
                    </button>
                  ))}
                </div>

                {sessions.length > 0 && (
                  <>
                    <div className={styles.sectionRow}>
                      <span className={styles.sectionTitle}>最近任务</span>
                      <button type="button" className={styles.linkBtn} onClick={() => loadSessions()}>
                        刷新
                      </button>
                    </div>
                    <div className={styles.recentList}>
                      {sessions.slice(0, 4).map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          className={styles.recentItem}
                          onClick={() => selectSession(s.id)}
                        >
                          <span className={`${styles.statusDot} ${styles[`status_${s.status}`] || ''}`} />
                          <span className={styles.recentTitle}>{s.title || s.goal}</span>
                          <span className={styles.recentMeta}>
                            {STATUS_LABEL[s.status] || s.status} · {fmtTime(s.updated_at || s.created_at)}
                          </span>
                        </button>
                      ))}
                    </div>
                  </>
                )}

                <div className={styles.homeFoot}>
                  VoyanTest Harness · P0 · 目标 → 执行 → 证据 → 结论
                </div>
              </div>
            </div>
          </div>
        )}

        {selectedId && (
          <div className={styles.workspace}>
            <div className={styles.wsHeader}>
              <div className={styles.wsHeaderTop}>
                <div className={styles.wsTitleRow}>
                  <button type="button" className={styles.backBtn} onClick={clearSelection}>
                    <IconArrowLeft style={{ fontSize: 15 }} />
                  </button>
                  <span className={styles.wsCrumb}>任务</span>
                  <span className={styles.crumbSep}>/</span>
                  <span className={styles.wsCrumbActive}>{detail?.profile_display_name || detail?.profile_name || 'Harness'}</span>
                </div>
                <div className={styles.wsActions}>
                  {isActive && detail?.status !== 'waiting_approval' && (
                    <>
                      {detail?.status === 'paused' ? (
                        <Button size="small" icon={<IconPlayArrow />} onClick={() => control('resume')} disabled={busyControl}>
                          继续
                        </Button>
                      ) : (
                        <Button size="small" icon={<IconPause />} onClick={() => control('pause')} disabled={busyControl || detail?.status !== 'running'}>
                          暂停
                        </Button>
                      )}
                    </>
                  )}
                  {isActive && (
                    <Button
                      size="small"
                      status="danger"
                      icon={<IconStop />}
                      onClick={() => control('stop')}
                      disabled={busyControl}
                      className={confirmStop ? styles.stopConfirm : ''}
                    >
                      {confirmStop ? '再点一次确认停止' : '停止'}
                    </Button>
                  )}
                  <Tooltip content="刷新">
                    <Button size="small" icon={<IconRefresh />} onClick={() => loadSession(selectedId)} disabled={loadingDetail} />
                  </Tooltip>
                </div>
              </div>

              {detail ? (
                <>
                  <div className={styles.wsTitleLine}>
                    <h2 className={styles.wsTitle}>{detail.title || detail.goal || '未命名任务'}</h2>
                    <span className={`${styles.statusPill} ${statusClass}`}>
                      {isActive && detail.status === 'running' && <span className={styles.pulse} />}
                      {isActive && detail.status === 'queued' && <Spin size={10} />}
                      {statusLabel}
                    </span>
                  </div>
                  <div className={styles.wsMeta}>
                    <span className={styles.metaItem}><IconThunderbolt style={{ fontSize: 13 }} /> {detail.model || '系统默认模型'}</span>
                    <span className={styles.metaItem}><IconFile style={{ fontSize: 13 }} /> 首轮 {detail.turns_used ?? 0} 轮 / {detail.tool_calls_used ?? 0} 次工具</span>
                    {detail.project_name && <span className={styles.metaItem}>项目：{detail.project_name}</span>}
                    <span className={styles.metaItem}>创建于 {fmtTime(detail.created_at)}</span>
                    {detail.finished_at && <span className={styles.metaItem}>结束于 {fmtTime(detail.finished_at)}</span>}
                  </div>
                  <div className={styles.wsGoal} title={detail.goal}>
                    <span className={styles.wsGoalLabel}>目标</span>
                    <span className={styles.wsGoalText}>{detail.goal}</span>
                  </div>
                </>
              ) : (
                <div className={styles.wsLoading}><Spin size={14} /> 正在加载任务…</div>
              )}
            </div>

            <SessionP1Actions sessionId={selectedId} />

            {pendingApprovals.map((ap) => (
              <div key={ap.id} className={styles.approval}>
                <div className={styles.approvalIcon}>
                  <IconExclamationCircle style={{ fontSize: 20 }} />
                </div>
                <div className={styles.approvalBody}>
                  <div className={styles.approvalTitle}>
                    Agent 请求执行高风险工具 <code>{ap.tool_name}</code>，需要你的审批
                  </div>
                  <div className={styles.approvalArgs}>
                    <span>调用参数</span>
                    <pre>{safeJson(ap.arguments, 1600)}</pre>
                  </div>
                  <div className={styles.approvalRow}>
                    <Input
                      className={styles.approvalInput}
                      value={approvalComment}
                      onChange={(v) => setApprovalComment(v)}
                      placeholder="审批备注（可选），例如：仅允许执行本次用例"
                      maxLength={500}
                    />
                    <Button
                      type="primary"
                      icon={<IconCheck />}
                      loading={decidingId === ap.id}
                      onClick={() => decide(ap.id, true)}
                    >
                      批准执行
                    </Button>
                    <Button
                      status="danger"
                      icon={<IconClose />}
                      loading={decidingId === ap.id}
                      onClick={() => decide(ap.id, false)}
                    >
                      拒绝
                    </Button>
                  </div>
                </div>
              </div>
            ))}

            <div className={styles.wsBody}>
              <div className={styles.timelineWrap}>
                <div className={styles.timeline} ref={timelineRef} onScroll={handleTimelineScroll}>
                  {loadingDetail && !detail && (
                    <div className={styles.timelineEmpty}><Spin size={18} /> 正在连接任务…</div>
                  )}
                  {detail && timeline.length === 0 && (
                    <div className={styles.timelineEmpty}>
                      <IconRobot style={{ fontSize: 26 }} />
                      <span>Agent 正在启动…</span>
                    </div>
                  )}
                  {timeline.map((item) => {
                    if (item.kind === 'thought') {
                      const long = item.text.length > 240;
                      const expanded = Boolean(expandedThoughts[item.seq]);
                      const shown = long && !expanded ? `${item.text.slice(0, 240)}…` : item.text;
                      return (
                        <div key={`t-${item.seq}`} className={styles.agentMsg}>
                          <div className={styles.agentAvatar}><IconRobot style={{ fontSize: 15 }} /></div>
                          <div className={styles.agentBubble}>
                            <div className={styles.agentLabel}>Agent</div>
                            <div className={styles.agentText}>{shown}</div>
                            {long && (
                              <button
                                type="button"
                                className={styles.expandBtn}
                                onClick={() => setExpandedThoughts((m) => ({ ...m, [item.seq]: !expanded }))}
                              >
                                {expanded ? '收起' : '展开全文'}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    }
                    if (item.kind === 'tool') {
                      return (
                        <div key={`u-${item.seq}`} className={styles.toolCard}>
                          <div className={styles.toolHead}>
                            <span className={styles.toolIcon}><IconThunderbolt style={{ fontSize: 13 }} /></span>
                            <span className={styles.toolName}>{item.name}</span>
                            {item.running ? (
                              <span className={styles.toolRunning}><Spin size={10} /> 执行中</span>
                            ) : item.ok ? (
                              <span className={styles.toolOk}><IconCheck style={{ fontSize: 12 }} /> 成功</span>
                            ) : (
                              <span className={styles.toolFail}><IconCloseCircle style={{ fontSize: 12 }} /> 失败</span>
                            )}
                            {typeof item.durationMs === 'number' && (
                              <span className={styles.toolDuration}>{item.durationMs}ms</span>
                            )}
                          </div>
                          {item.args && Object.keys(item.args).length > 0 && (
                            <div className={styles.toolArgs}>
                              <span>入参</span>
                              <code>{safeJson(item.args, 360)}</code>
                            </div>
                          )}
                          {item.summary && <div className={styles.toolSummary}>{item.summary}</div>}
                        </div>
                      );
                    }
                    if (item.kind === 'user') {
                      return (
                        <div key={`m-${item.seq}`} className={styles.userMsg}>
                          <div className={styles.userBubble}>
                            <div className={styles.userLabel}><IconUser style={{ fontSize: 13 }} /> 你</div>
                            <div className={styles.userText}>{item.text}</div>
                          </div>
                        </div>
                      );
                    }
                    if (item.kind === 'system') {
                      return (
                        <div key={`s-${item.seq}`} className={styles.sysLine}>
                          <span>{item.text}</span>
                        </div>
                      );
                    }
                    if (item.kind === 'error') {
                      return (
                        <div key={`e-${item.seq}`} className={styles.errorMsg}>
                          <IconExclamationCircle style={{ fontSize: 16 }} />
                          <span>{item.text}</span>
                        </div>
                      );
                    }
                    if (item.kind === 'finish') {
                      const ok = item.status === 'completed';
                      return (
                        <div key={`f-${item.seq}`} className={`${styles.finishCard} ${ok ? '' : styles.finishFail}`}>
                          <div className={styles.finishHead}>
                            <span className={styles.finishIcon}>{ok ? <IconCheck style={{ fontSize: 16 }} /> : <IconClose style={{ fontSize: 16 }} />}</span>
                            <span className={styles.finishTitle}>{ok ? '测试结论' : '任务结束'}</span>
                            <span className={styles.finishStats}>
                              {typeof item.turns === 'number' && `轮次 ${item.turns}`}
                              {typeof item.toolCalls === 'number' && ` · 工具 ${item.toolCalls}`}
                              {' · '}{STATUS_LABEL[item.status] || item.status}
                            </span>
                          </div>
                          {item.error && <div className={styles.finishError}>{item.error}</div>}
                          {item.summary ? (
                            <div className={styles.finishBody}>
                              <Markdown text={item.summary} />
                            </div>
                          ) : (
                            <div className={styles.finishEmpty}>Agent 未提供文字结论，请查看右侧证据与报告。</div>
                          )}
                        </div>
                      );
                    }
                    return null;
                  })}
                  {isActive && detail?.status === 'running' && (
                    <div className={styles.typingRow}>
                      <span className={styles.typingDot} />
                      <span className={styles.typingDot} />
                      <span className={styles.typingDot} />
                      <span>Agent 正在执行下一步…</span>
                    </div>
                  )}
                </div>

                <div className={styles.steerBar}>
                  {!isTerminal ? (
                    <>
                      <Input.TextArea
                        className={styles.steerInput}
                        value={steerText}
                        onChange={(v) => setSteerText(v)}
                        placeholder={
                          detail?.status === 'waiting_approval'
                            ? '先在上方处理审批，再补充要求…'
                            : '补充要求 / 提问 / 纠偏，Agent 将在下一轮读取…'
                        }
                        autoSize={{ minRows: 1, maxRows: 4 }}
                        onKeyDown={(e: any) => {
                          if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault();
                            sendSteer();
                          }
                        }}
                      />
                      <Button
                        type="primary"
                        icon={<IconSend />}
                        loading={sendingSteer}
                        onClick={sendSteer}
                        disabled={!steerText.trim()}
                      >
                        发送
                      </Button>
                    </>
                  ) : (
                    <div className={styles.steerClosed}>
                      <span>本次任务已结束，你可以基于同一目标重新运行。</span>
                      <Button type="primary" icon={<IconRefresh />} loading={creating} onClick={rerun}>
                        重新执行
                      </Button>
                    </div>
                  )}
                </div>
              </div>

              <aside className={styles.evidence}>
                <div className={styles.evidenceHead}>
                  <span className={styles.evidenceTitle}>证据与产物</span>
                  <span className={styles.evidenceCount}>{artifacts.length}</span>
                </div>
                <div className={styles.evidenceBody}>
                  {artifacts.length === 0 && (
                    <div className={styles.emptyEvidence}>
                      <IconImage style={{ fontSize: 24 }} />
                      <span>Agent 的截图与报告会出现在这里</span>
                      <em>关键步骤会通过 browser_screenshot 留证</em>
                    </div>
                  )}

                  {screenshots.length > 0 && (
                    <>
                      <div className={styles.evidenceLabel}>最新截图</div>
                      {latestShot && (
                        <button
                          type="button"
                          className={styles.latestShot}
                          onClick={() => setPreviewShot(latestShot)}
                          title="点击查看大图"
                        >
                          <img
                            src={`/api/agent/sessions/${selectedId}/artifacts/${latestShot.id}/file?inline=1`}
                            alt={latestShot.name}
                          />
                          <span className={styles.shotCaption}>{latestShot.name}</span>
                        </button>
                      )}
                      {screenshots.length > 1 && (
                        <div className={styles.shotGrid}>
                          {screenshots.slice(1).map((a) => (
                            <button
                              key={a.id}
                              type="button"
                              className={styles.shotThumb}
                              onClick={() => setPreviewShot(a)}
                              title={a.name}
                            >
                              <img
                                src={`/api/agent/sessions/${selectedId}/artifacts/${a.id}/file?inline=1`}
                                alt={a.name}
                              />
                            </button>
                          ))}
                        </div>
                      )}
                    </>
                  )}

                  {reportArtifact && (
                    <>
                      <div className={styles.evidenceLabelRow}>
                        <span className={styles.evidenceLabel}>测试报告</span>
                        <div className={styles.reportActions}>
                          <button
                            type="button"
                            className={styles.reportToggle}
                            onClick={() => setShowReport((v) => !v)}
                          >
                            {showReport ? '收起' : '预览'}
                          </button>
                          <a
                            className={styles.reportDownload}
                            href={`/api/agent/sessions/${selectedId}/artifacts/${reportArtifact.id}/file`}
                          >
                            <IconDownload style={{ fontSize: 13 }} /> 下载
                          </a>
                        </div>
                      </div>
                      {showReport && (
                        <div className={styles.reportBox}>
                          {reportLoading && <div className={styles.reportLoading}><Spin size={12} /> 加载报告…</div>}
                          {reportError && <div className={styles.reportErr}>{reportError}</div>}
                          {!reportLoading && !reportError && <Markdown text={reportText || '（报告为空）'} />}
                        </div>
                      )}
                      {!showReport && (
                        <button type="button" className={styles.reportCard} onClick={() => setShowReport(true)}>
                          <span className={styles.reportFileIcon}><IconFile style={{ fontSize: 18 }} /></span>
                          <span className={styles.reportCardBody}>
                            <strong>report.md</strong>
                            <em>会话结束时自动生成 · 点击预览</em>
                          </span>
                          <IconArrowLeft style={{ fontSize: 14 }} className={styles.reportArrow} />
                        </button>
                      )}
                    </>
                  )}

                  {detail && (
                    <div className={styles.evidenceStats}>
                      <div className={styles.statCell}>
                        <span>状态</span>
                        <strong>{statusLabel}</strong>
                      </div>
                      <div className={styles.statCell}>
                        <span>轮次</span>
                        <strong>{detail.turns_used ?? 0}</strong>
                      </div>
                      <div className={styles.statCell}>
                        <span>工具调用</span>
                        <strong>{detail.tool_calls_used ?? 0}</strong>
                      </div>
                      <div className={styles.statCell}>
                        <span>产物</span>
                        <strong>{artifacts.length}</strong>
                      </div>
                    </div>
                  )}
                </div>
              </aside>
            </div>
          </div>
        )}
        </>
        )}

        {panel === 'teams' && (
          <TeamPanel projectId={projectId} onOpenSession={(sid) => selectSession(sid)} />
        )}

        {panel === 'knowledge' && <KnowledgePanel projectId={projectId} />}
      </main>

      {previewShot && selectedId && (
        <div className={styles.lightbox} onClick={() => setPreviewShot(null)}>
          <div className={styles.lightboxInner} onClick={(e) => e.stopPropagation()}>
            <div className={styles.lightboxHead}>
              <span>{previewShot.name}</span>
              <button type="button" className={styles.iconBtn} onClick={() => setPreviewShot(null)}>
                <IconClose style={{ fontSize: 16 }} />
              </button>
            </div>
            <img
              className={styles.lightboxImg}
              src={`/api/agent/sessions/${selectedId}/artifacts/${previewShot.id}/file?inline=1`}
              alt={previewShot.name}
            />
          </div>
        </div>
      )}
    </div>
  );
}
