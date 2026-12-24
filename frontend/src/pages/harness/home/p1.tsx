import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Message, Popconfirm, Select, Spin, Tag, Tooltip } from '@arco-design/web-react';
import {
  IconCheckCircle, IconCloseCircle, IconCopy, IconDelete, IconFile, IconPlus, IconRefresh,
  IconSafe, IconShareAlt, IconThunderbolt,
} from '@arco-design/web-react/icon';
import axios from 'axios';
import styles from './workspace.module.less';

/* ───────────────────────────── 类型 ───────────────────────────── */

interface TeamTask {
  id: number;
  seq: number;
  title: string;
  goal: string;
  status: string;
  session_id?: string | null;
  result_summary?: string;
  error?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  session?: {
    id: string;
    status: string;
    turns_used?: number;
    tool_calls_used?: number;
    last_error?: string | null;
  } | null;
}

interface TeamEvent {
  id: number;
  seq: number;
  type: string;
  payload?: any;
  summary?: string;
  created_at?: string;
}

interface TeamItem {
  id: string;
  project_id?: number | null;
  project_name?: string | null;
  title: string;
  goal: string;
  status: string;
  max_parallel?: number;
  worker_profile_name?: string | null;
  reviewer_verdict?: string | null;
  summary?: string;
  report_path?: string | null;
  error?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
}

interface TeamDetail extends TeamItem {
  tasks: TeamTask[];
  events: TeamEvent[];
  pending_approvals?: { id: number; session_id: string; tool_name: string }[];
}

interface KnowledgeItem {
  id: number;
  project_id?: number | null;
  title: string;
  content: string;
  tags?: string;
  source_session_id?: string | null;
  source_team_id?: string | null;
  created_by?: number | null;
  created_at?: string | null;
}

const TEAM_STATUS: Record<string, { label: string; color: string }> = {
  queued: { label: '排队中', color: 'gray' },
  planning: { label: '规划中', color: 'arcoblue' },
  running: { label: '执行中', color: 'blue' },
  reviewing: { label: '交叉评审中', color: 'purple' },
  completed: { label: '已完成', color: 'green' },
  failed: { label: '失败', color: 'red' },
  cancelled: { label: '已取消', color: 'gray' },
};
const TASK_STATUS: Record<string, { label: string; color: string }> = {
  queued: { label: '排队中', color: 'gray' },
  running: { label: '执行中', color: 'blue' },
  completed: { label: '已完成', color: 'green' },
  failed: { label: '失败', color: 'red' },
  cancelled: { label: '已取消', color: 'gray' },
};
const VERDICT_LABEL: Record<string, string> = {
  approve: '通过',
  needs_review: '需要人工复核',
  reject: '不通过',
};
const ACTIVE_TEAM = ['queued', 'planning', 'running', 'reviewing'];

function fmtClock(value?: string | null): string {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  return sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function apiErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback;
}

async function copyText(text: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 降级到 prompt */
  }
  window.prompt('复制下方链接', text);
  return false;
}

/* ─────────────────────── 会话级 P1 操作条 ─────────────────────── */

