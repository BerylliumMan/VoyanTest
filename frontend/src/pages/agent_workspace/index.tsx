import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Button, Card, Empty, Form, Input, Message, Modal, Select, Space, Spin, Tag, Typography,
} from '@arco-design/web-react';
import { IconPlus, IconRefresh, IconSend } from '@arco-design/web-react/icon';
import { useLocation } from 'react-router-dom';
import axios from 'axios';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';

interface Profile { id: number; name: string; display_name: string; description?: string }
interface SessionItem {
  id: string; title: string; goal: string; status: string; profile_name?: string;
  project_id?: number | null; turns_used: number; tool_calls_used: number;
  created_at: string; updated_at: string; last_error?: string | null;
}
interface EventItem {
  seq: number; type: string; payload: any; summary?: string | null; created_at: string;
}
interface ApprovalItem {
  id: number; session_id: string; tool_name: string; arguments: any; status: string;
  comment?: string | null; created_at: string;
}
interface SessionDetail extends SessionItem {
  recent_events: EventItem[];
  pending_approvals: ApprovalItem[];
  profile_display_name?: string;
  project_name?: string;
}

const STATUS_COLOR: Record<string, string> = {
  queued: 'gray',
  running: 'arcoblue',
  paused: 'orange',
  waiting_approval: 'gold',
  completed: 'green',
  failed: 'red',
  cancelled: 'gray',
  interrupted: 'orangered',
};

const EVENT_COLOR: Record<string, string> = {
  thought: 'gray',
  tool_call: 'arcoblue',
  tool_result: 'green',
  approval_required: 'gold',
  approval_result: 'gold',
  checkpoint: 'purple',
  session_started: 'arcoblue',
  session_finished: 'green',
  user_message: 'cyan',
  error: 'red',
};

function eventText(ev: EventItem): string {
  if (ev.type === 'tool_call') {
    return `${ev.payload?.name || '工具'} ${JSON.stringify(ev.payload?.arguments || {}).slice(0, 300)}`;
  }
  if (ev.type === 'tool_result') {
    return String(ev.payload?.summary || JSON.stringify(ev.payload || {}).slice(0, 300));
  }
  if (ev.type === 'thought') {
    return String(ev.payload?.content || ev.summary || '').slice(0, 500);
  }
  if (ev.type === 'approval_required') {
    return `需要审批：${ev.payload?.tool_name || ''}`;
  }
  if (ev.type === 'approval_result') {
    return `审批结果：${ev.payload?.decision || ''} ${ev.payload?.comment || ''}`;
  }
  return ev.summary || JSON.stringify(ev.payload || {}).slice(0, 300);
}

