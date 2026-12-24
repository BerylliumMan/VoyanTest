import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Input, Spin } from '@arco-design/web-react';
import {
  IconApps, IconCode, IconDashboard, IconFile, IconLayout, IconList, IconSchedule, IconSearch,
  IconSettings, IconThunderbolt,
} from '@arco-design/web-react/icon';
import { searchAll, type SearchGroup } from '../api';
import { useHarness } from './context';
import styles from './shell.module.less';

interface QuickItem {
  label: string;
  sub: string;
  target: string;
  icon: React.ReactNode;
}

const QUICK: QuickItem[] = [
  { label: '工作台', sub: '测试任务 · 协作任务 · 知识库', target: '/harness', icon: <IconDashboard /> },
  { label: '用例资产', sub: '功能 · UI · 套件', target: '/harness/assets', icon: <IconFile /> },
  { label: '执行中心', sub: '执行计划 · 运行现场', target: '/harness/execution', icon: <IconThunderbolt /> },
  { label: '执行报告', sub: '批次报告 · AI 分析 · 分享', target: '/harness/reports', icon: <IconList /> },
  { label: '设置', sub: '模型 · Profile · 执行节点', target: '/harness/settings', icon: <IconSettings /> },
  { label: '高级模式', sub: '打开旧版功能页面', target: '/dashboard', icon: <IconApps /> },
];

const GROUP_ICON: Record<string, React.ReactNode> = {
  case: <IconFile />,
  plan: <IconSchedule />,
  batch: <IconThunderbolt />,
  api_definition: <IconCode />,
  ui_page: <IconLayout />,
};

interface ResultRow {
  key: string;
  type: 'quick' | 'result';
  group?: string;
  groupLabel?: string;
  title: string;
  sub?: string;
  extra?: string;
  target: string;
  icon: React.ReactNode;
}

function targetFor(group: string, item: { id: any; title: string; project_id?: number | null }): string {
  switch (group) {
    case 'case':
      return `/harness/assets?case=${item.id}${item.project_id ? `&project_id=${item.project_id}` : ''}`;
    case 'plan':
      return `/plans?plan_id=${item.id}`;
    case 'batch':
      return `/harness/reports/${item.id}`;
    case 'api_definition':
      return `/api_test?definition_id=${item.id}`;
    case 'ui_page':
      return `/harness/assets?tab=ui${item.project_id ? `&project_id=${item.project_id}` : ''}`;
    default:
      return '/harness/assets';
  }
}

interface Props {
  visible: boolean;
  onClose: () => void;
}

export default function CommandPalette({ visible, onClose }: Props) {
  const { navigate } = useHarness();
  const [q, setQ] = useState('');
  const [groups, setGroups] = useState<SearchGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [active, setActive] = useState(0);
  const [error, setError] = useState('');
  const inputRef = useRef<any>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    if (!visible) return;
    setQ('');
    setGroups([]);
    setError('');
    setActive(0);
    window.setTimeout(() => inputRef.current?.focus?.(), 30);
  }, [visible]);

  useEffect(() => {
    if (!visible) return undefined;
    const keyword = q.trim();
    if (!keyword) {
      setGroups([]);
      setLoading(false);
      setError('');
      return undefined;
    }
    const seq = ++seqRef.current;
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const data = await searchAll(keyword);
        if (seq !== seqRef.current) return;
        setGroups(data.groups || []);
        setError('');
      } catch {
        if (seq !== seqRef.current) return;
        setGroups([]);
        setError('搜索失败，请稍后再试');
      } finally {
        if (seq === seqRef.current) setLoading(false);
      }
    }, 220);
    return () => window.clearTimeout(timer);
  }, [q, visible]);

  const rows: ResultRow[] = useMemo(() => {
    const keyword = q.trim();
    if (!keyword) {
      return QUICK.map((item, i) => ({
        key: `q-${i}`,
        type: 'quick' as const,
        title: item.label,
        sub: item.sub,
        target: item.target,
        icon: item.icon,
      }));
    }
    const out: ResultRow[] = [];
    groups.forEach((g) => {
      (g.items || []).forEach((item, idx) => {
        out.push({
          key: `${g.type}-${item.id}-${idx}`,
          type: 'result',
          group: g.type,
          groupLabel: g.label,
          title: item.title,
          sub: [item.subtitle, item.extra].filter(Boolean).join(' · '),
          target: targetFor(g.type, item),
          icon: GROUP_ICON[g.type] || <IconSearch />,
        });
      });
    });
    return out;
  }, [q, groups]);

  useEffect(() => {
    setActive((cur) => (rows.length ? Math.min(cur, rows.length - 1) : 0));
  }, [rows.length]);

  if (!visible) return null;

  const choose = (row?: ResultRow) => {
    if (!row) return;
    onClose();
    navigate(row.target);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((cur) => (rows.length ? (cur + 1) % rows.length : 0));
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((cur) => (rows.length ? (cur - 1 + rows.length) % rows.length : 0));
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      choose(rows[active]);
    }
  };

  let lastGroup = '';
  const keyword = q.trim();

  return (
    <div className={styles.paletteMask} onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={styles.palette} role="dialog" aria-label="全局命令面板">
        <div className={styles.paletteInputRow}>
          <IconSearch className={styles.paletteSearchIcon} />
          <Input
            ref={inputRef as any}
            className={styles.paletteInput}
            value={q}
            onChange={setQ}
            onKeyDown={onKeyDown}
            placeholder="搜索用例、计划、批次、接口定义、UI 页面，或输入命令…"
            allowClear
          />
          <kbd className={styles.paletteEsc}>ESC</kbd>
        </div>

        <div className={styles.paletteBody}>
          {!keyword && (
            <div className={styles.paletteGroupLabel}>快速前往</div>
          )}
          {loading && (
            <div className={styles.paletteLoading}><Spin size={16} /> 正在搜索…</div>
          )}
          {error && <div className={styles.paletteEmpty}>{error}</div>}
          {rows.map((row, idx) => {
            const showGroup = keyword && row.groupLabel && row.groupLabel !== lastGroup;
            if (showGroup) lastGroup = row.groupLabel || '';
            return (
              <React.Fragment key={row.key}>
                {showGroup && <div className={styles.paletteGroupLabel}>{row.groupLabel}</div>}
                <button
                  type="button"
                  className={`${styles.paletteRow} ${idx === active ? styles.paletteRowActive : ''}`}
                  onMouseMove={() => setActive(idx)}
                  onClick={() => choose(row)}
                >
                  <span className={styles.paletteRowIcon}>{row.icon}</span>
                  <span className={styles.paletteRowMain}>
                    <span className={styles.paletteRowTitle}>{row.title}</span>
                    {row.sub && <span className={styles.paletteRowSub}>{row.sub}</span>}
                  </span>
                  {idx === active && <span className={styles.paletteEnter}>↵</span>}
                </button>
              </React.Fragment>
            );
          })}
          {keyword && !loading && !error && !rows.length && (
            <div className={styles.paletteEmpty}>
              没有找到与「{keyword}」匹配的资产，试试用例名称、计划名或批次号。
            </div>
          )}
        </div>

        <div className={styles.paletteFoot}>
          <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
          <span><kbd>↵</kbd> 打开</span>
          <span><kbd>Esc</kbd> 关闭</span>
          <span className={styles.paletteFootTip}>支持用例 / 计划 / 批次 / 接口定义 / UI 页面</span>
        </div>
      </div>
    </div>
  );
}
