import React, { lazy } from 'react';
import { Redirect, Route, Switch } from 'react-router-dom';
import './theme.less';
import HarnessShell from './shell/HarnessShell';
import HomeOverview from './home/HomeOverview';
import AssetsPage from './assets';
import ExecutionPage from './execution';
import ReportsPage from './reports';
import SettingsPage from './settings';

const LegacyHarness = lazy(() => import('./index'));

/**
 * 098 Harness 原生工作台。
 *
 * 路由：
 * - /harness              首页（总览 + 任务工作台 + 洞察）
 * - /harness/assets       用例资产（用例/套件/变更记录）
 * - /harness/execution    执行中心（用例/计划轮次/批次）
 * - /harness/reports      执行报告（列表/详情/分析/分享）
 * - /harness/settings     设置（AI/Profile/系统检查/资源/权限）
 * - /harness/legacy       旧工作台（隐藏入口，保留路由以兼容深链）
 */
export default function HarnessApp() {
  return (
    <Switch>
      <Route exact path="/harness/legacy" component={LegacyHarness} />
      <Route
        path="/harness"
        render={() => (
          <HarnessShell>
              <Switch>
                <Route exact path="/harness" component={HomeOverview} />
                <Route exact path="/harness/assets" component={AssetsPage} />
                <Route exact path="/harness/execution" component={ExecutionPage} />
                <Route exact path="/harness/reports" component={ReportsPage} />
                <Route exact path="/harness/settings" component={SettingsPage} />
                <Route path="/harness/*" render={() => <Redirect to="/harness" />} />
              </Switch>
          </HarnessShell>
        )}
      />
    </Switch>
  );
}
