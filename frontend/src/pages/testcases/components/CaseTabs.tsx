import React from 'react';
import { Tabs } from '@arco-design/web-react';
import { useHistory, useLocation } from 'react-router-dom';

// 071：测试用例（功能/UI/套件）三页合并为菜单一个入口，页内 Tabs 切换
const TABS = [
  { key: 'functional', path: '/testcases/functional', title: '功能用例' },
  { key: 'ui', path: '/testcases/ui', title: 'UI 用例' },
  { key: 'suites', path: '/testcases/suites', title: '用例套件' },
];

const CaseTabs: React.FC = () => {
  const history = useHistory();
  const location = useLocation();
  const active = TABS.find((t) => location.pathname.startsWith(t.path))?.key || 'functional';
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

export default CaseTabs;
