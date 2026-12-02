import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button, Card, Checkbox, Descriptions, Empty, Form, Input, Message, Modal, Select, Space,
  Table, Tag, Typography, Input as ArcoInput,
} from '@arco-design/web-react';
import { IconRefresh, IconRobot, IconScan } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet } from '@/utils/apiRequest';
import { getGlobalProjectId, useGlobalProject } from '@/utils/globalProject';

interface Project { id: number; name: string }
interface Environment { id: number; name: string }
interface Binding {
  project_id: number; repo_url: string; branch: string; auth_type: string;
  has_secret: boolean; source_root?: string | null; last_sync_at?: string | null;
  last_commit?: string | null; last_error?: string | null;
}
interface UiPage {
  id: number; route: string; name: string; component_path?: string | null;
  page_title?: string | null; status: string; elements_count: number;
  screenshot_path?: string | null; last_crawled_at?: string | null;
}
interface GenCase {
  gen_case_id: string; page_id: number; title: string; test_steps?: string;
  expected_result?: string; structured_steps?: any[];
}

const statusColor: Record<string, string> = {
  active: 'green', dynamic: 'orange', offline: 'gray', failed: 'red',
};

export default function UiPages() {
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    const saved = Number(localStorage.getItem('ui_pages.projectId') || 0);
    return getGlobalProjectId() || saved || undefined;
  });

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);
  const [environments, setEnvironments] = useState<Environment[]>([]);
  const [environmentId, setEnvironmentId] = useState<number | undefined>();
  const [binding, setBinding] = useState<Binding | null>(null);
  const [pages, setPages] = useState<UiPage[]>([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<number[]>([]);
  const [repoUrl, setRepoUrl] = useState('');
  const [branch, setBranch] = useState('main');
  const [authType, setAuthType] = useState('https_token');
  const [secret, setSecret] = useState('');
  const [sourceRoot, setSourceRoot] = useState('');
  const [busy, setBusy] = useState('');
  const [genOpen, setGenOpen] = useState(false);
  const [genCases, setGenCases] = useState<GenCase[]>([]);
  const [genSelected, setGenSelected] = useState<string[]>([]);
  const [genSession, setGenSession] = useState('');
  const [genWarnings, setGenWarnings] = useState<string[]>([]);
  const [impactOpen, setImpactOpen] = useState(false);
  const [impactFiles, setImpactFiles] = useState('');
  const [impactResult, setImpactResult] = useState<any>(null);
  const [includeLlm, setIncludeLlm] = useState(true);
  const [impactBusy, setImpactBusy] = useState('');

  useEffect(() => {
    apiGet<Project[]>('/api/projects/').then((list) => {
      setProjects(list || []);
      setProjectId((cur) => cur || list?.[0]?.id);
    }).catch(() => Message.error('加载项目失败'));
  }, []);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('ui_pages.projectId', String(projectId));
    apiGet<Environment[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvironments(list || []);
      const saved = Number(localStorage.getItem(`ui_pages.env.${projectId}`) || 0);
      const ids = (list || []).map((e) => e.id);
      setEnvironmentId(ids.includes(saved) ? saved : (list || [])[0]?.id);
    }).catch(() => setEnvironments([]));
  }, [projectId]);

  const loadBinding = useCallback(async () => {
    if (!projectId) return;
    try {
      const res = await apiGet<{ binding: Binding | null }>(`/api/ui-pages/repos/${projectId}`);
      setBinding(res.binding);
      if (res.binding) {
        setRepoUrl(res.binding.repo_url);
        setBranch(res.binding.branch || 'main');
        setAuthType(res.binding.auth_type || 'https_token');
        setSourceRoot(res.binding.source_root || '');
      }
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载前端仓库失败');
    }
  }, [projectId]);

  const loadPages = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await apiGet<{ items: UiPage[] }>('/api/ui-pages', { project_id: projectId });
      setPages(res.items || []);
      setSelected((cur) => cur.filter((id) => (res.items || []).some((p) => p.id === id)));
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载页面失败');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { loadBinding(); loadPages(); }, [loadBinding, loadPages]);

  const saveBinding = async () => {
    if (!projectId || !repoUrl.trim()) { Message.warning('请填写前端仓库地址'); return; }
    setBusy('save');
    try {
      if (binding) {
        await axios.put(`/api/ui-pages/repos/${projectId}`, {
          repo_url: repoUrl.trim(), branch: branch.trim() || 'main', auth_type: authType,
          auth_secret: secret || undefined, source_root: sourceRoot.trim() || null,
        });
      } else {
        await axios.post('/api/ui-pages/repos', {
          project_id: projectId, repo_url: repoUrl.trim(), branch: branch.trim() || 'main',
          auth_type: authType, auth_secret: secret || undefined,
          source_root: sourceRoot.trim() || null,
        });
      }
      setSecret('');
      Message.success('已保存前端仓库');
      loadBinding();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    } finally { setBusy(''); }
  };

  const testRepo = async () => {
    if (!projectId) return;
    setBusy('test');
    try {
      const res = await axios.post(`/api/ui-pages/repos/${projectId}/test`);
      Message.success(`连接成功，远端引用 ${res.data?.refs ?? 0} 个`);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '连接失败');
    } finally { setBusy(''); }
  };

  const scan = async () => {
    if (!projectId) return;
    setBusy('scan');
    try {
      const res = await axios.post(`/api/ui-pages/repos/${projectId}/sync`);
      const d = res.data || {};
      Message.success(`扫描完成：${d.framework || 'unknown'}，发现 ${d.routes_found ?? 0} 个路由，新增 ${d.added ?? 0}，下线 ${d.offline ?? 0}`);
      if (d.warnings?.length) Message.info(d.warnings.slice(0, 2).join('；'));
      loadBinding();
      loadPages();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '扫描失败');
    } finally { setBusy(''); }
  };

  const capture = async () => {
    if (!projectId || !environmentId) { Message.warning('请先选择环境和页面'); return; }
    if (!selected.length) { Message.warning('请勾选页面'); return; }
    setBusy('capture');
    try {
      const res = await axios.post('/api/ui-pages/capture', {
        project_id: projectId, environment_id: environmentId, page_ids: selected, force: true,
      });
      const d = res.data || {};
      Message.success(`采集完成：成功 ${d.captured ?? 0}，失败 ${d.failed ?? 0}`);
      if (d.warnings?.length) Message.info(d.warnings.slice(0, 2).join('；'));
      loadPages();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '采集失败');
    } finally { setBusy(''); }
  };

  const generate = async () => {
    if (!projectId) return;
    const ready = pages.filter((p) => selected.includes(p.id) && p.elements_count > 0);
    if (!ready.length) { Message.warning('请选择已采集的页面'); return; }
    setBusy('generate');
    try {
      const res = await axios.post('/api/ui-pages/generate', {
        project_id: projectId, environment_id: environmentId,
        page_ids: ready.map((p) => p.id), requirement: '', max_per_page: 2,
      });
      const d = res.data || {};
      setGenSession(d.session_id || '');
      setGenCases(d.cases || []);
      setGenWarnings(d.warnings || []);
      setGenSelected((d.cases || []).map((c: GenCase) => c.gen_case_id));
      setGenOpen(true);
      if (!(d.cases || []).length) Message.warning('未生成有效用例，请查看警告');
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '生成失败');
    } finally { setBusy(''); }
  };

  const importCases = async () => {
    if (!genSession || !genSelected.length) { Message.warning('请勾选用例'); return; }
    setBusy('import');
    try {
      const res = await axios.post(`/api/ui-pages/generate/${genSession}/import`, {
        selected_ids: genSelected,
      });
      Message.success(`导入 ${res.data?.imported_count ?? 0} 条，跳过 ${res.data?.skipped_count ?? 0} 条`);
      setGenOpen(false);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '导入失败');
    } finally { setBusy(''); }
  };

  const columns = useMemo(() => [
    { title: '路由', dataIndex: 'route', width: 220, render: (v: string) => <Typography.Text code>{v}</Typography.Text> },
    { title: '页面', dataIndex: 'name', width: 160 },
    { title: '标题', dataIndex: 'page_title', render: (v: string) => v || '-' },
    { title: '组件', dataIndex: 'component_path', ellipsis: true, render: (v: string) => v || '-' },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => <Tag color={statusColor[v] || 'gray'}>{v}</Tag>,
    },
    { title: '控件', dataIndex: 'elements_count', width: 70 },
    {
      title: '采集时间', dataIndex: 'last_crawled_at', width: 170,
      render: (v: string) => v || '-',
    },
  ], []);

  return (
    <div style={{ padding: 16 }}>
      <Card style={{ marginBottom: 16 }}>
        <Space wrap>
          <span>项目</span>
          <Select
            style={{ width: 220 }} value={projectId} placeholder="选择项目"
            onChange={(v) => { setProjectId(v as number); setGlobalProjectId(v as number); }}
            options={projects.map((p) => ({ label: p.name, value: p.id }))}
          />
          <span>环境</span>
          <Select
            style={{ width: 200 }} value={environmentId} placeholder="选择环境"
            onChange={(v) => {
              const id = v as number;
              setEnvironmentId(id);
              if (projectId) localStorage.setItem(`ui_pages.env.${projectId}`, String(id));
            }}
            options={environments.map((e) => ({ label: e.name, value: e.id }))}
          />
          <Button icon={<IconRefresh />} onClick={loadPages}>刷新</Button>
        </Space>
      </Card>

      <Card title="前端仓库" style={{ marginBottom: 16 }}>
        <Form layout="inline" style={{ rowGap: 12 }}>
          <Form.Item label="仓库地址" style={{ width: 360 }}>
            <Input value={repoUrl} onChange={setRepoUrl} placeholder="https://git... 或 git@..." />
          </Form.Item>
          <Form.Item label="分支" style={{ width: 160 }}>
            <Input value={branch} onChange={setBranch} />
          </Form.Item>
          <Form.Item label="认证" style={{ width: 150 }}>
            <Select
              value={authType} onChange={setAuthType}
              options={[{ label: 'HTTPS Token', value: 'https_token' }, { label: 'SSH Key', value: 'ssh_key' }]}
            />
          </Form.Item>
          <Form.Item label="凭据" style={{ width: 220 }}>
            <Input.Password
              value={secret} onChange={setSecret}
              placeholder={binding?.has_secret ? '已保存，留空不修改' : 'token 或私钥'}
            />
          </Form.Item>
          <Form.Item label="源码目录" style={{ width: 180 }}>
            <Input value={sourceRoot} onChange={setSourceRoot} placeholder="如 frontend" />
          </Form.Item>
          <Space>
            <Button type="primary" loading={busy === 'save'} onClick={saveBinding}>保存</Button>
            <Button disabled={!binding} loading={busy === 'test'} onClick={testRepo}>测试连接</Button>
            <Button type="primary" icon={<IconScan />} disabled={!binding} loading={busy === 'scan'} onClick={scan}>扫描路由</Button>
          </Space>
        </Form>
        {binding?.last_error ? (
          <Typography.Text type="error" style={{ display: 'block', marginTop: 8 }}>
            最近同步失败：{binding.last_error}
          </Typography.Text>
        ) : null}
        {binding ? (
          <Descriptions
            style={{ marginTop: 12 }} column={3} size="small"
            data={[
              { label: '最后同步', value: binding.last_sync_at || '-' },
              { label: 'Commit', value: binding.last_commit ? binding.last_commit.slice(0, 10) : '-' },
              { label: '凭据', value: binding.has_secret ? '已保存' : '未保存' },
            ]}
          />
        ) : null}
      </Card>

      <Card
        title={`页面清单（${pages.length}）`}
        extra={(
          <Space>
            <Button disabled={!selected.length} loading={busy === 'capture'} onClick={capture}>采集所选</Button>
            <Button disabled={!projectId} onClick={() => { setImpactResult(null); setImpactOpen(true); }}>变更选跑</Button>
            <Button type="primary" icon={<IconRobot />} disabled={!selected.length} loading={busy === 'generate'} onClick={generate}>
              生成 UI 用例
            </Button>
          </Space>
        )}
      >
        <Table
          rowKey="id" loading={loading} columns={columns as any} data={pages}
          pagination={{ pageSize: 20, showTotal: true }}
          rowSelection={{ selectedRowKeys: selected, onChange: (keys) => setSelected(keys as number[]) }}
          noDataElement={<Empty description="先绑定前端仓库并扫描路由" />}
        />
      </Card>


      <Modal
        title="按变更文件选跑"
        visible={impactOpen}
        onCancel={() => setImpactOpen(false)}
        footer={null}
        style={{ width: 720 }}
      >
        <Typography.Paragraph type="secondary">
          每行一个变更文件，例如 src/pages/Users.tsx；系统按页面组件路径匹配关联用例。
        </Typography.Paragraph>
        <ArcoInput.TextArea
          rows={5}
          value={impactFiles}
          onChange={setImpactFiles}
          placeholder={"src/pages/Users.tsx\nsrc/pages/Reports.tsx"}
        />
        <Space style={{ marginTop: 12 }}>
          <Button
            loading={impactBusy === 'preview'}
            disabled={!impactFiles.trim()}
            onClick={async () => {
              setImpactBusy('preview');
              try {
                const files = impactFiles.split(/\n+/).map((x) => x.trim()).filter(Boolean);
                const { data } = await axios.post('/api/ui-pages/impact/preview', { project_id: projectId, changed_files: files, use_llm: true });
                setImpactResult(data);
              } catch (e: any) {
                Message.error(e?.response?.data?.detail || '预览失败');
              } finally { setImpactBusy(''); }
            }}
          >预览</Button>
          <Button
            type="primary"
            loading={impactBusy === 'run'}
            disabled={!(impactResult?.case_ids?.length || (includeLlm && impactResult?.llm?.case_ids?.length))}
            onClick={async () => {
              setImpactBusy('run');
              try {
                const files = impactFiles.split(/\n+/).map((x) => x.trim()).filter(Boolean);
                const { data } = await axios.post('/api/ui-pages/impact/run', {
                  project_id: projectId, changed_files: files, environment_id: environmentId,
                  include_llm: includeLlm, llm_min_confidence: 0.6,
                });
                Message.success(`已创建批次 #${data.batch_id}，用例 ${data.case_ids.length} 条`);
                setImpactOpen(false);
              } catch (e: any) {
                Message.error(e?.response?.data?.detail || '执行失败');
              } finally { setImpactBusy(''); }
            }}
          >执行</Button>
        </Space>
        {impactResult ? (
          <div style={{ marginTop: 16 }}>
            <Typography.Text>命中页面 {impactResult.pages?.length || 0}，用例 {impactResult.case_ids?.length || 0}</Typography.Text>
            <Table
              rowKey="page_id"
              size="small"
              style={{ marginTop: 8 }}
              pagination={false}
              data={impactResult.pages || []}
              columns={[
                { title: '路由', dataIndex: 'route' },
                { title: '页面', dataIndex: 'name' },
                { title: '组件', dataIndex: 'component_path' },
                { title: '命中文件', render: (_: any, r: any) => (r.matched_files || []).join(', ') },
              ]}
            />
            {impactResult.unmatched?.length ? (
              <Typography.Text type="warning" style={{ display: 'block', marginTop: 8 }}>
                未匹配文件：{impactResult.unmatched.join(', ')}
              </Typography.Text>
            ) : null}
            {(impactResult.llm?.pages || []).length ? (
              <div style={{ marginTop: 12 }}>
                <Space style={{ marginBottom: 6 }}>
                  <Checkbox checked={includeLlm} onChange={setIncludeLlm}>包含 LLM 建议</Checkbox>
                  <Tag color="purple">LLM</Tag>
                </Space>
                <Table
                  rowKey="page_id" size="small" pagination={false}
                  data={impactResult.llm.pages}
                  columns={[
                    { title: '路由', dataIndex: 'route' },
                    { title: '页面', dataIndex: 'name' },
                    { title: '置信度', render: (_: any, r: any) => `${Math.round((r.confidence || 0) * 100)}%` },
                    { title: '理由', dataIndex: 'reason' },
                  ]}
                />
              </div>
            ) : null}
          </div>
        ) : null}
      </Modal>

      <Modal
        title="生成 UI 用例预览" visible={genOpen} onCancel={() => setGenOpen(false)}
        onOk={importCases} okText="导入所选" confirmLoading={busy === 'import'}
        style={{ width: 900 }}
      >
        {genWarnings.length ? (
          <Typography.Text type="warning" style={{ display: 'block', marginBottom: 8 }}>
            {genWarnings.slice(0, 3).join('；')}
          </Typography.Text>
        ) : null}
        <Table
          rowKey="gen_case_id" data={genCases} pagination={false} size="small"
          rowSelection={{ selectedRowKeys: genSelected, onChange: (keys) => setGenSelected(keys as string[]) }}
          columns={[
            { title: '用例', dataIndex: 'title' },
            { title: '步骤', dataIndex: 'test_steps', ellipsis: true },
            { title: '预期', dataIndex: 'expected_result', ellipsis: true },
            { title: '结构化步骤', width: 100, render: (_: any, r: GenCase) => (r.structured_steps || []).length },
          ]}
          noDataElement={<Empty description="没有通过校验的用例" />}
        />
      </Modal>
    </div>
  );
}
