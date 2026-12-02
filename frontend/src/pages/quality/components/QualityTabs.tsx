import React from 'react';
import { Tabs } from '@arco-design/web-react';
import { useHistory, useLocation } from 'react-router-dom';

// 071：质量治理/视觉基线/影响域选跑合并为菜单一个入口，页内 Tabs 切换
const TABS = [
  { key: 'quality', path: '/quality', title: '质量治理' },
  { key: 'visual', path: '/visual', title: '视觉基线' },
  { key: 'impact', path: '/impact', title: '影响域选跑' },
];

const QualityTabs: React.FC = () => {
  const history = useHistory();
  const location = useLocation();
  const active = TABS.find((t) => t.path !== '/quality' && location.pathname.startsWith(t.path))?.key || 'quality';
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

export default QualityTabs;
