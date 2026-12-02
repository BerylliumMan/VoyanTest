import React, { useCallback, useEffect, useState } from 'react';
import {
  Button, Card, Checkbox, Empty, Form, Input, Message, Modal, Popconfirm,
  Select, Space, Switch, Table, Tabs, Tag, Typography,
} from '@arco-design/web-react';
import { IconDelete, IconEdit, IconLink, IconPlayArrow, IconPlus, IconRefresh, IconSearch } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';
import QualityTabs from '../quality/components/QualityTabs';

interface Project { id: number; name: string }
interface Environment { id: number; name: string }
interface ImpactArea {
  id: number; project_id: number; name: string; description?: string | null;
  code_patterns: string[]; surface_patterns: string[]; broad: boolean; enabled: boolean;
}
interface GitLabIntegration {
  id: number; project_id: number; name: string; gitlab_project: string;
  branch: string; environment_id?: number | null; enabled: boolean;
  last_commit_sha?: string | null; last_event_at?: string | null;
  webhook_path?: string; webhook_secret?: string;
}
interface ImpactResult {
  areas?: { id: number; name: string }[];
  cases?: { id: number; name: string; case_kind?: string }[];
  case_ids?: number[];
  unmatched?: string[];
  batch_id?: number; message?: string;
}

export default function ImpactPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    if (globalProjectId) return globalProjectId;
    const saved = Number(localStorage.getItem('impact.projectId') || 0);
    return saved || undefined;
  });
  const [environments, setEnvironments] = useState<Environment[]>([]);

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);
  const [areas, setAreas] = useState<ImpactArea[]>([]);
  const [integrations, setIntegrations] = useState<GitLabIntegration[]>([]);
  const [loading, setLoading] = useState(false);

  // 影响域表单
  const [areaModal, setAreaModal] = useState(false);
  const [areaEdit, setAreaEdit] = useState<ImpactArea | null>(null);
  const [areaName, setAreaName] = useState('');
  const [areaDesc, setAreaDesc] = useState('');
  const [areaCode, setAreaCode] = useState('');
  const [areaSurface, setAreaSurface] = useState('');
  const [areaBroad, setAreaBroad] = useState(false);
  const [areaEnabled, setAreaEnabled] = useState(true);

  // GitLab 表单
  const [gitModal, setGitModal] = useState(false);
  const [gitEdit, setGitEdit] = useState<GitLabIntegration | null>(null);
  const [gitName, setGitName] = useState('');
  const [gitProject, setGitProject] = useState('');
  const [gitBranch, setGitBranch] = useState('main');
  const [gitSecret, setGitSecret] = useState('');
  const [gitEnv, setGitEnv] = useState<number | undefined>();
  const [gitEnabled, setGitEnabled] = useState(true);

  // 变更选跑
  const [changedFiles, setChangedFiles] = useState('');
  const [previewResult, setPreviewResult] = useState<ImpactResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    apiGet<Project[]>('/api/projects/').then((list) => {
      setProjects(list || []);
      setProjectId((cur) => cur || list?.[0]?.id);
    }).catch(() => Message.error('加载项目失败'));
  }, []);

  useEffect(() => {
    if (!projectId) return;
    localStorage.setItem('impact.projectId', String(projectId));
    apiGet<Environment[]>(`/api/projects/${projectId}/environments`).then((list) => {
      setEnvironments(list || []);
    }).catch(() => setEnvironments([]));
  }, [projectId]);

  const loadAll = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const [areaRes, gitRes] = await Promise.all([
        apiGet<{ items: ImpactArea[] }>(`/api/projects/${projectId}/impact-areas`),
        apiGet<{ items: GitLabIntegration[] }>(`/api/projects/${projectId}/gitlab-integrations`),
      ]);
      setAreas(areaRes?.items || []);
      setIntegrations(gitRes?.items || []);
    } catch (e) {
      Message.error('加载配置失败');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { loadAll(); }, [loadAll]);

  const envName = (id?: number | null) =>
    environments.find((e) => e.id === id)?.name || '全部环境';

  const openAreaForm = (area?: ImpactArea) => {
    setAreaEdit(area || null);
    setAreaName(area?.name || '');
    setAreaDesc(area?.description || '');
    setAreaCode((area?.code_patterns || []).join('\n'));
    setAreaSurface((area?.surface_patterns || []).join('\n'));
    setAreaBroad(area?.broad || false);
    setAreaEnabled(area?.enabled ?? true);
    setAreaModal(true);
  };

  const saveArea = async () => {
    if (!areaName.trim()) { Message.warning('请填写影响域名称'); return; }
    const code = areaCode.split('\n').map((s) => s.trim()).filter(Boolean);
    const surface = areaSurface.split('\n').map((s) => s.trim()).filter(Boolean);
    if (!code.length) { Message.warning('请至少填写一个代码路径模式'); return; }
    const payload = {
      name: areaName.trim(), description: areaDesc || null,
      code_patterns: code, surface_patterns: surface,
      broad: areaBroad, enabled: areaEnabled,
    };
    try {
      if (areaEdit) {
        await axios.patch(`/api/impact-areas/${areaEdit.id}`, payload);
      } else {
        await axios.post(`/api/projects/${projectId}/impact-areas`, { project_id: projectId, ...payload });
      }
      Message.success('影响域已保存');
      setAreaModal(false);
      loadAll();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  const openGitForm = (row?: GitLabIntegration) => {
    setGitEdit(row || null);
    setGitName(row?.name || '');
    setGitProject(row?.gitlab_project || '');
    setGitBranch(row?.branch || 'main');
    setGitSecret('');
    setGitEnv(row?.environment_id ?? undefined);
    setGitEnabled(row?.enabled ?? true);
    setGitModal(true);
  };

  const saveGit = async () => {
    if (!gitProject.trim()) { Message.warning('请填写 GitLab 项目（如 group/repo）'); return; }
    const payload: Record<string, unknown> = {
      name: gitName.trim() || gitProject.trim(),
      gitlab_project: gitProject.trim(),
      branch: gitBranch.trim() || 'main',
      environment_id: gitEnv ?? null,
      enabled: gitEnabled,
    };
    if (gitSecret.trim()) payload.webhook_secret = gitSecret.trim();
    try {
      if (gitEdit) {
        await axios.patch(`/api/gitlab-integrations/${gitEdit.id}`, payload);
      } else {
        const res = await axios.post(`/api/projects/${projectId}/gitlab-integrations`, {
          project_id: projectId, ...payload,
        });
        const created = res?.data || {};
        if (created.webhook_secret) {
          Modal.info({
            title: 'Webhook 已创建',
            content: (
              <div style={{ wordBreak: 'break-all' }}>
                <p><b>URL：</b>{window.location.origin}{created.webhook_path}</p>
                <p><b>Secret Token：</b><code>{created.webhook_secret}</code></p>
                <p style={{ color: 'var(--color-text-3)', fontSize: 12 }}>
                  请在 GitLab 项目 → Settings → Webhooks 中添加以上 URL，Secret Token 填入 X-Gitlab-Token。
                </p>
              </div>
            ),
          });
        }
      }
      Message.success('GitLab 集成已保存');
      setGitModal(false);
      loadAll();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  const copyText = (text: string, label: string) => {
    navigator.clipboard?.writeText(text).then(() => Message.success(`${label}已复制`))
      .catch(() => Message.warning('复制失败，请手动复制'));
  };

  const previewImpact = async () => {
    if (!projectId) return;
    const files = changedFiles.split('\n').map((s) => s.trim()).filter(Boolean);
    if (!files.length) { Message.warning('请输入变更文件'); return; }
    setPreviewing(true);
    try {
      const res = await axios.post('/api/impact/preview', { project_id: projectId, changed_files: files });
      setPreviewResult(res?.data || {});
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '预览失败');
    } finally {
      setPreviewing(false);
    }
  };

  const runImpact = async () => {
    if (!projectId) return;
    const files = changedFiles.split('\n').map((s) => s.trim()).filter(Boolean);
    if (!files.length) { Message.warning('请输入变更文件'); return; }
    setRunning(true);
    try {
      const res = await axios.post('/api/impact/run', { project_id: projectId, changed_files: files });
      const data = res?.data || {};
      if (data.batch_id) {
        Message.success(`已创建批次 #${data.batch_id}`);
        window.open(`/reports?batch_id=${data.batch_id}`, '_self');
      } else {
        Message.info(data.message || '无匹配用例，未创建批次');
      }
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '执行失败');
    } finally {
      setRunning(false);
    }
  };

  const triggerGit = async (row: GitLabIntegration) => {
    Modal.confirm({
      title: `手动触发「${row.name}」`,
      content: '模拟一次 push 事件，按集成配置的变更文件触发选跑（用于测试 webhook 链路）。',
      onOk: async () => {
        try {
          const res = await axios.post(`/api/gitlab-integrations/${row.id}/trigger`, {
            changed_files: ['src/**'],
          });
          const data = res?.data || {};
          if (data.batch_id) {
            Message.success(`已触发批次 #${data.batch_id}`);
          } else {
            Message.info(data.message || data.reason || '已触发');
          }
        } catch (e: any) {
          Message.error(e?.response?.data?.detail || '触发失败');
        }
      },
    });
  };

  const areaColumns = [
    { title: '名称', dataIndex: 'name', width: 140 },
    { title: '代码路径模式', render: (_: any, row: ImpactArea) => (
      <div style={{ fontSize: 12 }}>
        {(row.code_patterns || []).slice(0, 3).map((p) => <div key={p}><code>{p}</code></div>)}
        {(row.code_patterns || []).length > 3 && <Typography.Text type="secondary">+{row.code_patterns.length - 3} 条…</Typography.Text>}
      </div>
    ) },
    { title: '页面/API 模式', render: (_: any, row: ImpactArea) => (
      <div style={{ fontSize: 12 }}>
        {(row.surface_patterns || []).length
          ? (row.surface_patterns || []).slice(0, 3).map((p) => <div key={p}><code>{p}</code></div>)
          : <Typography.Text type="secondary">（匹配全部用例）</Typography.Text>}
        {(row.surface_patterns || []).length > 3 && <Typography.Text type="secondary">+{row.surface_patterns.length - 3} 条…</Typography.Text>}
      </div>
    ) },
    { title: '宽影响', width: 80, render: (_: any, row: ImpactArea) => row.broad ? <Tag color="orange" size="small">宽</Tag> : <Tag size="small">精确</Tag> },
    { title: '启用', width: 80, render: (_: any, row: ImpactArea) => <Tag color={row.enabled ? 'green' : 'gray'} size="small">{row.enabled ? '启用' : '停用'}</Tag> },
    {
      title: '操作', width: 140, render: (_: any, row: ImpactArea) => (
        <Space size="small">
          <Button size="mini" icon={<IconEdit />} onClick={() => openAreaForm(row)}>编辑</Button>
          <Popconfirm title="确认删除该影响域？" onOk={async () => {
            await axios.delete(`/api/impact-areas/${row.id}`);
            Message.success('已删除'); loadAll();
          }}>
            <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const gitColumns = [
    { title: '名称', dataIndex: 'name', width: 120 },
    { title: 'GitLab 项目', dataIndex: 'gitlab_project', ellipsis: true },
    { title: '分支', dataIndex: 'branch', width: 90 },
    { title: '环境', render: (_: any, row: GitLabIntegration) => <Tag size="small">{envName(row.environment_id)}</Tag> },
    { title: '最近 Commit', dataIndex: 'last_commit_sha', width: 110, ellipsis: true, render: (v: string) => v ? <code style={{ fontSize: 11 }}>{v.slice(0, 8)}</code> : '-' },
    { title: '启用', width: 80, render: (_: any, row: GitLabIntegration) => <Tag color={row.enabled ? 'green' : 'gray'} size="small">{row.enabled ? '启用' : '停用'}</Tag> },
    {
      title: '操作', width: 200, render: (_: any, row: GitLabIntegration) => (
        <Space size="small">
          <Button
            size="mini" icon={<IconLink />}
            onClick={() => copyText(`${window.location.origin}${row.webhook_path || `/api/integrations/gitlab/${row.id}/webhook`}`, 'Webhook URL')}
          >Webhook</Button>
          <Button size="mini" icon={<IconPlayArrow />} onClick={() => triggerGit(row)}>触发</Button>
          <Button size="mini" icon={<IconEdit />} onClick={() => openGitForm(row)}>编辑</Button>
          <Popconfirm title="确认删除该集成？" onOk={async () => {
            await axios.delete(`/api/gitlab-integrations/${row.id}`);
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
      <QualityTabs />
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

      <Tabs defaultActiveTab="areas">
        <Tabs.TabPane key="areas" title={`影响域（${areas.length}）`}>
          <div style={{ marginBottom: 8 }}>
            <Button type="primary" size="small" icon={<IconPlus />} onClick={() => openAreaForm()}>新建影响域</Button>
          </div>
          <Table rowKey="id" size="small" loading={loading} columns={areaColumns} data={areas} noDataElement={<Empty description="暂无影响域" />} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            代码路径模式（fnmatch glob，如 <code>src/**/HealthController.java</code>，<code>/</code> 结尾匹配目录前缀）；页面/API 模式匹配用例的 goto URL 或接口 path（<code>:id</code> 视为通配）；留空匹配全部用例。
          </Typography.Text>
        </Tabs.TabPane>

        <Tabs.TabPane key="gitlab" title={`GitLab 集成（${integrations.length}）`}>
          <div style={{ marginBottom: 8 }}>
            <Button type="primary" size="small" icon={<IconPlus />} onClick={() => openGitForm()}>新建集成</Button>
          </div>
          <Table rowKey="id" size="small" loading={loading} columns={gitColumns} data={integrations} noDataElement={<Empty description="暂无集成" />} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            push 事件命中影响域后自动创建选跑批次；「Webhook」按钮复制完整 URL，「触发」模拟一次变更推送。
          </Typography.Text>
        </Tabs.TabPane>

        <Tabs.TabPane key="run" title="变更选跑">
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            每行一个变更文件，按影响域匹配后只执行受影响用例。
          </Typography.Paragraph>
          <Input.TextArea
            style={{ marginBottom: 8 }} rows={4}
            value={changedFiles} onChange={setChangedFiles}
            placeholder={'src/pages/Users.tsx\nsrc/**/HealthController.java'}
          />
          <Space style={{ marginBottom: 12 }}>
            <Button type="primary" size="small" icon={<IconSearch />} loading={previewing} onClick={previewImpact}>预览影响</Button>
            <Button type="primary" status="success" size="small" icon={<IconPlayArrow />} loading={running} onClick={runImpact}>执行选跑</Button>
          </Space>
          {previewResult ? (
            <Card size="small" title={`命中 ${previewResult.cases?.length ?? previewResult.case_ids?.length ?? 0} 条用例`}>
              {previewResult.unmatched?.length ? (
                <div style={{ marginBottom: 8 }}>
                  <Typography.Text type="warning">未匹配文件：</Typography.Text>
                  {previewResult.unmatched.map((f) => <Tag key={f} color="orange" size="small" style={{ margin: 2 }}>{f}</Tag>)}
                </div>
              ) : null}
              {previewResult.cases?.length ? (
                <div>
                  <Typography.Text type="secondary">命中的用例：</Typography.Text>
                  {previewResult.cases.map((c) => (
                    <Tag key={c.id} size="small" style={{ margin: 2 }}>
                      #{c.id} {c.name}{c.case_kind ? ` · ${c.case_kind}` : ''}
                    </Tag>
                  ))}
                </div>
              ) : previewResult.case_ids?.length ? (
                <div>
                  <Typography.Text type="secondary">用例 ID：</Typography.Text>
                  {previewResult.case_ids.map((id) => <Tag key={id} size="small" style={{ margin: 2 }}>#{id}</Tag>)}
                </div>
              ) : null}
            </Card>
          ) : null}
        </Tabs.TabPane>
      </Tabs>

      {/* 影响域表单 */}
      <Modal
        title={areaEdit ? `编辑影响域：${areaEdit.name}` : '新建影响域'}
        visible={areaModal}
        onCancel={() => setAreaModal(false)}
        onOk={saveArea}
        style={{ width: 520 }}
        unmountOnExit
      >
        <Form layout="vertical">
          <Form.Item label="名称" required>
            <Input value={areaName} onChange={setAreaName} placeholder="如 健康接口模块" maxLength={200} />
          </Form.Item>
          <Form.Item label="代码路径模式（每行一个）" required>
            <Input.TextArea value={areaCode} onChange={setAreaCode} rows={3} placeholder={'src/**/HealthController.java\nsrc/api/'} />
          </Form.Item>
          <Form.Item label="页面/API 路径模式（每行一个，留空匹配全部）">
            <Input.TextArea value={areaSurface} onChange={setAreaSurface} rows={3} placeholder={'/health\n/users/:id'} />
          </Form.Item>
          <Form.Item label="宽影响（命中即跑该域全部用例）">
            <Switch checked={areaBroad} onChange={setAreaBroad} />
          </Form.Item>
          <Form.Item label="说明">
            <Input value={areaDesc} onChange={setAreaDesc} placeholder="影响域说明" />
          </Form.Item>
          <Form.Item label="启用">
            <Switch checked={areaEnabled} onChange={setAreaEnabled} />
          </Form.Item>
        </Form>
      </Modal>

      {/* GitLab 集成表单 */}
      <Modal
        title={gitEdit ? `编辑集成：${gitEdit.name}` : '新建 GitLab 集成'}
        visible={gitModal}
        onCancel={() => setGitModal(false)}
        onOk={saveGit}
        unmountOnExit
      >
        <Form layout="vertical">
          <Form.Item label="名称">
            <Input value={gitName} onChange={setGitName} placeholder="留空默认使用项目名" />
          </Form.Item>
          <Form.Item label="GitLab 项目" required>
            <Input value={gitProject} onChange={setGitProject} placeholder="group/repo" />
          </Form.Item>
          <Form.Item label="分支">
            <Input value={gitBranch} onChange={setGitBranch} placeholder="main" />
          </Form.Item>
          <Form.Item label="Webhook Secret（留空自动生成）">
            <Input value={gitSecret} onChange={setGitSecret} placeholder="创建时自动生成" />
          </Form.Item>
          <Form.Item label="绑定环境">
            <Select
              allowClear value={gitEnv} onChange={(v) => setGitEnv(v as number | undefined)}
              placeholder="选择环境（触发批次使用）"
            >
              {environments.map((e) => <Select.Option key={e.id} value={e.id}>{e.name}</Select.Option>)}
            </Select>
          </Form.Item>
          <Form.Item label="启用">
            <Switch checked={gitEnabled} onChange={setGitEnabled} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
