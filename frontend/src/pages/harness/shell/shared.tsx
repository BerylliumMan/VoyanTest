import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Input,
  Message,
  Spin,
  Tag,
  Tooltip,
} from '@arco-design/web-react';
import {
  IconArrowRight,
  IconCheck,
  IconCheckCircleFill,
  IconClose,
  IconCloseCircle,
  IconExclamationCircle,
  IconLoading,
  IconPause,
  IconPlayArrow,
  IconRefresh,
  IconRobot,
  IconStop,
} from '@arco-design/web-react/icon';
import {
  ApprovalItem,
  ChangeItem,
  Insight,
  InsightAction,
  SessionDetail,
  SessionEvent,
  controlSession,
  decideApproval,
  errorMessage,
  fetchChanges,
  fetchInsights,
  fetchSession,
  fetchSessionEvents,
  fmtDuration,
  fmtTime,
} from '../api';
import { useHarness } from './context';
import styles from './shared.module.less';

/* ───────────────────────── HarnessBar ───────────────────────── */

export interface HarnessBarProps {
  surface: string;
  placeholder: string;
  examples?: Array<{ label: string; text: string }>;
  busy?: boolean;
  onRun: (text: string) => Promise<void> | void;
  children?: React.ReactNode;
}

export function HarnessBar({ surface, placeholder, examples, busy, onRun, children }: HarnessBarProps) {
  const [text, setText] = useState('');
  const [running, setRunning] = useState(false);
  const disabled = Boolean(busy || running);

  const submit = async () => {
    const value = text.trim();
    if (!value || disabled) return;
    setRunning(true);
    try {
      await onRun(value);
      setText('');
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className={styles.bar}>
      <div className={styles.barHead}>
        <span className={styles.barMark}>
          <IconRobot />
        </span>
        <div className={styles.barHeadText}>
          <div className={styles.barTitle}>AI 指挥台</div>
          <div className={styles.barSub}>用一句话驱动 Harness 操作 · 所有写操作可追溯</div>
        </div>
        <Tag size="small" className={styles.barSurface} bordered={false}>
          {surface}
        </Tag>
      </div>
      <div className={styles.barRow}>
        <Input.TextArea
          className={styles.barInput}
          value={text}
          onChange={setText}
          placeholder={placeholder}
          autoSize={{ minRows: 1, maxRows: 4 }}
          disabled={disabled}
          onPressEnter={(e) => {
            if (!e.shiftKey) {
              e.preventDefault();
              void submit();
            }
          }}
        />
        <div className={styles.barActions}>
          {children}
          <Button
            type="primary"
            icon={running ? <IconLoading /> : <IconRobot />}
            loading={running}
            disabled={disabled || !text.trim()}
            onClick={() => void submit()}
          >
            交给 Harness
          </Button>
        </div>
      </div>
      {examples && examples.length > 0 && (
        <div className={styles.barExamples}>
          <span className={styles.barExamplesLabel}>试试</span>
          {examples.map((item) => (
            <button
              key={item.label}
              type="button"
              className={styles.exampleChip}
              disabled={disabled}
              title={item.text}
              onClick={() => setText(item.text)}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* ───────────────────────── AiDigest ───────────────────────── */

export interface AiDigestProps {
  surface: string;
  refreshKey?: number;
  className?: string;
  compact?: boolean;
  onAction?: (action: InsightAction) => void;
}

const ACTION_ICON: Record<string, React.ReactNode> = {
  navigate: <IconArrowRight />,
  tool: <IconRobot />,
};

export function AiDigest({ surface, refreshKey = 0, className, compact, onAction }: AiDigestProps) {
  const { projectId, navigate } = useHarness();
  const [data, setData] = useState<Insight | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const reqRef = useRef(0);

  const load = useCallback(
    async (force = false) => {
      const req = ++reqRef.current;
      if (force) setRefreshing(true);
      else setLoading(true);
      setError('');
      try {
        const res = await fetchInsights(surface, projectId, force);
        if (req === reqRef.current) setData(res);
      } catch (e) {
        if (req === reqRef.current) setError(errorMessage(e));
      } finally {
        if (req === reqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [surface, projectId],
  );

  useEffect(() => {
    void load(false);
  }, [load, refreshKey]);

  const act = (action: InsightAction) => {
    if (onAction) {
      onAction(action);
      return;
    }
    if (action.target && (action.target.startsWith('/') || action.target.startsWith('http'))) {
      if (action.target.startsWith('http')) window.open(action.target, '_blank', 'noopener');
      else navigate(action.target);
      return;
    }
    Message.info(`建议动作：${action.label}${action.reason ? ` · ${action.reason}` : ''}`);
  };

  if (loading && !data) {
    return (
      <div className={`${styles.digest} ${compact ? styles.digestCompact : ''} ${className || ''}`}>
        <div className={styles.digestHead}>
          <div className={styles.digestTitle}>
            <span className={styles.aiOrb}><IconRobot /></span>
            <span>AI 摘要</span>
          </div>
          <span className={styles.digestLoading}><IconLoading className={styles.spinIcon} /> 正在分析当前数据…</span>
        </div>
        <div className={styles.digestSkeleton}>
          <div className={styles.skLine} />
          <div className={`${styles.skLine} ${styles.skShort}`} />
        </div>
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className={`${styles.digest} ${styles.digestError} ${className || ''}`}>
        <div className={styles.digestHead}>
          <div className={styles.digestTitle}>
            <span className={styles.aiOrb}><IconRobot /></span>
            <span>AI 摘要</span>
          </div>
          <Button size="mini" type="text" icon={<IconRefresh />} onClick={() => void load(true)}>
            重试
          </Button>
        </div>
        <div className={styles.digestErrText}>摘要暂不可用：{error}</div>
      </div>
    );
  }

  if (!data) return null;

  const sourceLabel =
    data.source === 'llm' ? `AI 生成${data.model ? ` · ${data.model}` : ''}` : '规则摘要';
  const visibleHighlights = (data.highlights || []).slice(0, compact ? 3 : 5);
  const visibleActions = (data.actions || []).slice(0, compact ? 2 : 4);

  return (
    <div className={`${styles.digest} ${compact ? styles.digestCompact : ''} ${className || ''}`}>
      <div className={styles.digestHead}>
        <div className={styles.digestTitle}>
          <span className={styles.aiOrb}><IconRobot /></span>
          <span>AI 摘要</span>
          <Tag size="small" bordered={false} className={styles.sourceTag} icon={data.source === 'llm' ? <IconRobot /> : undefined}>
            {sourceLabel}
          </Tag>
          {data.stale && <Tag size="small" color="orange" bordered={false}>数据已变化</Tag>}
        </div>
        <div className={styles.digestOps}>
          {data.generated_at && <span className={styles.digestTime}>{fmtTime(data.generated_at)}</span>}
          <Tooltip content="用最新数据重新生成 AI 摘要">
            <Button
              size="mini"
              type="text"
              icon={<IconRefresh />}
              loading={refreshing}
              onClick={() => void load(true)}
            >
              刷新分析
            </Button>
          </Tooltip>
        </div>
      </div>
      <div className={styles.digestSummary}>{data.summary}</div>
      {visibleHighlights.length > 0 && (
        <div className={styles.digestHighlights}>
          {visibleHighlights.map((text, i) => (
            <span key={i} className={styles.highlightChip}>
              <span className={styles.highlightDot} />
              {text}
            </span>
          ))}
        </div>
      )}
      {visibleActions.length > 0 && (
        <div className={styles.digestActions}>
          {visibleActions.map((action, i) => (
            <Tooltip key={i} content={action.reason || action.label}>
              <button type="button" className={styles.digestActionBtn} onClick={() => act(action)}>
                {ACTION_ICON[action.kind || ''] || <IconArrowRight />}
                <span>{action.label}</span>
              </button>
            </Tooltip>
          ))}
        </div>
      )}
    </div>
  );
}

/* ───────────────────────── 时间线渲染 ───────────────────────── */

interface TimelineItem {
  type: 'thought' | 'tool' | 'user' | 'system' | 'error' | 'finish';
  key: string;
  text?: string;
  name?: string;
  args?: any;
  ok?: boolean | null;
  duration?: number;
  payload?: any;
}

function buildTimeline(events: SessionEvent[]): TimelineItem[] {
  const sorted = [...(events || [])].sort((a, b) => (a.seq || 0) - (b.seq || 0));
  const items: TimelineItem[] = [];
  const pending: Array<{ name: string; item: TimelineItem }> = [];

  for (const ev of sorted) {
    const p = ev.payload || {};
    const key = `ev-${ev.seq ?? items.length}`;
    const summary = ev.summary || '';
    switch (ev.type) {
      case 'thought':
        items.push({ type: 'thought', key, text: p.content || summary });
        break;
      case 'tool_call': {
        const item: TimelineItem = {
          type: 'tool',
          key,
          name: p.name || p.tool_name || 'tool',
          args: p.arguments ?? p.args ?? null,
          ok: null,
        };
        pending.push({ name: item.name || 'tool', item });
        items.push(item);
        break;
      }
      case 'tool_result': {
        const name = p.name || p.tool_name || '';
        let idx = pending.findIndex((x) => x.item.ok === null && (!name || x.name === name));
        if (idx < 0) idx = pending.findIndex((x) => x.item.ok === null);
        if (idx >= 0) {
          const found = pending[idx];
          found.item.ok = p.ok !== false;
          found.item.duration = p.duration_ms;
          found.item.args = found.item.args ?? p.arguments ?? p.args ?? null;
          found.item.text = p.summary || summary || (p.ok === false ? '执行失败' : '执行完成');
          pending.splice(idx, 1);
        } else {
          items.push({
            type: 'tool',
            key,
            name: name || 'tool',
            ok: p.ok !== false,
            duration: p.duration_ms,
            text: p.summary || summary,
          });
        }
        break;
      }
      case 'user_message':
      case 'steering':
        items.push({ type: 'user', key, text: p.content || p.text || summary });
        break;
      case 'approval_required': {
        const name = p.tool_name || p.name || '工具';
        items.push({ type: 'system', key, text: summary || `等待人工审批：${name}` });
        break;
      }
      case 'approval_result':
      case 'approval_decided':
        items.push({
          type: 'system',
          key,
          text: summary || (p.approved === false ? `已拒绝：${p.tool_name || '工具'}` : `已批准：${p.tool_name || '工具'}`),
        });
        break;
      case 'session_paused':
        items.push({ type: 'system', key, text: summary || '会话已暂停' });
        break;
      case 'session_resumed':
        items.push({ type: 'system', key, text: summary || '会话已继续' });
        break;
      case 'session_stopped':
        items.push({ type: 'system', key, text: summary || '会话已停止' });
        break;
      case 'browser_ready':
        items.push({ type: 'system', key, text: summary || '浏览器已就绪' });
        break;
      case 'error':
        items.push({ type: 'error', key, text: p.error || summary || '执行出错' });
        break;
      case 'session_finished':
        items.push({ type: 'finish', key, payload: p });
        break;
      default:
        if (summary) items.push({ type: 'system', key, text: summary });
    }
  }
  for (const p of pending) {
    if (p.item.ok === null) p.item.ok = undefined;
  }
  return items;
}

const FINISH_STATUS_LABEL: Record<string, string> = {
  completed: '已完成',
  failed: '失败',
  stopped: '已停止',
  cancelled: '已取消',
  paused: '已暂停',
  max_turns: '达到最大轮次',
  needs_review: '需人工复核',
};

const SESSION_STATUS_COLOR: Record<string, string> = {
  queued: 'gray',
  running: 'blue',
  paused: 'orange',
  completed: 'green',
  failed: 'red',
  stopped: 'gray',
  cancelled: 'gray',
};

export function sessionStatusColor(status?: string): string {
  return (status && SESSION_STATUS_COLOR[status]) || 'gray';
}

export function sessionStatusLabel(status?: string): string {
  if (!status) return '未知';
  return FINISH_STATUS_LABEL[status] || status;
}

interface TimelineProps {
  events: SessionEvent[];
  active?: boolean;
}

export function EventTimeline({ events, active }: TimelineProps) {
  const items = useMemo(() => buildTimeline(events || []), [events]);
  if (items.length === 0) {
    return (
      <div className={styles.tlEmpty}>
        {active ? 'Harness 正在规划下一步…' : '这段会话还没有执行轨迹'}
      </div>
    );
  }
  return (
    <div className={styles.timeline}>
      {items.map((item) => {
        if (item.type === 'thought') {
          return (
            <div key={item.key} className={styles.tlThought}>
              <span className={styles.tlDot} />
              <div className={styles.tlThoughtText}>{item.text}</div>
            </div>
          );
        }
        if (item.type === 'user') {
          return (
            <div key={item.key} className={styles.tlUser}>
              <span className={styles.tlUserLabel}>你</span>
              <span>{item.text}</span>
            </div>
          );
        }
        if (item.type === 'system') {
          return (
            <div key={item.key} className={styles.tlSystem}>
              <span className={styles.tlSystemLine} />
              <span>{item.text}</span>
            </div>
          );
        }
        if (item.type === 'error') {
          return (
            <div key={item.key} className={styles.tlError}>
              <IconExclamationCircle />
              <span>{item.text}</span>
            </div>
          );
        }
        if (item.type === 'finish') {
          const p = item.payload || {};
          const status = p.status || '';
          return (
            <div key={item.key} className={styles.tlFinish}>
              <div className={styles.tlFinishHead}>
                {status === 'completed' ? <IconCheckCircleFill className={styles.okIcon} /> : <IconExclamationCircle className={styles.warnIcon} />}
                <span className={styles.tlFinishTitle}>
                  {p.summary || FINISH_STATUS_LABEL[status] || '会话结束'}
                </span>
                <Tag size="small" color={status === 'completed' ? 'green' : 'orange'} bordered={false}>
                  {FINISH_STATUS_LABEL[status] || status || '结束'}
                </Tag>
              </div>
              <div className={styles.tlFinishMeta}>
                {p.turns != null && <span>轮次 {p.turns}</span>}
                {p.tool_calls != null && <span>工具调用 {p.tool_calls}</span>}
                {p.error && <span className={styles.tlFinishError}>{p.error}</span>}
              </div>
            </div>
          );
        }
        // tool
        const running = item.ok === null;
        return (
          <div key={item.key} className={styles.tlTool}>
            <span className={`${styles.tlToolIcon} ${item.ok === false ? styles.tlToolFail : item.ok === true ? styles.tlToolOk : ''}`}>
              {running ? <IconLoading className={styles.spinIcon} /> : item.ok === false ? <IconClose /> : <IconCheck />}
            </span>
            <div className={styles.tlToolBody}>
              <div className={styles.tlToolHead}>
                <span className={styles.tlToolName}>{item.name}</span>
                {item.duration != null && <span className={styles.tlToolDur}>{item.duration}ms</span>}
                {running && <span className={styles.tlToolRunning}>执行中</span>}
              </div>
              {item.text && <div className={styles.tlToolSummary}>{item.text}</div>}
              {item.args != null && (
                <details className={styles.tlArgs}>
                  <summary>查看参数</summary>
                  <pre>{typeof item.args === 'string' ? item.args : JSON.stringify(item.args, null, 2)}</pre>
                </details>
              )}
            </div>
          </div>
        );
      })}
      {active && items.length > 0 && items[items.length - 1].type !== 'finish' && (
        <div className={styles.tlRunningHint}>
          <IconLoading className={styles.spinIcon} /> Harness 正在继续…
        </div>
      )}
    </div>
  );
}

/* ───────────────────────── HarnessPanel（任务现场） ───────────────────────── */

export interface HarnessPanelProps {
  sessionId: string | null;
  onClose: () => void;
  onChanged?: () => void;
}

const ACTIVE_STATUSES = ['queued', 'running'];

export function HarnessPanel({ sessionId, onClose, onChanged }: HarnessPanelProps) {
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const [comments, setComments] = useState<Record<number, string>>({});
  const [decidingId, setDecidingId] = useState<number | null>(null);
  const [controlBusy, setControlBusy] = useState('');
  const [eventsLoading, setEventsLoading] = useState(false);

  useEffect(() => {
    if (!sessionId) {
      setDetail(null);
      setEvents([]);
      setError('');
      return;
    }
    let cancelled = false;
    const load = async (initial: boolean) => {
      if (initial) setLoading(true);
      else setEventsLoading(true);
      try {
        const [d, ev] = await Promise.all([
          fetchSession(sessionId),
          fetchSessionEvents(sessionId, 400),
        ]);
        if (cancelled) return;
        setDetail(d);
        setEvents(ev.items || d.recent_events || []);
        setError('');
      } catch (e) {
        if (!cancelled && initial) setError(errorMessage(e));
      } finally {
        if (!cancelled) {
          setLoading(false);
          setEventsLoading(false);
        }
      }
    };
    void load(detail?.id !== sessionId);
    setComments({});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, tick]);

  const isActive = Boolean(detail && ACTIVE_STATUSES.includes(detail.status));

  useEffect(() => {
    if (!sessionId || !isActive) return undefined;
    const timer = window.setInterval(() => {
      setTick((v) => v + 1);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [sessionId, isActive]);

  useEffect(() => {
    if (!sessionId) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sessionId, onClose]);

  if (!sessionId) return null;

  const decide = async (approval: ApprovalItem, approved: boolean) => {
    setDecidingId(approval.id);
    try {
      await decideApproval(approval.id, approved, comments[approval.id] || '');
      Message.success(approved ? '已批准执行' : '已拒绝执行');
      setComments((prev) => {
        const next = { ...prev };
        delete next[approval.id];
        return next;
      });
      setTick((v) => v + 1);
      onChanged?.();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setDecidingId(null);
    }
  };

  const control = async (action: 'pause' | 'resume' | 'stop') => {
    setControlBusy(action);
    try {
      await controlSession(sessionId, action);
      Message.success(action === 'pause' ? '已暂停' : action === 'resume' ? '已继续' : '已停止');
      setTick((v) => v + 1);
      onChanged?.();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setControlBusy('');
    }
  };

  const approvals = detail?.pending_approvals || [];
  const artifacts = (detail as any)?.artifacts;

  return (
    <div className={styles.panelMask} onClick={onClose}>
      <aside className={styles.panel} onClick={(e) => e.stopPropagation()}>
        <div className={styles.panelHead}>
          <div className={styles.panelHeadMain}>
            <div className={styles.panelKind}>任务现场</div>
            <div className={styles.panelTitle}>{detail?.title || detail?.goal || 'Harness 会话'}</div>
            {detail && (
              <div className={styles.panelMeta}>
                <Tag size="small" color={sessionStatusColor(detail.status)} bordered={false}>
                  {sessionStatusLabel(detail.status)}
                </Tag>
                {detail.profile_display_name && <span>{detail.profile_display_name}</span>}
                {detail.turns_used != null && <span>轮次 {detail.turns_used}</span>}
                {detail.tool_calls_used != null && <span>调用 {detail.tool_calls_used}</span>}
                {detail.model && <span className={styles.mono}>{detail.model}</span>}
              </div>
            )}
          </div>
          <button type="button" className={styles.panelClose} onClick={onClose} aria-label="关闭">
            <IconClose />
          </button>
        </div>

        <div className={styles.panelBody}>
          {loading && !detail ? (
            <div className={styles.panelLoading}><Spin tip="正在加载任务现场…" /></div>
          ) : error && !detail ? (
            <div className={styles.panelError}>
              <IconExclamationCircle />
              <span>{error}</span>
              <Button size="small" icon={<IconRefresh />} onClick={() => setTick((v) => v + 1)}>重试</Button>
            </div>
          ) : detail ? (
            <>
              {detail.goal && (
                <div className={styles.panelSection}>
                  <div className={styles.panelLabel}>任务目标</div>
                  <div className={styles.panelGoal}>{detail.goal}</div>
                </div>
              )}

              {approvals.length > 0 && (
                <div className={styles.panelSection}>
                  <div className={styles.panelLabel}>
                    待人工审批 <span className={styles.countPill}>{approvals.length}</span>
                  </div>
                  {approvals.map((ap) => (
                    <div key={ap.id} className={styles.approvalCard}>
                      <div className={styles.approvalHead}>
                        <span className={styles.approvalTool}><IconExclamationCircle /> {ap.tool_name}</span>
                        <span className={styles.approvalTime}>{fmtTime(ap.created_at)}</span>
                      </div>
                      {ap.arguments != null && (
                        <pre className={styles.approvalArgs}>
                          {typeof ap.arguments === 'string' ? ap.arguments : JSON.stringify(ap.arguments, null, 2)}
                        </pre>
                      )}
                      <div className={styles.approvalCommentRow}>
                        <Input
                          size="small"
                          value={comments[ap.id] || ''}
                          onChange={(v) => setComments((prev) => ({ ...prev, [ap.id]: v }))}
                          placeholder="审批意见（可选）"
                        />
                      </div>
                      <div className={styles.approvalActions}>
                        <Button
                          size="small"
                          status="danger"
                          icon={<IconCloseCircle />}
                          loading={decidingId === ap.id}
                          onClick={() => void decide(ap, false)}
                        >
                          拒绝
                        </Button>
                        <Button
                          size="small"
                          type="primary"
                          icon={<IconCheck />}
                          loading={decidingId === ap.id}
                          onClick={() => void decide(ap, true)}
                        >
                          批准执行
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className={styles.panelSection}>
                <div className={styles.panelLabelRow}>
                  <div className={styles.panelLabel}>执行轨迹</div>
                  {eventsLoading && <span className={styles.tlLoadingHint}><IconLoading className={styles.spinIcon} /> 同步中</span>}
                </div>
                <EventTimeline events={events} active={isActive} />
              </div>

              {Array.isArray(artifacts) && artifacts.length > 0 && (
                <div className={styles.panelSection}>
                  <div className={styles.panelLabel}>产物</div>
                  <div className={styles.artifacts}>
                    {artifacts.map((a: any) => (
                      <a
                        key={a.id ?? a.name}
                        className={styles.artifactLink}
                        href={a.url || `/api/agent/sessions/${encodeURIComponent(sessionId)}/artifacts/${a.id}/file`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {a.name || a.kind || `产物 #${a.id}`}
                      </a>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>

        {detail && (
          <div className={styles.panelFoot}>
            <div className={styles.panelFootLeft}>
              {isActive && (
                <>
                  {detail.status === 'running' && (
                    <Button size="small" icon={<IconPause />} loading={controlBusy === 'pause'} onClick={() => void control('pause')}>
                      暂停
                    </Button>
                  )}
                  {detail.status === 'paused' && (
                    <Button size="small" icon={<IconPlayArrow />} loading={controlBusy === 'resume'} onClick={() => void control('resume')}>
                      继续
                    </Button>
                  )}
                  <Button
                    size="small"
                    status="danger"
                    icon={<IconStop />}
                    loading={controlBusy === 'stop'}
                    onClick={() => void control('stop')}
                  >
                    停止
                  </Button>
                </>
              )}
            </div>
            <Button
              size="small"
              type="text"
              icon={<IconArrowRight />}
              onClick={() => {
                onClose();
                window.location.assign(`/harness?session=${encodeURIComponent(sessionId)}`);
              }}
            >
              打开完整工作台
            </Button>
          </div>
        )}
      </aside>
    </div>
  );
}

/* ───────────────────────── ProvenanceBadge ───────────────────────── */

export interface ProvenanceBadgeProps {
  entityType: string;
  entityId: string | number;
  projectId?: number | null;
  changes?: ChangeItem[];
  showManual?: boolean;
}

function diffSummary(change: ChangeItem): React.ReactNode {
  if (!change) return null;
  return (
    <div className={styles.provTip}>
      <div className={styles.provTipTitle}>
        <IconRobot /> Harness 修改 · {change.action || 'update'}
      </div>
      {change.summary && <div className={styles.provTipSummary}>{change.summary}</div>}
      <div className={styles.provTipMeta}>
        {change.session_id && <span>会话 {change.session_id}</span>}
        {change.created_at && <span>{fmtTime(change.created_at)}</span>}
      </div>
      {change.before != null && (
        <pre className={styles.provTipPre}>{JSON.stringify(change.before, null, 2).slice(0, 500)}</pre>
      )}
      {change.after != null && (
        <pre className={styles.provTipPre}>{JSON.stringify(change.after, null, 2).slice(0, 500)}</pre>
      )}
    </div>
  );
}

export function ProvenanceBadge({ entityType, entityId, projectId, changes, showManual = true }: ProvenanceBadgeProps) {
  const [items, setItems] = useState<ChangeItem[]>(changes || []);
  const [loaded, setLoaded] = useState(Boolean(changes));

  useEffect(() => {
    if (changes) {
      setItems(changes);
      setLoaded(true);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const res = await fetchChanges({
          entity_type: entityType,
          entity_id: entityId,
          project_id: projectId ?? undefined,
          limit: 3,
        });
        if (!cancelled) setItems(res.items || []);
      } catch {
        if (!cancelled) setItems([]);
      } finally {
        if (!cancelled) setLoaded(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [entityType, entityId, projectId, changes]);

  if (!loaded) return null;
  const change = items[0];
  if (!change) {
    if (!showManual) return null;
    return <span className={styles.provManual}>手工</span>;
  }
  return (
    <Tooltip content={diffSummary(change)}>
      <span className={styles.provBadge}>
        <IconRobot /> Harness 修改
      </span>
    </Tooltip>
  );
}

/* ───────────────────────── RawDrawer ───────────────────────── */

export interface RawDrawerProps {
  title: string;
  data: any;
  description?: string;
  onClose: () => void;
}

export function RawDrawer({ title, data, description, onClose }: RawDrawerProps) {
  const [copied, setCopied] = useState(false);
  const text = useMemo(() => {
    if (typeof data === 'string') return data;
    try {
      return JSON.stringify(data, null, 2);
    } catch {
      return String(data);
    }
  }, [data]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      Message.success('已复制 JSON');
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      Message.warning('复制失败，请手动选择文本');
    }
  };

  return (
    <div className={styles.rawMask} onClick={onClose}>
      <aside className={styles.rawDrawer} onClick={(e) => e.stopPropagation()}>
        <div className={styles.rawHead}>
          <div>
            <div className={styles.rawTitle}>{title}</div>
            {description && <div className={styles.rawDesc}>{description}</div>}
          </div>
          <div className={styles.rawHeadOps}>
            <Button size="small" icon={copied ? <IconCheck /> : undefined} onClick={() => void copy()}>
              {copied ? '已复制' : '复制 JSON'}
            </Button>
            <button type="button" className={styles.panelClose} onClick={onClose} aria-label="关闭">
              <IconClose />
            </button>
          </div>
        </div>
        <pre className={styles.rawPre}>{text}</pre>
      </aside>
    </div>
  );
}

/* ───────────────────────── EmptyState / 小组件 ───────────────────────── */

export interface EmptyStateProps {
  icon?: React.ReactNode;
  title: string;
  desc?: string;
  action?: React.ReactNode;
  compact?: boolean;
}

export function EmptyState({ icon, title, desc, action, compact }: EmptyStateProps) {
  return (
    <div className={`${styles.empty} ${compact ? styles.emptyCompact : ''}`}>
      {icon && <div className={styles.emptyIcon}>{icon}</div>}
      <div className={styles.emptyTitle}>{title}</div>
      {desc && <div className={styles.emptyDesc}>{desc}</div>}
      {action && <div className={styles.emptyAction}>{action}</div>}
    </div>
  );
}

export function LoadingBlock({ text = '正在加载…' }: { text?: string }) {
  return (
    <div className={styles.loadingBlock}>
      <Spin size={20} />
      <span>{text}</span>
    </div>
  );
}
