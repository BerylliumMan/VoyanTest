import React, { useCallback, useEffect, useState } from 'react';
import {
  Button, Card, Form, Input, Message, Modal, Popconfirm, Select, Space,
  Switch, Table, Tag, Typography,
} from '@arco-design/web-react';
import { IconDelete, IconEdit, IconPlus, IconRefresh } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet, apiPost } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';

interface Project { id: number; name: string }
interface UiElement {
  id: number; project_id: number; parent_id?: number | null; name: string;
  description?: string | null; is_folder: boolean; locator_type: string;
  locator_value?: string | null; locator_chain: any[]; shared: boolean;
}

export default function ElementsPage() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    const saved = Number(localStorage.getItem('elements.projectId') || 0);
    return globalProjectId || saved || undefined;
  });
  const [rows, setRows] = useState<UiElement[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [modal, setModal] = useState(false);
  const [editing, setEditing] = useState<UiElement | null>(null);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [isFolder, setIsFolder] = useState(false);
  const [parentId, setParentId] = useState<number | undefined>();
  const [locatorValue, setLocatorValue] = useState('');
  const [chainText, setChainText] = useState('');
  const [shared, setShared] = useState(true);
  const [syncModal, setSyncModal] = useState(false);
  const [syncCaseId, setSyncCaseId] = useState('');

  useEffect(() => {
    apiGet<Project[]>('/api/projects/').then((list) => setProjects(list || [])).catch(() => Message.error('加载项目失败'));
  }, []);
  useEffect(() => { if (globalProjectId) setProjectId(globalProjectId); }, [globalProjectId]);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const data = await apiGet<UiElement[]>(`/api/projects/${projectId}/elements`, keyword ? { keyword } : {});
      setRows(data || []);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载元素失败');
    } finally { setLoading(false); }
  }, [projectId, keyword]);
  useEffect(() => { load(); }, [load]);

  const folders = rows.filter((r) => r.is_folder);
  const openCreate = (parent?: number) => {
    setEditing(null); setName(''); setDescription(''); setIsFolder(false);
    setParentId(parent); setLocatorValue(''); setChainText(''); setShared(true); setModal(true);
  };
  const openEdit = (row: UiElement) => {
    setEditing(row); setName(row.name); setDescription(row.description || '');
    setIsFolder(row.is_folder); setParentId(row.parent_id || undefined);
    setLocatorValue(row.locator_value || ''); setShared(row.shared);
    setChainText(row.locator_chain?.length ? JSON.stringify(row.locator_chain, null, 2) : '');
    setModal(true);
  };
  const save = async () => {
    if (!name.trim()) { Message.warning('请输入名称'); return; }
    let chain: any[] | undefined;
    if (chainText.trim()) {
      try { const p = JSON.parse(chainText); if (!Array.isArray(p)) throw new Error(); chain = p; }
      catch { Message.error('候选链必须是 JSON 数组'); return; }
    }
    try {
      const payload: any = { name: name.trim(), description: description || null, is_folder: isFolder, parent_id: parentId || null, shared };
      if (!isFolder) {
        payload.locator_type = 'css'; payload.locator_value = locatorValue || null;
        if (chain) payload.locator_chain = chain;
        if (!locatorValue && !(chain && chain.length)) { Message.warning('元素至少需要主定位或候选链'); return; }
      }
      if (editing) await axios.patch(`/api/elements/${editing.id}`, payload);
      else await apiPost('/api/elements', { ...payload, project_id: projectId });
      Message.success('已保存'); setModal(false); load();
    } catch (e: any) { Message.error(e?.response?.data?.detail || '保存失败'); }
  };
  const remove = async (row: UiElement) => {
    try { await axios.delete(`/api/elements/${row.id}`); Message.success('已删除'); load(); }
    catch (e: any) { Message.error(e?.response?.data?.detail || '删除失败'); }
  };
  const syncCase = async () => {
    const id = Number(syncCaseId);
    if (!id) { Message.warning('请输入用例 ID'); return; }
    try {
      const res: any = await apiPost(`/api/elements/sync-from-case/${id}`, {});
      Message.success(`同步完成：新增 ${res.added}，跳过 ${res.skipped}`);
      setSyncModal(false); setSyncCaseId(''); load();
    } catch (e: any) { Message.error(e?.response?.data?.detail || '同步失败'); }
  };

  const columns = [
    { title: '名称', dataIndex: 'name', render: (v: string, r: UiElement) => r.is_folder ? <Tag color="arcoblue">📁 {v}</Tag> : v },
    { title: '类型', dataIndex: 'is_folder', width: 90, render: (v: boolean) => v ? '文件夹' : '元素' },
    { title: '主定位', dataIndex: 'locator_value', ellipsis: true },
    { title: '候选链', dataIndex: 'locator_chain', width: 100, render: (v: any[]) => <Tag>{v?.length || 0}</Tag> },
    { title: '共享', dataIndex: 'shared', width: 80, render: (v: boolean) => v ? '是' : '否' },
    { title: '操作', width: 150, render: (_: any, row: UiElement) => (
      <Space>
        <Button size="mini" icon={<IconEdit />} onClick={() => openEdit(row)}>编辑</Button>
        <Popconfirm title="确认删除？" onOk={() => remove(row)}>
          <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
        </Popconfirm>
      </Space>
    ) },
  ];

  return (
    <div>
      <Card style={{ marginBottom: 16 }}>
        <Space wrap>
          <span>项目：</span>
          <Select style={{ width: 220 }} value={projectId}
            options={projects.map((p) => ({ label: p.name, value: p.id }))}
            onChange={(v) => { setProjectId(v as number); if (v) { localStorage.setItem('elements.projectId', String(v)); setGlobalProjectId(v as number); } }} />
          <Input.Search placeholder="搜索名称" allowClear style={{ width: 200 }}
            onSearch={(v) => setKeyword(v)} onClear={() => setKeyword('')} />
          <Button icon={<IconRefresh />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<IconPlus />} onClick={() => openCreate()}>新建元素</Button>
          <Button onClick={() => setSyncModal(true)}>从用例同步</Button>
          <Typography.Text type="secondary">共 {rows.length} 条</Typography.Text>
        </Space>
      </Card>
      <Card><Table rowKey="id" loading={loading} data={rows} columns={columns} pagination={{ pageSize: 20 }} /></Card>

      <Modal title={editing ? '编辑元素' : '新建元素'} visible={modal}
        onCancel={() => setModal(false)} onOk={save} okText="保存" style={{ width: 620 }}>
        <Form layout="vertical">
          <Form.Item label="名称"><Input value={name} onChange={setName} /></Form.Item>
          <Form.Item label="描述"><Input.TextArea value={description} onChange={setDescription} rows={2} /></Form.Item>
          <Space size={24}>
            <Form.Item label="类型">
              <Select style={{ width: 140 }} value={isFolder ? 'folder' : 'element'}
                options={[{ label: '元素', value: 'element' }, { label: '文件夹', value: 'folder' }]}
                onChange={(v) => setIsFolder(v === 'folder')} disabled={!!editing} />
            </Form.Item>
            <Form.Item label="父文件夹">
              <Select style={{ width: 180 }} allowClear placeholder="根目录" value={parentId}
                options={folders.filter((f) => f.id !== editing?.id).map((f) => ({ label: f.name, value: f.id }))}
                onChange={(v) => setParentId(v as number)} />
            </Form.Item>
            <Form.Item label="共享"><Switch checked={shared} onChange={setShared} /></Form.Item>
          </Space>
          {!isFolder && (<>
            <Form.Item label="主定位（Playwright 表达式）">
              <Input value={locatorValue} onChange={setLocatorValue}
                placeholder='page.get_by_role("button", name="保存") 或 #save-btn' />
            </Form.Item>
            <Form.Item label="候选链（JSON 数组，可选）">
              <Input.TextArea value={chainText} onChange={setChainText} rows={4}
                placeholder='[{"type":"role","role":"button","name":"保存"},{"type":"css","value":"#save-btn"}]' />
            </Form.Item>
          </>)}
        </Form>
      </Modal>

      <Modal title="从用例同步元素" visible={syncModal} onCancel={() => setSyncModal(false)} onOk={syncCase} okText="同步">
        <Form layout="vertical">
          <Form.Item label="用例 ID" extra="扫描该用例步骤中的语义定位器，按名称去重写入元素库">
            <Input value={syncCaseId} onChange={setSyncCaseId} placeholder="例如 799" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