export default function AgentWorkspacePage() {
  const location = useLocation();
  const [globalProjectId] = useGlobalProject();
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [profileId, setProfileId] = useState<number | undefined>();
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedId, setSelectedId] = useState<string | undefined>();
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [artifacts, setArtifacts] = useState<any[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [form] = Form.useForm();
  const eventsRef = useRef<HTMLDivElement>(null);
  const lastSeqRef = useRef(0);

  const loadProfiles = useCallback(async () => {
    try {
      const res = await apiGet<{ items: Profile[] }>('/api/agent/profiles');
      const items = res.items || [];
      setProfiles(items);
      setProfileId((cur) => cur || items.find((p) => p.name === 'ui-executor')?.id || items[0]?.id);
    } catch (e) {
      // ignore banner; page still usable with default profile name
    }
  }, []);

  const loadSessions = useCallback(async () => {
    setLoading(true);
    try {
      const params: any = { limit: 100 };
      if (globalProjectId) params.project_id = globalProjectId;
      const res = await apiGet<{ items: SessionItem[] }>('/api/agent/sessions', params);
      setSessions(res.items || []);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载会话失败');
    } finally {
      setLoading(false);
    }
  }, [globalProjectId]);

  const loadDetail = useCallback(async (sid: string, resetEvents = false) => {
    try {
      const d = await apiGet<SessionDetail>(`/api/agent/sessions/${sid}`);
      setDetail(d);
      if (resetEvents) {
        setEvents(d.recent_events || []);
        lastSeqRef.current = (d.recent_events || []).reduce((m, e) => Math.max(m, e.seq), 0);
      }
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载会话失败');
    }
  }, []);

  const loadIncremental = useCallback(async (sid: string) => {
    try {
      const res = await apiGet<{ items: EventItem[] }>(`/api/agent/sessions/${sid}/events`, {
        after_seq: lastSeqRef.current,
        limit: 200,
      });
      const items = res.items || [];
      if (items.length) {
        lastSeqRef.current = items[items.length - 1].seq;
        setEvents((prev) => [...prev, ...items]);
      }
      const arts = await apiGet<{ items: any[] }>(`/api/agent/sessions/${sid}/artifacts`);
      setArtifacts(arts.items || []);
    } catch (e) {
      // polling errors are non-fatal
    }
  }, []);

  useEffect(() => {
    loadProfiles();
  }, [loadProfiles]);

  // 深链：/agent_workspace?session=<id>（来自「交给 Agent」入口）
  useEffect(() => {
    const sid = new URLSearchParams(location.search).get('session');
    if (sid) setSelectedId(sid);
  }, [location.search]);

  useEffect(() => {
    loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    if (!selectedId) return;
    lastSeqRef.current = 0;
    setEvents([]);
    setArtifacts([]);
    loadDetail(selectedId, true);
  }, [selectedId, loadDetail]);

  useEffect(() => {
    if (!selectedId) return;
    const timer = setInterval(async () => {
      await loadIncremental(selectedId);
      await loadDetail(selectedId);
    }, 2000);
    return () => clearInterval(timer);
  }, [selectedId, loadIncremental, loadDetail]);

  useEffect(() => {
    const el = eventsRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [events]);

  const createSession = async () => {
    const values = await form.validate();
    try {
      const profile = profiles.find((p) => p.id === values.profile_id);
      const res = await apiPost<SessionItem>('/api/agent/sessions', {
        goal: values.goal,
        title: values.title || values.goal.slice(0, 40),
        project_id: globalProjectId || undefined,
        profile_id: values.profile_id,
        profile_name: profile?.name,
      });
      Message.success('会话已创建');
      setCreateOpen(false);
      form.resetFields();
      await loadSessions();
      setSelectedId(res.id);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '创建失败');
    }
  };

  const sendMessage = async () => {
    const content = input.trim();
    if (!content || !selectedId) return;
    setSending(true);
    try {
      await apiPost(`/api/agent/sessions/${selectedId}/messages`, { content });
      setInput('');
      await loadIncremental(selectedId);
      await loadSessions();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '发送失败');
    } finally {
      setSending(false);
    }
  };

  const control = async (action: 'pause' | 'resume' | 'stop') => {
    if (!selectedId) return;
    try {
      await apiPost(`/api/agent/sessions/${selectedId}/${action}`, {});
      await loadDetail(selectedId);
      await loadSessions();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || `${action} 失败`);
    }
  };

  const decide = async (approval: ApprovalItem, approved: boolean) => {
    try {
      await apiPost(`/api/agent/approvals/${approval.id}/decision`, {
        approved,
        comment: approved ? '' : '拒绝执行',
      });
      Message.success(approved ? '已批准' : '已拒绝');
      if (selectedId) await loadDetail(selectedId);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '审批失败');
    }
  };

  const active = detail && ['running', 'paused', 'waiting_approval', 'queued'].includes(detail.status);

  return (
    <div style={{ display: 'flex', gap: 12, height: 'calc(100vh - 110px)', padding: 12 }}>
      <Card
        title={`Agent 会话${globalProjectId ? '' : '（当前为空：请先在顶部选择项目，或直接创建全局会话）'}`}
        style={{ width: 300, flexShrink: 0, overflow: 'auto' }}
        extra={<Button size="mini" icon={<IconPlus />} onClick={() => setCreateOpen(true)}>新建</Button>}
      >
        <Spin loading={loading}>
          {sessions.length === 0 ? <Empty description="暂无会话" /> : sessions.map((s) => (
            <div
              key={s.id}
              onClick={() => setSelectedId(s.id)}
              style={{
                padding: '8px 10px', marginBottom: 8, borderRadius: 6, cursor: 'pointer',
                background: selectedId === s.id ? 'var(--color-fill-2)' : '#fff',
                border: '1px solid var(--color-border-2)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                <Typography.Text ellipsis style={{ maxWidth: 160 }}>{s.title || s.id}</Typography.Text>
                <Tag size="small" color={STATUS_COLOR[s.status] || 'gray'}>{s.status}</Tag>
              </div>
              <div style={{ fontSize: 12, color: 'var(--color-text-3)', marginTop: 4 }}>
                {s.profile_name || '-'} · {s.updated_at?.replace('T', ' ').slice(0, 19)}
              </div>
            </div>
          ))}
        </Spin>
      </Card>

      <Card
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}
        title={detail ? (detail.title || detail.id) : 'Agent Workspace'}
        extra={detail ? (
          <Space>
            <Tag color={STATUS_COLOR[detail.status] || 'gray'}>{detail.status}</Tag>
            <Button size="mini" onClick={() => loadDetail(detail.id)} icon={<IconRefresh />}>刷新</Button>
            {detail.status === 'running' && <Button size="mini" onClick={() => control('pause')}>暂停</Button>}
            {detail.status === 'paused' && <Button size="mini" onClick={() => control('resume')}>继续</Button>}
            {detail.status === 'interrupted' && <Button size="mini" onClick={() => control('resume')}>恢复</Button>}
            {active && <Button size="mini" status="danger" onClick={() => control('stop')}>停止</Button>}
          </Space>
        ) : null}
      >
        {!detail ? (
          <Empty description="选择左侧会话，或新建一个目标驱动的 Agent 会话" />
        ) : (
          <>
            <div style={{ fontSize: 13, color: 'var(--color-text-2)', marginBottom: 8 }}>
              目标：{detail.goal} · 回合 {detail.turns_used}/{20} · 工具调用 {detail.tool_calls_used}/{60}
            </div>
            {detail.pending_approvals?.length > 0 && (
              <div style={{ marginBottom: 8 }}>
                {detail.pending_approvals.map((a) => (
                  <Card key={a.id} size="small" style={{ marginBottom: 6, borderColor: '#ffd666' }}>
                    <div>需要审批：<b>{a.tool_name}</b></div>
                    <Typography.Paragraph copyable={{ text: JSON.stringify(a.arguments) }} style={{ fontSize: 12, margin: '6px 0' }}>
                      {JSON.stringify(a.arguments).slice(0, 800)}
                    </Typography.Paragraph>
                    <Space>
                      <Button type="primary" size="mini" onClick={() => decide(a, true)}>批准</Button>
                      <Button status="danger" size="mini" onClick={() => decide(a, false)}>拒绝</Button>
                    </Space>
                  </Card>
                ))}
              </div>
            )}
            <div
              ref={eventsRef}
              style={{
                flex: 1, overflow: 'auto', border: '1px solid var(--color-border-2)',
                borderRadius: 6, padding: 10, background: 'var(--color-fill-1)', minHeight: 180,
              }}
            >
              {events.length === 0 ? <Empty description="暂无事件" /> : events.map((ev) => (
                <div key={ev.seq} style={{ marginBottom: 8, fontSize: 13 }}>
                  <Tag size="small" color={EVENT_COLOR[ev.type] || 'gray'}>{ev.seq} {ev.type}</Tag>
                  <span style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all', color: 'var(--color-text-2)' }}>
                    {eventText(ev)}
                  </span>
                </div>
              ))}
            </div>
            {artifacts.length > 0 && (
              <div style={{ marginTop: 8, fontSize: 12 }}>
                产物：
                <Space wrap style={{ marginLeft: 6 }}>
                  {artifacts.map((a) => {
                    const fileUrl = `/api/agent/sessions/${detail.id}/artifacts/${a.id}/file`;
                    if (a.kind === 'screenshot' && a.path) {
                      return (
                        <a key={a.id} href={fileUrl} target="_blank" rel="noreferrer" title={a.name}>
                          <img
                            src={fileUrl}
                            alt={a.name}
                            style={{
                              height: 72, maxWidth: 160, objectFit: 'cover',
                              border: '1px solid var(--color-border-2)', borderRadius: 4,
                            }}
                          />
                        </a>
                      );
                    }
                    return <Tag key={a.id} size="small">{`${a.kind}:${a.name}`}</Tag>;
                  })}
                </Space>
              </div>
            )}
            <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
              <Input.TextArea
                value={input}
                onChange={setInput}
                autoSize={{ minRows: 1, maxRows: 4 }}
                placeholder="给 Agent 补充指令，例如：先截图看看当前页面"
                onPressEnter={(e) => {
                  if (!e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                  }
                }}
              />
              <Button type="primary" icon={<IconSend />} loading={sending} onClick={sendMessage}>发送</Button>
            </div>
          </>
        )}
      </Card>

      <Modal
        title="新建 Agent 会话"
        visible={createOpen}
        onOk={createSession}
        onCancel={() => setCreateOpen(false)}
        okText="创建并运行"
      >
        <Form form={form} layout="vertical" initialValues={{ profile_id: profileId }}>
          <Form.Item label="Profile" field="profile_id" rules={[{ required: true }]}>
            <Select placeholder="选择 Agent Profile">
              {profiles.map((p) => (
                <Select.Option key={p.id} value={p.id}>{p.display_name || p.name}</Select.Option>
              ))}
            </Select>
          </Form.Item>
          <Form.Item label="标题" field="title">
            <Input placeholder="可选，默认取目标前 40 字" />
          </Form.Item>
          <Form.Item label="目标" field="goal" rules={[{ required: true, message: '请填写目标' }]}>
            <Input.TextArea
              autoSize={{ minRows: 3, maxRows: 8 }}
              placeholder="例如：打开首页，检查标题与登录入口，并输出截图证据"
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
