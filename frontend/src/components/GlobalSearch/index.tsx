import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Empty, Input, List, Modal, Spin, Tag } from '@arco-design/web-react';
import { IconSearch } from '@arco-design/web-react/icon';
import { useHistory } from 'react-router-dom';
import axios from 'axios';

export const OPEN_GLOBAL_SEARCH = 'open-global-search';

interface SearchItem {
  id: number;
  title: string;
  subtitle?: string;
  project_id?: number;
  extra?: string;
}
interface SearchGroup { type: string; label: string; items: SearchItem[] }

const TYPE_COLOR: Record<string, string> = {
  case: 'blue', plan: 'green', batch: 'orange', api_definition: 'purple', ui_page: 'cyan',
};

function linkOf(type: string, item: SearchItem): string {
  switch (type) {
    case 'plan':
      return `/plans?plan_id=${item.id}`;
    case 'batch':
      return `/reports?batch_id=${item.id}`;
    case 'api_definition':
      return `/api_test/definitions${item.project_id ? `?projectId=${item.project_id}` : ''}`;
    case 'ui_page':
      return `/ui_pages${item.project_id ? `?projectId=${item.project_id}` : ''}`;
    default:
      return `/testcases/functional${item.project_id ? `?projectId=${item.project_id}` : ''}`;
  }
}

export default function GlobalSearch() {
  const history = useHistory();
  const [visible, setVisible] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [groups, setGroups] = useState<SearchGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<any>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setVisible(true);
      }
    };
    const onOpen = () => setVisible(true);
    window.addEventListener('keydown', onKey);
    window.addEventListener(OPEN_GLOBAL_SEARCH, onOpen);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener(OPEN_GLOBAL_SEARCH, onOpen);
    };
  }, []);

  useEffect(() => {
    if (!visible) return undefined;
    const q = keyword.trim();
    if (!q) { setGroups([]); return undefined; }
    setLoading(true);
    const timer = window.setTimeout(() => {
      axios.get('/api/search', { params: { q, limit: 5 } })
        .then((res) => setGroups(res.data?.groups || []))
        .catch(() => setGroups([]))
        .finally(() => setLoading(false));
    }, 250);
    return () => { window.clearTimeout(timer); setLoading(false); };
  }, [keyword, visible]);

  const total = useMemo(() => groups.reduce((n, g) => n + g.items.length, 0), [groups]);

  const open = (type: string, item: SearchItem) => {
    setVisible(false);
    history.push(linkOf(type, item));
  };

  return (
    <Modal
      visible={visible}
      footer={null}
      title={null}
      style={{ top: 80 }}
      onCancel={() => setVisible(false)}
      afterOpen={() => inputRef.current?.focus?.()}
      autoFocus={false}
    >
      <Input
        ref={inputRef}
        size="large"
        allowClear
        prefix={<IconSearch />}
        placeholder="搜索用例、计划、批次、接口定义、UI 页面…"
        value={keyword}
        onChange={setKeyword}
        style={{ marginBottom: 12 }}
      />
      <Spin loading={loading} style={{ display: 'block', maxHeight: 420, overflow: 'auto' }}>
        {!keyword.trim() ? (
          <Empty description="输入关键字开始搜索（Ctrl+K 随时唤起）" />
        ) : total === 0 && !loading ? (
          <Empty description="没有找到匹配内容" />
        ) : (
          groups.map((group) => (
            <div key={group.type} style={{ marginBottom: 8 }}>
              <div style={{ fontSize: 12, color: 'var(--color-text-3)', margin: '4px 0' }}>{group.label}</div>
              <List
                size="small"
                dataSource={group.items}
                render={(item) => (
                  <List.Item style={{ cursor: 'pointer' }} onClick={() => open(group.type, item)}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item.title}</span>
                      <span style={{ marginLeft: 12, flexShrink: 0 }}>
                        {item.subtitle ? <Tag color={TYPE_COLOR[group.type]}>{item.subtitle}</Tag> : null}
                        {item.extra ? <Tag>{item.extra}</Tag> : null}
                      </span>
                    </div>
                  </List.Item>
                )}
              />
            </div>
          ))
        )}
      </Spin>
    </Modal>
  );
}
