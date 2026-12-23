import auth, { AuthParams, UserPermission } from '@/utils/authentication';
import { useMemo } from 'react';

export type IRoute = AuthParams & {
  name: string;
  key: string;
  breadcrumb?: boolean;
  children?: IRoute[];
  ignore?: boolean;
  exact?: boolean;
  component?: React.ComponentType<any> & { preload(): Promise<void> };
  path?: string;
};

export const routes: IRoute[] = [
  {
    name: 'menu.harness',
    key: 'harness',
    path: '/harness',
  },
  {
    name: '初始化',
    key: 'setup',
    path: '/setup',
    ignore: true,
  },
  {
    name: 'menu.workspace',
    key: 'workspace',
    children: [
      { name: 'menu.dashboard', key: 'dashboard' },
      { name: 'menu.my_tasks', key: 'my_tasks' },
    ],
  },
  {
    name: 'menu.test_assets',
    key: 'test-assets',
    children: [
      { name: 'menu.testcases', key: 'testcases/functional' },
      { name: 'menu.api_test', key: 'api_test/overview' },
      { name: 'menu.recordings', key: 'recordings' },
      { name: 'menu.test_data', key: 'test_data'},
      { name: 'menu.elements', key: 'elements' },
    ],
  },
  {
    name: 'menu.execution',
    key: 'execution',
    children: [
      { name: 'menu.execution_center', key: 'execution_center' },
          { name: 'menu.debugger', key: 'debugger' },
      { name: 'menu.plans', key: 'plans' },
      { name: 'menu.reports', key: 'reports' },
      { name: 'menu.agents', key: 'agents' },
      { name: 'menu.agent_runs', key: 'agent-runs', exact: true },
    ],
  },
  {
    name: 'menu.ai',
    key: 'ai',
    children: [
      { name: 'menu.agent_workspace', key: 'agent_workspace', exact: true },
      { name: 'menu.gen', key: 'gen', exact: true },
      { name: 'menu.chat', key: 'chat' },
    ],
  },
  {
    name: 'menu.system',
    key: 'system',
    children: [
      { name: 'menu.projects', key: 'projects' },
      { name: 'menu.agent_definitions', key: 'agent_definitions' },
      {
        name: 'menu.settings',
        key: 'settings',
        requiredPermissions: [{ resource: 'menu.settings', actions: ['admin'] }],
      },
      {
        name: 'menu.webhooks',
        key: 'webhooks',
        requiredPermissions: [{ resource: 'menu.webhooks', actions: ['admin'] }],
      },
      {
        name: 'menu.audit_logs',
        key: 'audit-logs',
        requiredPermissions: [{ resource: 'menu.audit_logs', actions: ['admin'] }],
      },
    ],
  },
  // 071：以下页面从菜单移除，仅保留旧 URL 直达（页内 Tabs 切换）
  {
    name: '菜单-测试用例UI',
    key: 'testcases/ui',
    path: '/testcases/ui',
    ignore: true,
  },
  {
    name: '菜单-用例套件',
    key: 'testcases/suites',
    path: '/testcases/suites',
    ignore: true,
  },
  {
    name: '菜单-接口定义',
    key: 'api_test/definitions',
    path: '/api_test/definitions',
    ignore: true,
  },
  {
    name: '菜单-接口用例',
    key: 'api_test/cases',
    path: '/api_test/cases',
    ignore: true,
  },
  {
    name: '菜单-接口场景',
    key: 'api_test/scenarios',
    path: '/api_test/scenarios',
    ignore: true,
  },
  {
    name: '菜单-生成历史',
    key: 'gen-history',
    path: '/gen-history',
    ignore: true,
  },
  {
    name: '从页面生成',
    key: 'gen/ui-pages',
    path: '/gen/ui-pages',
    ignore: true,
  },
  {
    name: '菜单-UI页面与用例',
    key: 'ui_pages',
    path: '/ui_pages',
    ignore: true,
  },
  {
    name: '菜单-质量治理',
    key: 'quality',
    path: '/quality',
    ignore: true,
  },
  {
    name: '菜单-视觉基线',
    key: 'visual',
    path: '/visual',
    ignore: true,
  },
  {
    name: '菜单-影响域选跑',
    key: 'impact',
    path: '/impact',
    ignore: true,
  },
  {
    name: '分析详情',
    key: 'gen-history-detail',
    path: '/gen-history-detail/:id',
    ignore: true,
  },
  {
    name: '运行调试',
    key: 'run-debug',
    path: '/run-debug/:runId',
    ignore: true,
  },
  {
    name: '调试运行',
    key: 'run-debug',
    path: '/run-debug',
    ignore: true,
  },
  {
    name: '测试用例重定向',
    key: 'testcases-redirect',
    path: '/testcases',
    ignore: true,
  },
  {
    name: '接口用例编辑',
    key: 'api_test/cases/edit',
    path: '/api_test/cases/:id/edit',
    ignore: true,
  },
  {
    name: '接口测试重定向',
    key: 'api_test-redirect',
    // 031（US11）：必须 exact —— 否则 `/api_test` 前缀会抢匹配 `/api_test/overview`，
    // 概览页自 44f7b1f 起实际不可达（菜单也不显示）。exact 后仅裸 /api_test 走重定向。
    path: '/api_test',
    exact: true,
    ignore: true,
  },
  {
    name: '客户端详情',
    key: 'agent-detail',
    path: '/agents/:id',
    ignore: true,
  },
  {
    name: 'Agent 运行详情',
    key: 'agent-run-detail',
    path: '/agent-runs/:runId',
    ignore: true,
  },
];

