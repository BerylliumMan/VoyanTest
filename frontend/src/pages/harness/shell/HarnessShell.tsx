import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Dropdown, Menu, Message, Select, Tooltip } from '@arco-design/web-react';
import {
  IconApps, IconArrowRight, IconCheckCircleFill, IconClose, IconDashboard, IconExclamationCircleFill,
  IconFile, IconList, IconPoweroff, IconRefresh, IconRobot, IconSearch, IconSettings, IconThunderbolt, IconUser,
} from '@arco-design/web-react/icon';
import { useHistory, useLocation } from 'react-router-dom';
import { useGlobalProject } from '@/utils/globalProject';
import {
  apiPost, errorMessage, fetchMe, fetchOverview, fetchProjects, HARNESS_ROUTES,
  type OverviewData, type ProjectItem, type UserInfo,
} from '../api';
import { HarnessContext, type HarnessContextValue } from './context';
import CommandPalette from './CommandPalette';
import styles from './shell.module.less';

interface NavItem {
  key: string;
  label: string;
  path: string;
  icon: React.ReactNode;
  match: (pathname: string) => boolean;
}

const NAV: NavItem[] = [
  { key: 'home', label: '工作台', path: HARNESS_ROUTES.home, icon: <IconDashboard />, match: (p) => p === '/harness' || p === '/harness/' },
  { key: 'assets', label: '用例资产', path: HARNESS_ROUTES.assets, icon: <IconFile />, match: (p) => p.startsWith('/harness/assets') },
  { key: 'execution', label: '执行中心', path: HARNESS_ROUTES.execution, icon: <IconThunderbolt />, match: (p) => p.startsWith('/harness/execution') },
  { key: 'reports', label: '执行报告', path: HARNESS_ROUTES.reports, icon: <IconList />, match: (p) => p.startsWith('/harness/reports') },
  { key: 'settings', label: '设置', path: HARNESS_ROUTES.settings, icon: <IconSettings />, match: (p) => p.startsWith('/harness/settings') },
];

function crumbFor(pathname: string): string {
  if (pathname.startsWith('/harness/assets')) return '用例资产';
  if (pathname.startsWith('/harness/execution')) return '执行中心';
  if (pathname.startsWith('/harness/reports/')) return '批次报告';
  if (pathname.startsWith('/harness/reports')) return '执行报告';
  if (pathname.startsWith('/harness/settings')) return '设置';
  return '工作台';
}

