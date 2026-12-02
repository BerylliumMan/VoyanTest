import React from 'react';
import { Tabs } from '@arco-design/web-react';
import { useHistory, useLocation } from 'react-router-dom';

// 071：接口测试四页合并为菜单一个入口，页内 Tabs 切换
const TABS = [
  { key: 'overview', path: '/api_test/overview', title: '概览' },
  { key: 'definitions', path: '/api_test/definitions', title: '接口定义' },
  { key: 'cases', path: '/api_test/cases', title: '接口用例' },
  { key: 'scenarios', path: '/api_test/scenarios', title: '接口场景' },
];

const ApiTestTabs: React.FC = () => {
  const history = useHistory();
  const location = useLocation();
  const active = TABS.find((t) => location.pathname.startsWith(t.path))?.key || 'overview';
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

export default ApiTestTabs;