export const getName = (path: string, routeList: IRoute[]): string | undefined => {
  for (const item of routeList) {
    const itemPath = `/${item.key}`;
    if (path === itemPath) {
      return item.name;
    } else if (item.children) {
      const childName = getName(path, item.children);
      if (childName) {
        return childName;
      }
    }
  }
  return undefined;
};

export const generatePermission = (role: string): UserPermission => {
  const actions = role === 'admin' ? ['*'] : ['read'];
  const result: UserPermission = {};
  routes.forEach((item) => {
    if (item.children) {
      item.children.forEach((child) => {
        result[child.name] = actions;
      });
    } else {
      result[item.name] = actions;
    }
  });
  return result;
};

const useRoute = (userPermission: UserPermission): [IRoute[], string] => {
  const filterRoute = (sourceRoutes: IRoute[], arr: IRoute[] = []): IRoute[] => {
    if (!sourceRoutes.length) {
      return [];
    }
    for (const route of sourceRoutes) {
      const { requiredPermissions, oneOfPerm } = route;
      let visible = true;
      if (requiredPermissions) {
        visible = auth({ requiredPermissions, oneOfPerm }, userPermission);
      }
      if (!visible) {
        continue;
      }
      if (route.children && route.children.length) {
        const newChildren: IRoute[] = [];
        const newRoute: IRoute = { ...route, children: newChildren };
        filterRoute(route.children, newChildren);
        if (newChildren.length) {
          arr.push(newRoute);
        }
      } else {
        arr.push({ ...route });
      }
    }
    return arr;
  };

  // 之前用 useState + useEffect 过滤：userInfo 到达的瞬间存在一拍「角色已生效、
  // 权限路由尚未重算」的竞态 —— 兜底 Redirect（path="*"）会在这一拍把硬加载的
  // admin 专属页（/settings、/audit-logs）误跳仪表盘（2026-10-10 实测定位）。
  // 改为 useMemo 同步派生，消除竞态。
  const permissionRoute = useMemo(
    () => filterRoute(routes),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(userPermission)]
  );

  const defaultRoute = useMemo(() => {
    const first = permissionRoute.find(r => !r.ignore);
    if (first) {
      return first.children?.[0]?.key || first.key;
    }
    return '';
  }, [permissionRoute]);

  return [permissionRoute, defaultRoute];
};

export default useRoute;
