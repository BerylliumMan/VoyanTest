import React from 'react';
import {
  IconNotification,
  IconBug,
  IconDashboard,
  IconBook,
  IconList,
  IconSettings,
  IconFile,
  IconApps,
  IconStorage,
  IconBranch,
  IconRobot,
  IconSafe,
  IconThunderbolt,
  IconHistory,
  IconCamera,
  IconCode,
  IconMessage,
  IconImage,
} from '@arco-design/web-react/icon';
import lazyload from '@/utils/lazyload';
import { IRoute } from '@/routes';
import { isArray } from './utils/is';
import styles from './style/layout.module.less';

export function getIconFromKey(key: string): JSX.Element {
  switch (key) {
    case 'harness':
      return <IconThunderbolt className={styles.icon} />;
    case 'workspace':
      return <IconDashboard className={styles.icon} />;
    case 'execution':
      return <IconList className={styles.icon} />;
      return <IconSafe className={styles.icon} />;
    case 'debugger':
      return <IconBug />;
    case 'execution_center':
      return <IconThunderbolt className={styles.icon} />;
    case 'dashboard':
      return <IconDashboard className={styles.icon} />;
    case 'test-assets':
      return <IconBook className={styles.icon} />;
    case 'test-management':
      return <IconList className={styles.icon} />;
    case 'ai':
      return <IconThunderbolt className={styles.icon} />;
    case 'nodes':
      return <IconRobot className={styles.icon} />;
    case 'system':
      return <IconSettings className={styles.icon} />;
    case 'projects':
      return <IconApps className={styles.icon} />;
    case 'testcases':
      return <IconList className={styles.icon} />;
    case 'testcases/functional':
      return <IconFile className={styles.icon} />;
    case 'testcases/ui':
      return <IconCode className={styles.icon} />;
    case 'testcases/api':
      return <IconThunderbolt className={styles.icon} />;
    case 'testcases/suites':
      return <IconList className={styles.icon} />;
    case 'gen':
      return <IconThunderbolt className={styles.icon} />;
    case 'gen-history':
      return <IconHistory className={styles.icon} />;
    case 'agent_workspace':
      return <IconRobot className={styles.icon} />;
    case 'chat':
      return <IconMessage className={styles.icon} />;
    case 'reports':
      return <IconFile className={styles.icon} />;
    case 'visual':
      return <IconImage className={styles.icon} />;
    case 'plans':
      return <IconList className={styles.icon} />;
    case 'my_tasks':
      return <IconHistory className={styles.icon} />;
    case 'quality':
      return <IconSafe className={styles.icon} />;
    case 'agents':
      return <IconRobot className={styles.icon} />;
    case 'recordings':
      return <IconCamera className={styles.icon} />;
    case 'ui_pages':
      return <IconApps className={styles.icon} />;
    case 'elements':
      return <IconApps />;
    case 'test_data':
      return <IconStorage className={styles.icon} />;
    case 'impact':
      return <IconBranch className={styles.icon} />;
    case 'api_test':
      return <IconThunderbolt className={styles.icon} />;
    case 'api_test/overview':
      return <IconDashboard className={styles.icon} />;
    case 'api_test/definitions':
      return <IconCode className={styles.icon} />;
    case 'api_test/cases':
      return <IconBook className={styles.icon} />;
    case 'api_test/scenarios':
      return <IconList className={styles.icon} />;
    case 'agent_definitions':
      return <IconCode className={styles.icon} />;
    case 'agent-runs':
      return <IconHistory className={styles.icon} />;
    case 'audit-logs':
      return <IconSafe className={styles.icon} />;
    case 'webhooks':
      return <IconNotification className={styles.icon} />;
    case 'settings':
      return <IconSettings className={styles.icon} />;
    default:
      return <div className={styles['icon-empty']} />;
  }
}

export function getFlattenRoutes(routes: IRoute[]): IRoute[] {
  const mod = import.meta.glob('./pages/**/[a-z[]*.tsx');
  const res: IRoute[] = [];
  function travel(_routes: IRoute[]) {
    _routes.forEach((route) => {
      const visibleChildren = (route.children || []).filter(
        (child) => !child.ignore
      );
      if (route.key && (!route.children || !visibleChildren.length)) {
        try {
          const rawLoader = mod[`./pages/${route.key}/index.tsx`] as
            | (() => Promise<{ default?: React.ComponentType<any> } & Record<string, any>>)
            | undefined;
          if (rawLoader) {
            // 显式取出 default：让 Rollup 静态识别页面导出，避免页面 chunk 被摇空
            const loader = () =>
              rawLoader().then((mod) => ({ default: mod.default || mod }));
            route.component = lazyload(
              loader as () => Promise<unknown>
            ) as (React.ComponentType<any> & { preload(): Promise<void> });
            res.push(route);
          }
        } catch (e) {
          console.error(e);
        }
      }

      if (isArray(route.children) && route.children && route.children.length) {
        travel(route.children);
      }
    });
  }
  travel(routes);
  return res;
}