export default function HarnessShell({ children }: { children: React.ReactNode }) {
  const history = useHistory();
  const location = useLocation();
  const [globalProjectId, setGlobalProjectId] = useGlobalProject();
  const projectId = globalProjectId ? Number(globalProjectId) : null;

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [user, setUser] = useState<UserInfo | null>(null);
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [health, setHealth] = useState<'ok' | 'down' | 'unknown'>('unknown');
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const seqRef = useRef(0);

  const refreshOverview = useCallback(() => {
    const seq = ++seqRef.current;
    setRefreshing(true);
    fetchOverview(projectId)
      .then((data) => {
        if (seq !== seqRef.current) return;
        setOverview(data);
        setHealth('ok');
      })
      .catch(() => {
        if (seq !== seqRef.current) return;
        setHealth('down');
      })
      .finally(() => {
        if (seq === seqRef.current) setRefreshing(false);
      });
  }, [projectId]);

  /* 基础信息 */
  useEffect(() => {
    fetchProjects()
      .then((list) => {
        setProjects(list);
        if (!globalProjectId && list.length) setGlobalProjectId(list[0].id);
      })
      .catch(() => undefined);
    fetchMe().then(setUser).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* 总览轮询 */
  useEffect(() => {
    refreshOverview();
    const timer = window.setInterval(refreshOverview, 20_000);
    return () => window.clearInterval(timer);
  }, [refreshOverview]);

  /* 路由切换刷新总览 */
  useEffect(() => {
    refreshOverview();
  }, [location.pathname, refreshOverview]);

  /* 全局快捷键 */
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  const navigate = useCallback(
    (target: string) => {
      if (!target) return;
      if (target.startsWith('/harness?session=')) {
        window.location.assign(target);
        return;
      }
      if (target === '/harness/approvals') {
        const first = overview?.pending_approval_items?.[0];
        if (first) {
          window.location.assign(`/harness?session=${first.session_id}`);
          return;
        }
        history.push('/harness');
        return;
      }
      if (target === '/harness/tasks') {
        history.push('/harness');
        return;
      }
      history.push(target);
    },
    [history, overview],
  );

  const logout = useCallback(async () => {
    try {
      await apiPost('/api/auth/logout');
    } catch {
      /* ignore */
    }
    localStorage.removeItem('userStatus');
    window.location.href = '/login';
  }, []);

  const projectOptions = useMemo(
    () => projects.map((p) => ({ label: p.name, value: p.id })),
    [projects],
  );
  const projectName = useMemo(
    () => projects.find((p) => p.id === projectId)?.name || '',
    [projects, projectId],
  );

  const ctx: HarnessContextValue = useMemo(
    () => ({
      projectId,
      setProjectId: (id: number | null) => setGlobalProjectId(id ?? undefined),
      projects,
      projectName,
      user,
      overview,
      refreshOverview,
      navigate,
      openPalette: () => setPaletteOpen(true),
    }),
    [projectId, projects, projectName, user, overview, refreshOverview, navigate, setGlobalProjectId],
  );

  const pending = overview?.pending_approvals || 0;
  const running = overview?.running_sessions || 0;
  const activeKey = NAV.find((n) => n.match(location.pathname))?.key || 'home';
  const isHome = location.pathname === '/harness' || location.pathname === '/harness/';

  const pendingList = (
    <Menu
      className={styles.topMenu}
      onClickMenuItem={(key) => {
        const item = overview?.pending_approval_items?.find((x) => String(x.id) === String(key));
        if (item) {
          window.location.assign(`/harness?session=${item.session_id}`);
        }
      }}
    >
      {(overview?.pending_approval_items || []).slice(0, 6).map((item) => (
        <Menu.Item key={String(item.id)}>
          <div className={styles.menuItemMain}>
            <span className={styles.menuItemTitle}>
              <IconExclamationCircleFill className={styles.menuWarnDot} />
              待审批：{item.tool_name}
            </span>
            <span className={styles.menuItemSub}>{item.session_title || '未命名任务'}</span>
          </div>
        </Menu.Item>
      ))}
      {pending > 6 && <Menu.Item key="more">还有 {pending - 6} 条待审批，前往工作台处理</Menu.Item>}
    </Menu>
  );

  const runningList = (
    <Menu
      className={styles.topMenu}
      onClickMenuItem={(key) => {
        const item = overview?.running_session_items?.find((x) => String(x.id) === String(key));
        if (item) window.location.assign(`/harness?session=${item.id}`);
      }}
    >
      {(overview?.running_session_items || []).slice(0, 6).map((item) => (
        <Menu.Item key={String(item.id)}>
          <div className={styles.menuItemMain}>
            <span className={styles.menuItemTitle}>
              <span className={styles.liveDot} />
              {item.title || item.goal || '运行中的任务'}
            </span>
            <span className={styles.menuItemSub}>点击打开现场</span>
          </div>
        </Menu.Item>
      ))}
      {running > 6 && <Menu.Item key="more">还有 {running - 6} 个任务运行中</Menu.Item>}
    </Menu>
  );

  return (
    <HarnessContext.Provider value={ctx}>
      <div className={`${styles.shell} hx-app`}>
        {/* 左侧主导航 */}
        <aside className={styles.sidebar}>
          <button type="button" className={styles.brand} onClick={() => navigate('/harness')}>
            <span className={styles.brandMark}>V</span>
            <span className={styles.brandText}>
              <span className={styles.brandName}>VoyanTest</span>
              <span className={styles.brandSub}>HARNESS STUDIO</span>
            </span>
          </button>

          <div className={styles.navLabel}>工作区</div>
          <nav className={styles.nav}>
            {NAV.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`${styles.navItem} ${activeKey === item.key ? styles.navItemActive : ''}`}
                onClick={() => navigate(item.path)}
              >
                <span className={styles.navIcon}>{item.icon}</span>
                <span className={styles.navText}>{item.label}</span>
                {item.key === 'reports' && overview?.recent_reports?.length ? (
                  <span className={styles.navCount}>{overview.recent_reports.length}</span>
                ) : null}
                {item.key === 'execution' && running > 0 ? (
                  <span className={styles.navLive}>{running}</span>
                ) : null}
              </button>
            ))}
          </nav>

          <div className={styles.sideSpacer} />

          <div className={styles.aiCard}>
            <div className={styles.aiCardHead}>
              <span className={styles.aiOrb}><IconRobot /></span>
              <span className={styles.aiCardTitle}>Voyan AI 审查</span>
              <span className={styles.aiOnDot} />
            </div>
            <div className={styles.aiCardBody}>
              {pending > 0
                ? `${pending} 条动作等待你确认，AI 不会越过审批执行。`
                : running > 0
                  ? `${running} 个任务正在自主执行，轨迹与证据实时留档。`
                  : '自动审查与证据留档已开启，随时可以交办测试目标。'}
            </div>
            <button
              type="button"
              className={styles.aiCardAction}
              onClick={() => {
                if (overview?.pending_approval_items?.[0]) {
                  window.location.assign(`/harness?session=${overview.pending_approval_items[0].session_id}`);
                } else {
                  navigate('/harness');
                }
              }}
            >
              {pending > 0 ? '去处理审批' : '开始一个任务'} <IconArrowRight />
            </button>
          </div>

          <div className={styles.sideFoot}>
            <button type="button" className={styles.advancedBtn} onClick={() => history.push('/dashboard')}>
              <IconApps />
              <span>高级模式</span>
              <span className={styles.advancedHint}>旧版功能</span>
            </button>
            <div className={styles.sideStatus}>
              <span className={`${styles.statusDot} ${health === 'ok' ? styles.statusOk : health === 'down' ? styles.statusDown : ''}`} />
              {health === 'ok' ? '引擎在线 · 数据已同步' : health === 'down' ? '引擎连接异常' : '正在检测连接…'}
            </div>
          </div>
        </aside>

        {/* 右侧主区域 */}
        <div className={styles.mainCol}>
          <header className={styles.topbar}>
            <div className={styles.topLeft}>
              <div className={styles.crumb}>
                <span className={styles.crumbRoot}>Harness</span>
                <span className={styles.crumbSep}>/</span>
                <span className={styles.crumbActive}>{crumbFor(location.pathname)}</span>
              </div>
              <div className={styles.projectPicker}>
                <span className={styles.projectLabel}>项目</span>
                <Select
                  size="small"
                  value={projectId ?? undefined}
                  options={projectOptions}
                  placeholder="选择项目"
                  onChange={(v) => setGlobalProjectId(Number(v))}
                  style={{ width: 190 }}
                />
              </div>
            </div>

            <div className={styles.topRight}>
              <button type="button" className={styles.searchBtn} onClick={() => setPaletteOpen(true)}>
                <IconSearch />
                <span>搜索用例、计划、批次…</span>
                <kbd>⌘K</kbd>
              </button>

              {pending > 0 && (
                <Dropdown droplist={pendingList} position="br" trigger="click">
                  <button type="button" className={`${styles.topPill} ${styles.topPillWarn}`}>
                    <IconExclamationCircleFill />
                    <span>待审批</span>
                    <b>{pending}</b>
                  </button>
                </Dropdown>
              )}

              {running > 0 && (
                <Dropdown droplist={runningList} position="br" trigger="click">
                  <button type="button" className={`${styles.topPill} ${styles.topPillLive}`}>
                    <span className={styles.liveDot} />
                    <span>运行中</span>
                    <b>{running}</b>
                  </button>
                </Dropdown>
              )}

              <Tooltip content="刷新总览">
                <button
                  type="button"
                  className={styles.iconBtn}
                  onClick={() => {
                    refreshOverview();
                    Message.success('总览已刷新');
                  }}
                  aria-label="刷新总览"
                >
                  <IconRefresh className={refreshing ? styles.spin : ''} />
                </button>
              </Tooltip>

              <Dropdown
                trigger="click"
                position="br"
                droplist={(
                  <Menu className={styles.topMenu}>
                    <Menu.Item key="advanced" onClick={() => history.push('/dashboard')}>
                      <IconApps /> 高级模式（旧版页面）
                    </Menu.Item>
                    <Menu.Item key="settings" onClick={() => navigate('/harness/settings')}>
                      <IconSettings /> Harness 设置
                    </Menu.Item>
                    <Menu.Item key="logout" onClick={logout}>
                      <IconPoweroff /> 退出登录
                    </Menu.Item>
                  </Menu>
                )}
              >
                <button type="button" className={styles.userBtn}>
                  <span className={styles.avatar}>
                    {user?.nickname ? user.nickname.slice(0, 1) : (user?.username || 'U').slice(0, 1).toUpperCase()}
                  </span>
                  <span className={styles.userMeta}>
                    <span className={styles.userName}>{user?.nickname || user?.username || '未登录'}</span>
                    <span className={styles.userRole}>{user?.role === 'admin' ? '管理员' : '成员'}</span>
                  </span>
                </button>
              </Dropdown>
            </div>
          </header>

          <main className={`${styles.content} ${isHome ? styles.contentHome : styles.contentPage}`}>
            {children}
          </main>
        </div>

        <CommandPalette visible={paletteOpen} onClose={() => setPaletteOpen(false)} />
      </div>
    </HarnessContext.Provider>
  );
}
