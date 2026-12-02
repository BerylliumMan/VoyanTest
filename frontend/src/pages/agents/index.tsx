import React, { useEffect, useRef, useState } from 'react';
import { Card, Table, Button, Modal, Form, Input, Message, Tag, Space, Popconfirm, Typography, Empty } from '@arco-design/web-react';
import { IconPlus, IconEdit, IconDelete, IconRefresh } from '@arco-design/web-react/icon';
import axios from 'axios';
import useLocale from '@/utils/useLocale';
import logger from '@/utils/logger';
import styles from './style/index.module.less';

interface AgentItem { id: number | null; name: string; status: string; endpoint: string; description: string; hostname?: string; version?: string; node_name?: string; instance_count?: number; labels?: string[]; resources?: Record<string, unknown>; }
interface RunRecord { id: number; run_id: number; batch_id: number; testcase_name: string; status: string; created_at?: string; logs?: string; level?: string; message?: string; }

function Agents() {
  const t = useLocale();
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [visible, setVisible] = useState(false);
  const [editingAgent, setEditingAgent] = useState<AgentItem | null>(null);
  const [form] = Form.useForm();
  const [expandedRowKeys, setExpandedRowKeys] = useState<string[]>([]);
  const [logs, setLogs] = useState<Record<number, RunRecord[]>>({});
  // 074：实时查看/接管
  const [liveAgent, setLiveAgent] = useState<string | null>(null);
  const [liveImage, setLiveImage] = useState('');
  const [liveLoading, setLiveLoading] = useState(false);
  const [liveText, setLiveText] = useState('');
  const [liveKey, setLiveKey] = useState('');
  const liveImgRef = useRef<HTMLImageElement>(null);
  const liveTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchAgents = () => {
    setLoading(true);
    // online_only：管理页只关心"目前在线"的客户端（离线项无管理价值）
    axios.get('/api/agents', { params: { online_only: true } }).then((res) => setAgents(res.data || [])).catch((err) => Message.error(err?.response?.data?.detail || t['operate.failed'])).finally(() => setLoading(false));
  };

  useEffect(() => { fetchAgents(); }, []);

  const openModal = (agent?: AgentItem) => {
    setEditingAgent(agent || null);
    form.resetFields();
    if (agent) form.setFieldsValue({ name: agent.name, endpoint: agent.endpoint, description: agent.description });
    setVisible(true);
  };

  const handleSubmit = async () => {
    const values = await form.validate();
    try {
      if (editingAgent) {
        await axios.put(`/api/agents/${editingAgent.id}`, values);
        Message.success(t['update.success']);
      } else {
        await axios.post('/api/agents/register', values);
        Message.success(t['create.success']);
      }
      setVisible(false);
      fetchAgents();
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      Message.error(err.response?.data?.detail || t['operate.failed']);
    }
  };

  const handleDelete = async (agent: AgentItem) => {
    try {
      await axios.delete(`/api/agents/${agent.id}`);
      Message.success(t['deleted']);
      fetchAgents();
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      Message.error(err.response?.data?.detail || t['operate.failed']);
    }
  };

  const fetchLogs = async (agentId: number) => {
    if (logs[agentId]) return;
    try {
      const res = await axios.get(`/api/agents/${agentId}/logs`, { params: { page: 1, size: 50 } });
      setLogs((prev: Record<number, RunRecord[]>) => ({ ...prev, [agentId]: res.data.items || [] }));
    } catch (e: unknown) { logger.error('Failed to load agent logs:', e); }
  };

  const fetchLiveShot = async (name: string) => {
    try {
      const res = await axios.get(`/api/agents/${encodeURIComponent(name)}/live/screenshot`);
      setLiveImage(res.data?.screenshot_base64 ? `data:image/png;base64,${res.data.screenshot_base64}` : '');
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      logger.error('live screenshot failed', err);
    }
  };

  const openLive = (name: string) => {
    setLiveAgent(name);
    setLiveImage('');
    setLiveText('');
    setLiveKey('');
    setLiveLoading(true);
    fetchLiveShot(name).finally(() => setLiveLoading(false));
    if (liveTimerRef.current) clearInterval(liveTimerRef.current);
    liveTimerRef.current = setInterval(() => fetchLiveShot(name), 2000);
  };

  const closeLive = () => {
    setLiveAgent(null);
    setLiveImage('');
    if (liveTimerRef.current) { clearInterval(liveTimerRef.current); liveTimerRef.current = null; }
  };

  const sendLiveInput = async (payload: Record<string, unknown>) => {
    if (!liveAgent) return;
    try {
      await axios.post(`/api/agents/${encodeURIComponent(liveAgent)}/live/input`, payload);
      Message.success('已发送');
      fetchLiveShot(liveAgent);
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      Message.error(err.response?.data?.detail || '操作失败');
    }
  };

  const handleLiveClick = (e: React.MouseEvent<HTMLImageElement>) => {
    const img = liveImgRef.current;
    if (!img || !img.naturalWidth) return;
    const rect = img.getBoundingClientRect();
    const scale = img.naturalWidth / rect.width;
    sendLiveInput({
      action: 'click_xy',
      x: Math.round((e.clientX - rect.left) * scale),
      y: Math.round((e.clientY - rect.top) * scale),
    });
  };

  const statusColorMap: Record<string, string> = {
    online: 'green',
    offline: 'gray',
    busy: 'orange',
  };

  const columns = [
    { title: t['agent.name'], dataIndex: 'name', width: 150 },
    { title: t['agent.endpoint'], dataIndex: 'endpoint', width: 250 },
    {
      title: t['status'], dataIndex: 'status', width: 100,
      render: (v: string) => <Tag color={statusColorMap[v] || 'gray'}>{t[`agent.status.${v}`] || v}</Tag>,
    },
    {
      title: '标签/版本', width: 220,
      render: (_: unknown, r: AgentItem) => (
        <Space size={4} wrap>
          {(r.labels || []).map((lb) => <Tag key={lb} color="arcoblue">{lb}</Tag>)}
          {r.version ? <Tag color="gray">{r.version}</Tag> : null}
          {(r.instance_count || 1) > 1 ? <Tag color="green">{r.instance_count} 实例</Tag> : null}
        </Space>
      ),
    },
    { title: t['description'], dataIndex: 'description', ellipsis: true },
    {
      title: t['agent.last_heartbeat'], dataIndex: 'last_heartbeat', width: 170,
      render: (v: string) => v ? new Date(v).toLocaleString() : '-',
    },
    {
      title: t['actions'], width: 140,
      render: (_: unknown, r: AgentItem) => (
        <Space>
          <Button type="text" size="small" onClick={() => openLive(r.name)}>实时查看</Button>
          <Button type="text" size="small" icon={<IconEdit />} onClick={() => openModal(r)}>{t['edit']}</Button>
          <Popconfirm title={t['agent.delete.confirm'].replace('{name}', r.name)} onOk={() => handleDelete(r)}>
            <Button type="text" size="small" icon={<IconDelete />}>{t['delete']}</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Card>
        <div className={styles.toolbar}>
          <Space>
            <Button type="primary" icon={<IconPlus />} onClick={() => openModal()}>{t['agent.register']}</Button>
            <Button icon={<IconRefresh />} onClick={fetchAgents}>{t['refresh']}</Button>
          </Space>
          <Typography.Text type="secondary" className={styles['online-hint']}>{t['agent.online_only_hint']}</Typography.Text>
        </div>
        <Table
          columns={columns}
          data={agents}
          rowKey="id"
          loading={loading}
          pagination={false}
          expandedRowKeys={expandedRowKeys}
          onExpand={(record: AgentItem, opened: boolean) => {
            if (opened) {
              setExpandedRowKeys([String(record.id)]);
              fetchLogs(Number(record.id));
            } else {
              setExpandedRowKeys([]);
            }
          }}
          expandedRowRender={(r: AgentItem) => {
            const agentLogs = r.id != null ? logs[r.id] || [] : [];
            return (
              <div className={styles['log-section']}>
                <Typography.Text bold className={styles['log-section-title']}>{t['agent.recent_logs']}</Typography.Text>
                {agentLogs.length === 0 ? (
                  <Typography.Text type="secondary">{t['no.data']}</Typography.Text>
                ) : (
                  agentLogs.map((log: RunRecord) => (
                    <div key={log.id} className={styles['log-item']}>
                      <Tag color={log.level === 'error' ? 'red' : log.level === 'warn' ? 'orange' : 'blue'} className={styles['log-level-tag']}>{log.level}</Tag>
                      <span>{log.created_at ? new Date(log.created_at).toLocaleString() : ''}</span>
                      <span className={styles['log-time']}>{log.message}</span>
                    </div>
                  ))
                )}
              </div>
            );
          }}
        />
      </Card>

      <Modal
        visible={visible}
        onCancel={() => setVisible(false)}
        title={editingAgent ? t['agent.edit'] : t['agent.register']}
        onOk={handleSubmit}
      >
        <Form form={form} layout="vertical">
          <Form.Item field="name" label={t['agent.name']} rules={[{ required: true }]}>
            <Input placeholder={t['agent.name.placeholder']} disabled={!!editingAgent} />
          </Form.Item>
          <Form.Item field="endpoint" label={t['agent.endpoint']} rules={[{ required: true }]}>
            <Input placeholder={t['agent.endpoint.placeholder']} />
          </Form.Item>
          <Form.Item field="description" label={t['description']}>
            <Input.TextArea placeholder={t['description']} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        visible={!!liveAgent}
        onCancel={closeLive}
        footer={null}
        title={`实时查看：${liveAgent || ''}`}
        style={{ width: 960 }}
      >
        <div style={{ marginBottom: 8 }}>
          {liveImage ? (
            <img
              ref={liveImgRef}
              src={liveImage}
              alt="live"
              onClick={handleLiveClick}
              style={{ width: '100%', border: '1px solid #e5e6eb', cursor: 'crosshair', display: 'block' }}
            />
          ) : (
            <Empty description={liveLoading ? '正在获取截图…' : '暂无截图'} style={{ padding: '60px 0' }} />
          )}
        </div>
        <Space style={{ marginBottom: 8 }}>
          <Input
            value={liveText}
            onChange={setLiveText}
            placeholder="输入文本后回车发送"
            style={{ width: 260 }}
            onPressEnter={() => { if (liveText) { sendLiveInput({ action: 'type_text', text: liveText }); setLiveText(''); } }}
          />
          <Button type="primary" onClick={() => { if (liveText) { sendLiveInput({ action: 'type_text', text: liveText }); setLiveText(''); } }}>输入文本</Button>
        </Space>
        <Space>
          <Input
            value={liveKey}
            onChange={setLiveKey}
            placeholder="按键，如 Enter / Tab"
            style={{ width: 180 }}
            onPressEnter={() => { if (liveKey) { sendLiveInput({ action: 'press_key', key: liveKey }); setLiveKey(''); } }}
          />
          <Button onClick={() => { if (liveKey) { sendLiveInput({ action: 'press_key', key: liveKey }); setLiveKey(''); } }}>发送按键</Button>
          <Typography.Text type="secondary">点击截图可直接点击页面元素</Typography.Text>
        </Space>
      </Modal>
    </div>
  );
}

export default Agents;
