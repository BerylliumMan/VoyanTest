import React, { useCallback, useEffect, useState } from 'react';
import {
  Button, Card, Checkbox, Empty, Form, Input, Message, Modal, Popconfirm,
  Select, Space, Switch, Table, Tabs, Tag, Typography,
} from '@arco-design/web-react';
import { IconDelete, IconEdit, IconPlus, IconRefresh } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet } from '@/utils/apiRequest';
import { getGlobalProjectId, useGlobalProject } from '@/utils/globalProject';

interface Project { id: number; name: string }
interface Environment { id: number; name: string }
interface DataPool {
  id: number; project_id: number; name: string; description?: string | null;
  environment_id?: number | null; enabled: boolean;
  item_count?: number; items?: PoolItem[];
}
interface PoolItem {
  id: number; pool_id: number; key: string; value: string;
  is_secret: boolean; description?: string | null;
}
interface VirtualService {
  id: number; project_id: number; name?: string | null;
  match_prefix: string; target_prefix: string;
  environment_id?: number | null; enabled: boolean; description?: string | null;
}

export default function TestDataPage() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    const saved = Number(localStorage.getItem('test_data.projectId') || 0);
    return getGlobalProjectId() || saved || undefined;
  });

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);
  const [environments, setEnvironments] = useState<Environment[]>([]);
  const [pools, setPools] = useState<DataPool[]>([]);
  const [services, setServices] = useState<VirtualService[]>([]);
  const [loading, setLoading] = useState(false);

  // 数据池表单
  const [poolModal, setPoolModal] = useState(false);
  const [poolEdit, setPoolEdit] = useState<DataPool | null>(null);
  const [poolName, setPoolName] = useState('');
  const [poolDesc, setPoolDesc] = useState('');
  const [poolEnv, setPoolEnv] = useState<number | undefined>();
  const [poolEnabled, setPoolEnabled] = useState(true);

  // 变量项表单
  const [itemModal, setItemModal] = useState(false);
  const [itemPool, setItemPool] = useState<DataPool | null>(null);
  const [itemEdit, setItemEdit] = useState<PoolItem | null>(null);
  const [itemKey, setItemKey] = useState('');
  const [itemValue, setItemValue] = useState('');
  const [itemSecret, setItemSecret] = useState(false);
  const [itemDesc, setItemDesc] = useState('');

  // 虚拟服务表单
  const [svcModal, setSvcModal] = useState(false);
  const [svcEdit, setSvcEdit] = useState<VirtualService | null>(null);
  const [svcName, setSvcName] = useState('');
  const [svcMatch, setSvcMatch] = useState('');
  const [svcTarget, setSvcTarget] = useState('');
  const [svcEnv, setSvcEnv] = useState<number | undefined>();
  const [svcEnabled, setSvcEnabled] = useState(true);
  const [svcDesc, setSvcDesc] = useState('');

  useEffect(() => {
    apiGet<Project[]>('/api/projects/').then((list) => {
      setProjects(list || []);
      setProjectId((cur) => cur || list?.[0]?.id);
    }).catch(() => Message.error('加载项目失败'));
  }, []);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('test_data.projectId', String(projectId));
    apiGet<Environment[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvironments(list || []);
    }).catch(() => setEnvironments([]));
  }, [projectId]);

  const loadAll = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const [poolRes, svcRes] = await Promise.all([
        apiGet<{ items: DataPool[] }>(`/api/projects/${projectId}/data-pools`),
        apiGet<{ items: VirtualService[] }>(`/api/projects/${projectId}/virtual-services`),
      ]);
      setPools(poolRes?.items || []);
      setServices(svcRes?.items || []);
    } catch (e) {
      Message.error('加载数据失败');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { loadAll(); }, [loadAll]);

  const envName = (id?: number | null) =>
    environments.find((e) => e.id === id)?.name || '全部环境';

  const openPoolForm = (pool?: DataPool) => {
    setPoolEdit(pool || null);
    setPoolName(pool?.name || '');
    setPoolDesc(pool?.description || '');
    setPoolEnv(pool?.environment_id ?? undefined);
    setPoolEnabled(pool?.enabled ?? true);
    setPoolModal(true);
  };

  const savePool = async () => {
    if (!poolName.trim()) { Message.warning('请填写数据池名称'); return; }
    const payload = {
      name: poolName.trim(), description: poolDesc || null,
      environment_id: poolEnv ?? null, enabled: poolEnabled,
    };
    try {
      if (poolEdit) {
        await axios.patch(`/api/data-pools/${poolEdit.id}`, payload);
      } else {
        await axios.post(`/api/projects/${projectId}/data-pools`, { project_id: projectId, ...payload });
      }
      Message.success('数据池已保存');
      setPoolModal(false);
      loadAll();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  const openItemForm = (pool: DataPool, item?: PoolItem) => {
    setItemPool(pool);
    setItemEdit(item || null);
    setItemKey(item?.key || '');
    setItemValue(item?.value || '');
    setItemSecret(item?.is_secret || false);
    setItemDesc(item?.description || '');
    setItemModal(true);
  };

  const saveItem = async () => {
    if (!itemPool) return;
    if (!itemKey.trim()) { Message.warning('请填写变量名'); return; }
    const masked = itemValue === '******';
    try {
      if (itemEdit) {
        const patch: Record<string, unknown> = { is_secret: itemSecret, description: itemDesc || null };
        // 值仍是掩码（未修改）时不上传，避免把 ****** 写回真实值
        if (!masked) patch.value = itemValue;
        await axios.patch(`/api/data-pool-items/${itemEdit.id}`, patch);
      } else {
        await axios.post(`/api/data-pools/${itemPool.id}/items`, {
          key: itemKey.trim(), value: itemValue, is_secret: itemSecret, description: itemDesc || null,
        });
      }
      Message.success('变量已保存');
      setItemModal(false);
      loadAll();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  const openSvcForm = (svc?: VirtualService) => {
    setSvcEdit(svc || null);
    setSvcName(svc?.name || '');
    setSvcMatch(svc?.match_prefix || '');
    setSvcTarget(svc?.target_prefix || '');
    setSvcEnv(svc?.environment_id ?? undefined);
    setSvcEnabled(svc?.enabled ?? true);
    setSvcDesc(svc?.description || '');
    setSvcModal(true);
  };

  const saveSvc = async () => {
    if (!svcMatch.trim() || !svcTarget.trim()) { Message.warning('请填写匹配与目标前缀'); return; }
    const payload = {
      name: svcName.trim() || null, match_prefix: svcMatch.trim(), target_prefix: svcTarget.trim(),
      environment_id: svcEnv ?? null, enabled: svcEnabled, description: svcDesc || null,
    };
    try {
      if (svcEdit) {
        await axios.patch(`/api/virtual-services/${svcEdit.id}`, payload);
      } else {
        await axios.post(`/api/projects/${projectId}/virtual-services`, { project_id: projectId, ...payload });
      }
      Message.success('虚拟服务已保存');
      setSvcModal(false);
      loadAll();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  const poolColumns = [
    { title: '名称', dataIndex: 'name' },
    { title: '环境', render: (_: any, row: DataPool) => <Tag size="small">{envName(row.environment_id)}</Tag> },
    { title: '变量数', dataIndex: 'item_count', width: 80 },
    { title: '启用', render: (_: any, row: DataPool) => <Tag color={row.enabled ? 'green' : 'gray'} size="small">{row.enabled ? '启用' : '停用'}</Tag> },
    { title: '说明', dataIndex: 'description', ellipsis: true },
    {
      title: '操作', width: 260, render: (_: any, row: DataPool) => (
        <Space size="small">
          <Button size="mini" icon={<IconPlus />} onClick={() => openItemForm(row)}>变量</Button>
          <Button size="mini" icon={<IconEdit />} onClick={() => openPoolForm(row)}>编辑</Button>
          <Popconfirm title="确认删除该数据池？" onOk={async () => {
            await axios.delete(`/api/data-pools/${row.id}`);
            Message.success('已删除'); loadAll();
          }}>
            <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const itemColumns = [
    { title: '变量名', dataIndex: 'key', width: 160 },
    { title: '值', dataIndex: 'value', ellipsis: true, render: (v: string, row: PoolItem) => row.is_secret ? <Tag color="orange" size="small">{v}</Tag> : v },
    { title: '敏感', width: 70, render: (_: any, row: PoolItem) => <Checkbox checked={row.is_secret} disabled /> },
    { title: '说明', dataIndex: 'description', ellipsis: true },
    {
      title: '操作', width: 140, render: (_: any, row: PoolItem) => (
        <Space size="small">
          <Button size="mini" icon={<IconEdit />} onClick={() => itemPool && openItemForm(itemPool, row)}>编辑</Button>
          <Popconfirm title="确认删除该变量？" onOk={async () => {
            await axios.delete(`/api/data-pool-items/${row.id}`);
            Message.success('已删除'); loadAll();
          }}>
            <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const svcColumns = [
    { title: '名称', dataIndex: 'name', width: 140 },
    { title: '匹配前缀', dataIndex: 'match_prefix', ellipsis: true },
    { title: '目标前缀', dataIndex: 'target_prefix', ellipsis: true },
    { title: '环境', render: (_: any, row: VirtualService) => <Tag size="small">{envName(row.environment_id)}</Tag> },
    { title: '启用', render: (_: any, row: VirtualService) => <Tag color={row.enabled ? 'green' : 'gray'} size="small">{row.enabled ? '启用' : '停用'}</Tag> },
    {
      title: '操作', width: 140, render: (_: any, row: VirtualService) => (
        <Space size="small">
          <Button size="mini" icon={<IconEdit />} onClick={() => openSvcForm(row)}>编辑</Button>
          <Popconfirm title="确认删除该虚拟服务？" onOk={async () => {
            await axios.delete(`/api/virtual-services/${row.id}`);
            Message.success('已删除'); loadAll();
          }}>
            <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <Card>
      <Space size="large" style={{ marginBottom: 12 }}>
        <Space>
          <Typography.Text>项目</Typography.Text>
          <Select
            style={{ width: 220 }}
            value={projectId}
            onChange={(v) => { setProjectId(v as number); setGlobalProjectId(v as number); }}
            placeholder="选择项目"
            showSearch
            filterOption={(input: string, option: any) => String(option?.label || '').toLowerCase().includes(input.toLowerCase())}
            options={projects.map((p) => ({ label: p.name, value: p.id }))}
          />
        </Space>
        <Button icon={<IconRefresh />} onClick={loadAll} loading={loading}>刷新</Button>
      </Space>

      <Tabs defaultActiveTab="pools">
        <Tabs.TabPane key="pools" title={`数据池（${pools.length}）`}>
          <div style={{ marginBottom: 8 }}>
            <Button type="primary" size="small" icon={<IconPlus />} onClick={() => openPoolForm()}>新建数据池</Button>
          </div>
          <Table
            rowKey="id" size="small" loading={loading} columns={poolColumns} data={pools}
            noDataElement={<Empty description="暂无数据池" />}
            expandedRowRender={(row: DataPool) => (
              <Table
                rowKey="id" size="mini" columns={itemColumns} data={row.items || []}
                pagination={false} noDataElement={<Empty description="暂无变量" />}
              />
            )}
          />
        </Tabs.TabPane>

        <Tabs.TabPane key="services" title={`虚拟服务（${services.length}）`}>
          <div style={{ marginBottom: 8 }}>
            <Button type="primary" size="small" icon={<IconPlus />} onClick={() => openSvcForm()}>新建虚拟服务</Button>
          </div>
          <Table
            rowKey="id" size="small" loading={loading} columns={svcColumns} data={services}
            noDataElement={<Empty description="暂无虚拟服务" />}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            执行 API 用例时按「匹配前缀 → 目标前缀」重写请求 URL（长前缀优先）；绑定环境后仅在该环境生效。
          </Typography.Text>
        </Tabs.TabPane>
      </Tabs>

      {/* 数据池表单 */}
      <Modal
        title={poolEdit ? '编辑数据池' : '新建数据池'}
        visible={poolModal}
        onCancel={() => setPoolModal(false)}
        onOk={savePool}
        unmountOnExit
      >
        <Form layout="vertical">
          <Form.Item label="名称" required>
            <Input value={poolName} onChange={setPoolName} placeholder="如 登录账号池" maxLength={100} />
          </Form.Item>
          <Form.Item label="绑定环境（留空对所有环境生效）">
            <Select
              allowClear value={poolEnv} onChange={(v) => setPoolEnv(v as number | undefined)}
              placeholder="选择环境"
            >
              {environments.map((e) => <Select.Option key={e.id} value={e.id}>{e.name}</Select.Option>)}
            </Select>
          </Form.Item>
          <Form.Item label="说明">
            <Input value={poolDesc} onChange={setPoolDesc} placeholder="用途说明" />
          </Form.Item>
          <Form.Item label="启用">
            <Switch checked={poolEnabled} onChange={setPoolEnabled} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 变量表单 */}
      <Modal
        title={itemEdit ? `编辑变量：${itemEdit.key}` : `新增变量（${itemPool?.name || ''}）`}
        visible={itemModal}
        onCancel={() => setItemModal(false)}
        onOk={saveItem}
        unmountOnExit
      >
        <Form layout="vertical">
          <Form.Item label="变量名" required>
            <Input value={itemKey} onChange={setItemKey} placeholder="如 username / base_url" disabled={!!itemEdit} />
          </Form.Item>
          <Form.Item label={itemSecret ? '值（敏感，掩码显示）' : '值'}>
            <Input value={itemValue} onChange={setItemValue} placeholder="变量值" />
          </Form.Item>
          <Form.Item label="敏感变量（脱敏显示）">
            <Switch checked={itemSecret} onChange={setItemSecret} />
          </Form.Item>
          <Form.Item label="说明">
            <Input value={itemDesc} onChange={setItemDesc} placeholder="变量说明" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 虚拟服务表单 */}
      <Modal
        title={svcEdit ? '编辑虚拟服务' : '新建虚拟服务'}
        visible={svcModal}
        onCancel={() => setSvcModal(false)}
        onOk={saveSvc}
        unmountOnExit
      >
        <Form layout="vertical">
          <Form.Item label="名称">
            <Input value={svcName} onChange={setSvcName} placeholder="如 支付接口桩" />
          </Form.Item>
          <Form.Item label="匹配前缀" required>
            <Input value={svcMatch} onChange={setSvcMatch} placeholder="https://api.pay.example" />
          </Form.Item>
          <Form.Item label="目标前缀" required>
            <Input value={svcTarget} onChange={setSvcTarget} placeholder="http://127.0.0.1:8896" />
          </Form.Item>
          <Form.Item label="绑定环境（留空对所有环境生效）">
            <Select
              allowClear value={svcEnv} onChange={(v) => setSvcEnv(v as number | undefined)}
              placeholder="选择环境"
            >
              {environments.map((e) => <Select.Option key={e.id} value={e.id}>{e.name}</Select.Option>)}
            </Select>
          </Form.Item>
          <Form.Item label="说明">
            <Input value={svcDesc} onChange={setSvcDesc} placeholder="用途说明" />
          </Form.Item>
          <Form.Item label="启用">
            <Switch checked={svcEnabled} onChange={setSvcEnabled} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
