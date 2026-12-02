import React, { useCallback, useEffect, useState } from 'react';
import {
  Button, Card, Empty, Image, InputNumber, Message, Popconfirm, Select, Space, Table, Tag,
} from '@arco-design/web-react';
import { IconDelete, IconRefresh } from '@arco-design/web-react/icon';
import axios from 'axios';
import { apiGet } from '@/utils/apiRequest';
import { useGlobalProject } from '@/utils/globalProject';
import QualityTabs from '../quality/components/QualityTabs';

interface Project { id: number; name: string }
interface Baseline {
  id: number; case_id: number; case_name: string; project_id: number;
  image_url: string; width?: number | null; height?: number | null; created_at?: string;
}

export default function VisualBaselines() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const [projectId, setProjectId] = useState<number | undefined>(() => {
    if (globalProjectId) return globalProjectId;
    const saved = Number(localStorage.getItem('visual.projectId') || 0);
    return saved || undefined;
  });
  const [items, setItems] = useState<Baseline[]>([]);
  const [loading, setLoading] = useState(false);
  const [threshold, setThreshold] = useState<number | undefined>();

  useEffect(() => {
    if (globalProjectId) setProjectId(globalProjectId);
  }, [globalProjectId]);

  useEffect(() => {
    apiGet<Project[]>('/api/projects/').then((list) => {
      setProjects(list || []);
      setProjectId((cur) => cur || list?.[0]?.id);
    }).catch(() => Message.error('加载项目失败'));
  }, []);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await apiGet<{ items: Baseline[] }>('/api/visual/baselines', { project_id: projectId });
      setItems(res.items || []);
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '加载视觉基线失败');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { load(); }, [load]);

  const remove = async (id: number) => {
    try {
      await axios.delete(`/api/visual/baselines/${id}`);
      Message.success('已删除基线');
      load();
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '删除失败');
    }
  };

  const saveThreshold = async () => {
    if (!projectId) return;
    try {
      await axios.put(`/api/visual/projects/${projectId}/threshold`, { threshold: threshold ?? null });
      Message.success(threshold ? `阈值已设为 ${(threshold * 100).toFixed(2)}%` : '已恢复全局阈值');
    } catch (e: any) {
      Message.error(e?.response?.data?.detail || '保存失败');
    }
  };

  return (
    <Card>
      <QualityTabs />
      <Space wrap style={{ marginBottom: 16 }}>
        <Select
          style={{ width: 220 }}
          placeholder="选择项目"
          value={projectId}
          onChange={(v) => { setProjectId(v); setGlobalProjectId(v); localStorage.setItem('visual.projectId', String(v)); }}
        >
          {projects.map((p) => <Select.Option key={p.id} value={p.id}>{p.name}</Select.Option>)}
        </Select>
        <Button icon={<IconRefresh />} onClick={load}>刷新</Button>
        <span style={{ color: 'var(--color-text-3)' }}>项目阈值</span>
        <InputNumber
          style={{ width: 130 }}
          min={0.0001}
          max={1}
          step={0.01}
          placeholder="留空=全局 2%"
          value={threshold}
          onChange={(v) => setThreshold(typeof v === 'number' ? v : undefined)}
        />
        <Button onClick={saveThreshold}>保存阈值</Button>
      </Space>
      <Table
        loading={loading}
        data={items}
        rowKey="id"
        pagination={false}
        noDataElement={<Empty description="暂无视觉基线；在报告里对通过的 run 点击「设为视觉基线」" />}
        columns={[
          { title: '用例', dataIndex: 'case_name', width: 260 },
          {
            title: '基线图', dataIndex: 'image_url', width: 140,
            render: (url: string) => <Image src={url} width={96} height={54} style={{ objectFit: 'cover' }} />,
          },
          {
            title: '尺寸', width: 130,
            render: (_: unknown, row: Baseline) => row.width && row.height ? `${row.width}×${row.height}` : '-',
          },
          {
            title: '创建时间', dataIndex: 'created_at', width: 200,
            render: (v: string) => v ? new Date(v).toLocaleString() : '-',
          },
          {
            title: '操作', width: 110,
            render: (_: unknown, row: Baseline) => (
              <Popconfirm title="删除该基线？" onOk={() => remove(row.id)}>
                <Button size="mini" status="danger" icon={<IconDelete />}>删除</Button>
              </Popconfirm>
            ),
          },
        ]}
      />
      <div style={{ marginTop: 12 }}>
        <Tag color="arcoblue">阈值语义</Tag>
        <span style={{ marginLeft: 8, color: 'var(--color-text-3)' }}>
          差异像素占比 ≤ 阈值视为通过；仅提示，不改变用例状态。
        </span>
      </div>
    </Card>
  );
}
