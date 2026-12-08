import React from 'react';
import { Tabs } from '@arco-design/web-react';
import { useHistory, useLocation } from 'react-router-dom';

// 071：AI 生成 + 生成历史合并为菜单一个入口，页内 Tabs 切换
const TABS = [
  { key: 'gen', path: '/gen', title: 'AI 生成' },
  { key: 'history', path: '/gen-history', title: '生成历史' },
  { key: 'ui-pages', path: '/gen/ui-pages', title: '从页面生成' },
];

const GenTabs: React.FC = () => {
  const history = useHistory();
  const location = useLocation();
  const active = location.pathname.startsWith('/gen-history')
    ? 'history'
    : (location.pathname.startsWith('/gen/ui-pages') || location.pathname === '/ui_pages') ? 'ui-pages' : 'gen';
  return (
    <div style={{ padding: '12px 16px 0' }}>
      <Tabs type="rounded" activeTab={active} onChange={(key) => {
        const tab = TABS.find((t) => t.key === key);
        if (tab) history.push(tab.path + location.search);
      }}>
        {TABS.map((t) => <Tabs.TabPane key={t.key} title={t.title} />)}
      </Tabs>
    </div>
  );
};

export default GenTabs;