export function SessionP1Actions({ sessionId }: { sessionId: string }) {
  const [busy, setBusy] = useState<string>('');
  const [caseId, setCaseId] = useState<number | null>(null);

  async function solidify() {
    setBusy('solidify');
    try {
      const r = await axios.post(`/api/harness/sessions/${sessionId}/solidify`, {});
      const data = r.data || {};
      setCaseId(data.case_id || null);
      Message.success(`已固化为 UI 用例 #${data.case_id}（${data.step_count || 0} 步）${data.updated ? '，已更新' : ''}`);
    } catch (e) {
      Message.error(apiErr(e, '固化失败'));
    } finally {
      setBusy('');
    }
  }

  async function share() {
    setBusy('share');
    try {
      const r = await axios.post(`/api/harness/sessions/${sessionId}/share`, {});
      const url = `${window.location.origin}${r.data?.url || ''}`;
      await copyText(url);
      Message.success('只读分享链接已复制');
    } catch (e) {
      Message.error(apiErr(e, '生成分享链接失败'));
    } finally {
      setBusy('');
    }
  }

  return (
    <div className={styles.p1ActionRow}>
      <span className={styles.p1ActionLabel}>
        <IconSafe style={{ fontSize: 13 }} /> Harness P1
      </span>
      <Button size="mini" icon={<IconFile />} href={`/api/harness/sessions/${sessionId}/report`} target="_blank">
        查看报告
      </Button>
      <Button size="mini" href={`/api/harness/sessions/${sessionId}/report?format=pdf`} target="_blank">
        PDF
      </Button>
      <Tooltip content="把这次浏览器操作固化为可独立回放的 UI 用例（不调用 LLM）">
        <Button size="mini" icon={<IconThunderbolt />} loading={busy === 'solidify'} disabled={!!busy} onClick={solidify}>
          固化为用例
        </Button>
      </Tooltip>
      <Button size="mini" icon={<IconShareAlt />} loading={busy === 'share'} disabled={!!busy} onClick={share}>
        只读分享
      </Button>
      {caseId != null && <span className={styles.p1ActionHint}>用例 #{caseId} 已生成</span>}
    </div>
  );
}

/* ─────────────────────────── 协作任务面板 ─────────────────────────── */

export function TeamPanel({
  projectId,
  onOpenSession,
}: {
  projectId?: number;
  onOpenSession: (sessionId: string) => void;
}) {
  const [teams, setTeams] = useState<TeamItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | undefined>(undefined);
  const [detail, setDetail] = useState<TeamDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [goal, setGoal] = useState('');
  const [title, setTitle] = useState('');
  const [maxParallel, setMaxParallel] = useState(2);
  const [creating, setCreating] = useState(false);
  const [err, setErr] = useState('');
  const selectedRef = useRef<string | undefined>(undefined);
  selectedRef.current = selectedId;

  const loadTeams = useCallback(async () => {
    setLoading(true);
    try {
      const r = await axios.get('/api/harness/teams', { params: { project_id: projectId || undefined, limit: 30 } });
      const items: TeamItem[] = r.data?.items || [];
      setTeams(items);
      setErr('');
      if (!selectedRef.current && items.length) {
        setSelectedId(items[0].id);
      }
    } catch (e) {
      setErr(apiErr(e, '加载协作任务失败'));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  const loadDetail = useCallback(async (id: string, silent = false) => {
    if (!silent) setDetailLoading(true);
    try {
      const r = await axios.get(`/api/harness/teams/${id}`);
      setDetail(r.data);
    } catch (e) {
      if (!silent) setErr(apiErr(e, '加载协作详情失败'));
    } finally {
      if (!silent) setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTeams();
  }, [loadTeams]);

  useEffect(() => {
    if (selectedId) {
      setDetail(null);
      void loadDetail(selectedId);
    } else {
      setDetail(null);
    }
  }, [selectedId, loadDetail]);

  /* 活跃团队轮询：协作是后台异步执行的，工作台需要自动刷新子任务与事件 */
  const detailActive = Boolean(detail && ACTIVE_TEAM.includes(detail.status));
  const anyActive = teams.some((t) => ACTIVE_TEAM.includes(t.status));
  useEffect(() => {
    if (!detailActive && !anyActive) return undefined;
    const timer = window.setInterval(() => {
      if (selectedRef.current) void loadDetail(selectedRef.current, true);
      void loadTeams();
    }, 3500);
    return () => window.clearInterval(timer);
  }, [detailActive, anyActive, loadDetail, loadTeams]);

  async function createTeam() {
    const text = goal.trim();
    if (!text) {
      Message.warning('先描述一下协作目标');
      return;
    }
    setCreating(true);
    try {
      const r = await axios.post('/api/harness/teams', {
        goal: text,
        project_id: projectId || undefined,
        title: title.trim(),
        max_parallel: maxParallel,
        auto_start: true,
      });
      const created: TeamItem = r.data;
      setGoal('');
      setTitle('');
      setSelectedId(created.id);
      Message.success('协作任务已创建，架构师正在拆分并派发子任务');
      void loadTeams();
    } catch (e) {
      Message.error(apiErr(e, '创建协作任务失败'));
    } finally {
      setCreating(false);
    }
  }

  async function cancelTeam() {
    if (!detail) return;
    try {
      await axios.post(`/api/harness/teams/${detail.id}/cancel`, {});
      Message.success('已取消协作任务');
      void loadDetail(detail.id, true);
      void loadTeams();
    } catch (e) {
      Message.error(apiErr(e, '取消失败'));
    }
  }

  async function shareTeam() {
    if (!detail) return;
    try {
      const r = await axios.post(`/api/harness/teams/${detail.id}/share`, {});
      await copyText(`${window.location.origin}${r.data?.url || ''}`);
      Message.success('只读分享链接已复制');
    } catch (e) {
      Message.error(apiErr(e, '生成分享链接失败'));
    }
  }

  return (
    <div className={styles.p1Page}>
      <div className={styles.p1Top}>
        <div>
          <div className={styles.p1Eyebrow}>
            <span className={styles.eyebrowDot} /> MULTI-AGENT COLLABORATION
          </div>
          <h1 className={styles.p1Title}>把测试目标交给一支 Agent 团队</h1>
          <p className={styles.p1Sub}>
            规划者拆分目标，执行者并行在真实浏览器里取证，审阅者交叉复核并给出「通过 / 需要人工复核 / 不通过」结论。
          </p>
        </div>
        <div className={styles.p1TopStats}>
          <div className={styles.p1Stat}>
            <span>协作任务</span>
            <strong>{teams.length}</strong>
          </div>
          <div className={styles.p1Stat}>
            <span>进行中</span>
            <strong>{teams.filter((t) => ACTIVE_TEAM.includes(t.status)).length}</strong>
          </div>
        </div>
      </div>

      <div className={styles.p1Create}>
        <div className={styles.p1CreateHead}>
          <span className={styles.p1CreateTitle}>
            <IconPlus style={{ fontSize: 14 }} /> 新建协作任务
          </span>
          <span className={styles.p1CreateHint}>自动规划 · 最多 4 个子任务 · 2 路并行（受客户端/资源限制）</span>
        </div>
        <textarea
          className={styles.p1GoalInput}
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="例如：对 046-UI-verify 的登录流程与用例回归做一次完整验收，覆盖登录、工作台、用例回归与失败分析，输出可交付报告与证据；并指出遗漏或风险。"
          rows={3}
        />
        <div className={styles.p1CreateFoot}>
          <input
            className={styles.p1TitleInput}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="任务标题（可选）"
          />
          <span className={styles.p1ParallelLabel}>并行度</span>
          <Select
            size="small"
            value={maxParallel}
            onChange={(v) => setMaxParallel(Number(v))}
            options={[1, 2, 3, 4].map((n) => ({ label: `${n} 路`, value: n }))}
            style={{ width: 88 }}
          />
          <Button type="primary" icon={<IconThunderbolt />} loading={creating} onClick={createTeam}>
            开始协作
          </Button>
        </div>
      </div>

      {err && <div className={styles.p1Error}>{err}</div>}

      <div className={styles.p1Body}>
        <div className={styles.p1List}>
          <div className={styles.p1ListHead}>
            <span>协作任务</span>
            <Tooltip content="刷新">
              <button type="button" className={styles.iconBtn} onClick={() => void loadTeams()}>
                <IconRefresh style={{ fontSize: 14 }} />
              </button>
            </Tooltip>
          </div>
          {loading && !teams.length ? (
            <div className={styles.p1Empty}><Spin size={14} /> 加载中…</div>
          ) : !teams.length ? (
            <div className={styles.p1Empty}>还没有协作任务。描述目标，交给一支 Agent 团队。</div>
          ) : (
            teams.map((t) => {
              const st = TEAM_STATUS[t.status] || { label: t.status, color: 'gray' };
              return (
                <button
                  key={t.id}
                  type="button"
                  className={`${styles.p1TeamItem} ${selectedId === t.id ? styles.p1TeamItemActive : ''}`}
                  onClick={() => setSelectedId(t.id)}
                >
                  <span className={styles.p1TeamItemTop}>
                    <span className={styles.p1TeamTitle}>{t.title || t.goal}</span>
                    <Tag size="small" color={st.color}>{st.label}</Tag>
                  </span>
                  <span className={styles.p1TeamMeta}>
                    {t.project_name || '未选项目'} · {fmtClock(t.created_at)} · {t.max_parallel || 2} 路并行
                  </span>
                </button>
              );
            })
          )}
        </div>

        <div className={styles.p1Detail}>
          {!selectedId ? (
            <div className={styles.p1Empty}>选择左侧协作任务查看执行进度、子任务与审阅结论。</div>
          ) : detailLoading && !detail ? (
            <div className={styles.p1Empty}><Spin size={14} /> 加载协作详情…</div>
          ) : detail ? (
            <>
              <div className={styles.p1DetailHead}>
                <div>
                  <div className={styles.p1DetailTitleRow}>
                    <h2 className={styles.p1DetailTitle}>{detail.title || detail.goal}</h2>
                    <Tag color={(TEAM_STATUS[detail.status] || { color: 'gray' }).color}>
                      {(TEAM_STATUS[detail.status] || { label: detail.status }).label}
                    </Tag>
                  </div>
                  <div className={styles.p1DetailMeta}>
                    {detail.project_name || '未选项目'} · 执行配置 {detail.worker_profile_name || 'test-engineer'} · 创建于 {fmtClock(detail.created_at)}
                    {detail.finished_at ? ` · 结束于 ${fmtClock(detail.finished_at)}` : ''}
                  </div>
                </div>
                <div className={styles.p1DetailActions}>
                  {ACTIVE_TEAM.includes(detail.status) && (
                    <Popconfirm content="取消后，运行中的子会话会被停止，排队子任务不会执行。" onOk={cancelTeam} okText="确认取消" cancelText="再想想">
                      <Button size="small" status="danger" icon={<IconCloseCircle />}>取消协作</Button>
                    </Popconfirm>
                  )}
                  <Button size="small" icon={<IconRefresh />} onClick={() => void loadDetail(detail.id)}>刷新</Button>
                </div>
              </div>

              <div className={styles.p1GoalBlock}>
                <span className={styles.p1BlockLabel}>协作目标</span>
                <div className={styles.p1GoalText}>{detail.goal}</div>
                <div className={styles.p1Links}>
                  <Button size="mini" icon={<IconFile />} href={`/api/harness/teams/${detail.id}/report`} target="_blank">查看报告</Button>
                  <Button size="mini" href={`/api/harness/teams/${detail.id}/report?format=pdf`} target="_blank">下载 PDF</Button>
                  <Button size="mini" icon={<IconShareAlt />} onClick={shareTeam}>只读分享</Button>
                </div>
              </div>

              {detail.reviewer_verdict && (
                <div className={`${styles.p1Verdict} ${detail.reviewer_verdict === 'approve' ? styles.p1VerdictOk : detail.reviewer_verdict === 'reject' ? styles.p1VerdictBad : styles.p1VerdictWarn}`}>
                  <span className={styles.p1VerdictIcon}>
                    {detail.reviewer_verdict === 'approve' ? <IconCheckCircle /> : <IconCloseCircle />}
                  </span>
                  <div>
                    <div className={styles.p1VerdictTitle}>审阅结论：{VERDICT_LABEL[detail.reviewer_verdict] || detail.reviewer_verdict}</div>
                    {detail.summary && <div className={styles.p1VerdictText}>{detail.summary}</div>}
                  </div>
                </div>
              )}

              {detail.error && <div className={styles.p1Error}>错误：{detail.error}</div>}

              {(detail.pending_approvals?.length || 0) > 0 && (
                <div className={styles.p1Notice}>
                  <IconSafe style={{ fontSize: 14 }} />
                  有 {detail.pending_approvals!.length} 个待审批动作（在任务会话中等待确认）。
                  点击子任务的「查看会话」进入审批。
                </div>
              )}

              <div className={styles.p1Block}>
                <div className={styles.p1BlockHead}>
                  <span className={styles.p1BlockLabel}>子任务</span>
                  <span className={styles.p1BlockHint}>由规划者拆分；完成后审阅者交叉复核</span>
                </div>
                {!detail.tasks?.length ? (
                  <div className={styles.p1Empty}>尚未生成子任务（排队或规划中）。</div>
                ) : (
                  <div className={styles.p1Tasks}>
                    {detail.tasks.map((t) => {
                      const st = TASK_STATUS[t.status] || { label: t.status, color: 'gray' };
                      const sess = t.session;
                      return (
                        <div key={t.id} className={styles.p1TaskCard}>
                          <div className={styles.p1TaskHead}>
                            <span className={styles.p1TaskIndex}>{String(t.seq).padStart(2, '0')}</span>
                            <span className={styles.p1TaskTitle}>{t.title}</span>
                            <Tag size="small" color={st.color}>{st.label}</Tag>
                            {t.session_id && (
                              <Button size="mini" onClick={() => onOpenSession(t.session_id as string)}>
                                查看会话
                              </Button>
                            )}
                          </div>
                          <div className={styles.p1TaskGoal}>{t.goal}</div>
                          {(t.result_summary || t.error) && (
                            <div className={styles.p1TaskResult}>{t.error ? `失败：${t.error}` : t.result_summary}</div>
                          )}
                          {sess && (
                            <div className={styles.p1TaskMeta}>
                              会话 {sess.turns_used ?? 0} 轮 / {sess.tool_calls_used ?? 0} 次工具
                              {sess.last_error ? ` · ${sess.last_error}` : ''}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {detail.events?.length > 0 && (
                <div className={styles.p1Block}>
                  <div className={styles.p1BlockHead}>
                    <span className={styles.p1BlockLabel}>协作时间线</span>
                    <span className={styles.p1BlockHint}>{detail.events.length} 条事件</span>
                  </div>
                  <div className={styles.p1Events}>
                    {detail.events.map((ev) => (
                      <div key={ev.id} className={styles.p1Event}>
                        <span className={styles.p1EventTime}>{fmtClock(ev.created_at)}</span>
                        <span className={styles.p1EventDot} />
                        <span className={styles.p1EventSummary}>{ev.summary || ev.type}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className={styles.p1Empty}>加载协作详情失败，请刷新重试。</div>
          )}
        </div>
      </div>
    </div>
  );
}

/* ─────────────────────────── 知识库面板 ─────────────────────────── */

export function KnowledgePanel({ projectId }: { projectId?: number }) {
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [tags, setTags] = useState('');
  const [saving, setSaving] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [err, setErr] = useState('');

  const load = useCallback(async (kw = '') => {
    setLoading(true);
    try {
      const r = await axios.get('/api/harness/knowledge', {
        params: { project_id: projectId || undefined, keyword: kw.trim() || undefined, limit: 100 },
      });
      setItems(r.data?.items || []);
      setErr('');
    } catch (e) {
      setErr(apiErr(e, '加载知识库失败'));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function add() {
    if (!title.trim() || !content.trim()) {
      Message.warning('标题和内容都不能为空');
      return;
    }
    setSaving(true);
    try {
      await axios.post('/api/harness/knowledge', {
        project_id: projectId || undefined,
        title: title.trim(),
        content: content.trim(),
        tags: tags.trim(),
      });
      setTitle('');
      setContent('');
      setTags('');
      Message.success('已写入知识库；后续 Harness 会话会按目标自动检索注入');
      void load(keyword);
    } catch (e) {
      Message.error(apiErr(e, '保存失败'));
    } finally {
      setSaving(false);
    }
  }

  async function remove(id: number) {
    try {
      await axios.delete(`/api/harness/knowledge/${id}`);
      Message.success('已删除');
      void load(keyword);
    } catch (e) {
      Message.error(apiErr(e, '删除失败'));
    }
  }

  return (
    <div className={styles.p1Page}>
      <div className={styles.p1Top}>
        <div>
          <div className={styles.p1Eyebrow}>
            <span className={styles.eyebrowDot} /> TEST KNOWLEDGE
          </div>
          <h1 className={styles.p1Title}>项目测试知识库</h1>
          <p className={styles.p1Sub}>
            会话结束后自动沉淀经验，也可以人工补充；新会话开始时按目标匹配注入上下文，让 Harness 越用越懂这个项目。
          </p>
        </div>
        <div className={styles.p1TopStats}>
          <div className={styles.p1Stat}>
            <span>知识条目</span>
            <strong>{items.length}</strong>
          </div>
        </div>
      </div>

      <div className={styles.p1Create}>
        <div className={styles.p1CreateHead}>
          <span className={styles.p1CreateTitle}><IconPlus style={{ fontSize: 14 }} /> 写入一条经验</span>
          <span className={styles.p1CreateHint}>例如：登录流程、测试账号、页面文案、已知问题、重试策略</span>
        </div>
        <div className={styles.p1KnowledgeForm}>
          <input
            className={styles.p1TitleInput}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="标题（如：登录流程要点）"
          />
          <input
            className={styles.p1TitleInput}
            value={tags}
            onChange={(e) => setTags(e.target.value)}
            placeholder="标签（逗号分隔，可选）"
          />
        </div>
        <textarea
          className={styles.p1GoalInput}
          value={content}
          onChange={(e) => setContent(e.target.value)}
          placeholder="内容：可执行的结论、账号/数据约束、页面选择器或文案、常见失败原因与规避方式。"
          rows={3}
        />
        <div className={styles.p1CreateFoot}>
          <span className={styles.p1CreateHint}>提示：知识只在当前项目内生效，其他项目不可见。</span>
          <Button type="primary" icon={<IconPlus />} loading={saving} onClick={add}>写入知识库</Button>
        </div>
      </div>

      {err && <div className={styles.p1Error}>{err}</div>}

      <div className={styles.p1KnowledgeBar}>
        <input
          className={styles.p1TitleInput}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') void load(keyword); }}
          placeholder="按关键词检索知识（回车）"
        />
        <Button size="small" icon={<IconRefresh />} onClick={() => void load(keyword)}>检索</Button>
      </div>

      <div className={styles.p1KnowledgeList}>
        {loading && !items.length ? (
          <div className={styles.p1Empty}><Spin size={14} /> 加载中…</div>
        ) : !items.length ? (
          <div className={styles.p1Empty}>还没有知识条目。完成一次 Harness 会话，或手动写入第一条经验。</div>
        ) : (
          items.map((item) => (
            <div key={item.id} className={styles.p1KnowledgeCard}>
              <div className={styles.p1KnowledgeHead}>
                <span className={styles.p1KnowledgeTitle}>{item.title}</span>
                <span className={styles.p1KnowledgeTags}>
                  {item.tags
                    ? item.tags.split(',').map((t) => t.trim()).filter(Boolean).map((t) => (
                      <Tag key={t} size="small" color="arcoblue">{t}</Tag>
                    ))
                    : null}
                  {item.source_session_id && <Tag size="small" color="green">会话沉淀</Tag>}
                  {item.source_team_id && <Tag size="small" color="purple">团队沉淀</Tag>}
                  {!item.source_session_id && !item.source_team_id && <Tag size="small" color="gray">人工</Tag>}
                </span>
                <Popconfirm content="删除后不可恢复。" onOk={() => remove(item.id)} okText="删除" cancelText="取消">
                  <button type="button" className={styles.p1DeleteBtn} title="删除">
                    <IconDelete style={{ fontSize: 14 }} />
                  </button>
                </Popconfirm>
              </div>
              <div className={styles.p1KnowledgeContent}>{item.content}</div>
              <div className={styles.p1KnowledgeMeta}>{fmtClock(item.created_at)}</div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
