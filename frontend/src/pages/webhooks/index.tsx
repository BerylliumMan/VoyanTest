import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Button, Card, Input, Message, Modal, Popconfirm, Select, Space,
  Switch, Table, Tag, Typography,
} from '@arco-design/web-react';
import { IconDelete, IconEdit, IconPlus, IconRefresh, IconSend } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';

interface WebhookItem {
  id: number; project_id: number; plan_id?: number | null; name: string;
  channel: string; url: string; has_secret: boolean; notify_on: string[];
  at_mobiles: string[]; enabled: boolean; last_status?: string | null;
  last_error?: string | null; last_sent_at?: string | null;
}
interface PlanItem { id: number; name: string }

const CHANNELS = [
  { label: '钉钉', value: 'dingtalk' },
  { label: '企业微信', value: 'wecom' },
  { label: '飞书', value: 'feishu' },
  { label: '自定义', value: 'custom' },
];
const channelTag: Record<string, string> = {
  dingtalk: 'blue', wecom: 'green', feishu: 'purple', custom: 'gray',
};

export default function WebhooksPage() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<{ id: number; name: string }[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    const saved = Number(localStorage.getItem('webhooks.projectId') || 0);
    return globalProjectId || saved || undefined;
  });
  const [plans, setPlans] = useState<PlanItem[]>([]);
  const [rows, setRows] = useState<WebhookItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [modal, setModal] = useState(false);
  const [editing, setEditing] = useState<WebhookItem | null>(null);
  const [name, setName] = useState('');
  const [channel, setChannel] = useState('dingtalk');
  const [url, setUrl] = useState('');
  const [secret, setSecret] = useState('');
  const [planId, setPlanId] = useState<number | undefined>(undefined);
  const [mobiles, setMobiles] = useState('');
  const [enabled, setEnabled] = useState(true);

  useEffect(() => {
    apiGet<{ items: { id: number; name: string }[] }>('/api/projects/').then((d) => {
      const list = (d as any)?.items || (d as any) || [];
      setProjects(Array.isArray(list) ? list : []);
      if (!projectId && list?.[0]?.id) setProjectId(list[0].id);
    }).catch(() => setProjects([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('webhooks.projectId', String(projectId));
    apiGet<{ items: PlanItem[] }>(`/api/plans?project_id=${projectId}`).then((d) => {
      const items = (d as any)?.items || [];
      setPlans(Array.isArray(items) ? items.map((p: any) => ({ id: p.id, name: p.name })) : []);
    }).catch(() => setPlans([]));
  }, [projectId]);

  useEffect(() => {
    if (!globalProjectId) return;
    setProjectId(globalProjectId);
  }, [globalProjectId]);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const d = await apiGet<{ items: WebhookItem[] }>(`/api/projects/${projectId}/webhooks`);
      setRows((d as any)?.items || []);
    } catch (e: any) {
      Message.error(e?.message || '加载失败');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { void load(); }, [load]);

  const openCreate = () => {
    setEditing(null); setName(''); setChannel('dingtalk'); setUrl('');
    setSecret(''); setPlanId(undefined); setMobiles(''); setEnabled(true);
    setModal(true);
  };
  const openEdit = (row: WebhookItem) => {
    setEditing(row); setName(row.name); setChannel(row.channel); setUrl(row.url);
    setSecret(''); setPlanId(row.plan_id || undefined);
    setMobiles((row.at_mobiles || []).join(',')); setEnabled(row.enabled);
    setModal(true);
  };

  const submit = async () => {
    if (!projectId) return;
    if (!name.trim() || !url.trim()) { Message.warning('名称和 URL 不能为空'); return; }
    const body: any = {
      name: name.trim(), channel, url: url.trim(), plan_id: planId ?? null,
      at_mobiles: mobiles.split(',').map((s) => s.trim()).filter(Boolean),
      enabled, notify_on: ['batch_finished'],
    };
    if (secret.trim()) body.secret = secret.trim();
    try {
      if (editing) {
        await axios.patch(`/api/webhooks/${editing.id}`, body);
      } else {
        body.project_id = projectId;
        await apiPost('/api/projects/' + projectId + '/webhooks', body);
      }
      Message.success('已保存');
      setModal(false); void load();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || e?.message || '保存失败');
    }
  };

  const testSend = async (row: WebhookItem) => {
    try {
      await apiPost(`/api/webhooks/${row.id}/test`);
      Message.success('测试消息已发送');
      void load();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail?.message || e?.message || '发送失败');
    }
  };

  const remove = async (row: WebhookItem) => {
    try {
      await axios.delete(`/api/webhooks/${row.id}`);
      Message.success('已删除'); void load();
    } catch (e: any) {
      Message.error(e?.message || '删除失败');
    }
  };

  const columns = [
    { title: '名称', dataIndex: 'name' },
    {
      title: '渠道', dataIndex: 'channel', width: 110,
      render: (v: string) => <Tag color={channelTag[v] || 'gray'}>{CHANNELS.find((c) => c.value === v)?.label || v}</Tag>,
    },
    {
      title: '绑定计划', dataIndex: 'plan_id', width: 160,
      render: (v?: number | null) => (v ? plans.find((p) => p.id === v)?.name || `#${v}` : <Tag>项目级</Tag>),
    },
    { title: 'URL', dataIndex: 'url', ellipsis: true },
    {
      title: '最近状态', width: 170,
      render: (_: any, r: WebhookItem) => (
        <Space direction="vertical" size={0}>
          {r.last_status
            ? <Tag color={r.last_status === 'ok' ? 'green' : 'red'}>{r.last_status}</Tag>
            : <Typography.Text type="secondary">未发送</Typography.Text>}
          {r.last_sent_at ? <Typography.Text style={{ fontSize: 11 }} type="secondary">{r.last_sent_at}</Typography.Text> : null}
        </Space>
      ),
    },
    {
      title: '启用', dataIndex: 'enabled', width: 80,
      render: (v: boolean) => <Tag color={v ? 'green' : 'gray'}>{v ? '启用' : '停用'}</Tag>,
    },
    {
      title: '操作', width: 210,
      render: (_: any, r: WebhookItem) => (
        <Space>
          <Button size="mini" icon={<IconSend />} onClick={() => testSend(r)}>测试</Button>
          <Button size="mini" icon={<IconEdit />} onClick={() => openEdit(r)} />
          <Popconfirm title="删除该 Webhook？" onOk={() => remove(r)}>
            <Button size="mini" status="danger" icon={<IconDelete />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <Card
      title="Webhook 通知"
      extra={(
        <Space>
          <Select
            style={{ width: 220 }}
            placeholder="选择项目"
            value={projectId}
            onChange={(v) => { setProjectId(Number(v)); setGlobalProjectId(Number(v)); }}
            options={projects.map((p) => ({ label: p.name, value: p.id }))}
            showSearch
            filterOption={(input, option) => String((option as any)?.label || '').includes(input)}
          />
          <Button icon={<IconRefresh />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<IconPlus />} onClick={openCreate}>新建 Webhook</Button>
        </Space>
      )}
    >
      <Alert
        style={{ marginBottom: 12 }}
        type="info"
        content="批次完成（含环境重试/定位自愈）后推送到钉钉/企业微信/飞书/自定义网关；绑定计划时仅该计划的轮次批次会推送，不绑定则项目级全量。"
      />
      <Table rowKey="id" loading={loading} columns={columns as any} data={rows} pagination={false} />
      <Modal
        visible={modal}
        title={editing ? '编辑 Webhook' : '新建 Webhook'}
        onCancel={() => setModal(false)}
        onOk={submit}
        okText="保存"
        style={{ width: 620 }}
      >
        <Space direction="vertical" style={{ width: '100%' }} size="medium">
          <Input addBefore="名称" value={name} onChange={setName} placeholder="例如：回归群通知" />
          <Select addBefore="渠道" value={channel} onChange={setChannel} options={CHANNELS} style={{ width: '100%' }} />
          <Input addBefore="URL" value={url} onChange={setUrl} placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." />
          <Input.Password addBefore="Secret" value={secret} onChange={setSecret} placeholder={editing?.has_secret ? '已设置，留空不修改' : '钉钉/飞书加签 secret（可选）'} />
          <Select
            addBefore="计划" allowClear placeholder="不绑定=项目级"
            value={planId} onChange={(v) => setPlanId(v ? Number(v) : undefined)}
            options={plans.map((p) => ({ label: p.name, value: p.id }))}
            style={{ width: '100%' }}
          />
          <Input addBefore="@手机" value={mobiles} onChange={setMobiles} placeholder="多个用逗号分隔，仅钉钉/企微" />
          <Space><span>启用</span><Switch checked={enabled} onChange={setEnabled} /></Space>
        </Space>
      </Modal>
    </Card>
  );
}
