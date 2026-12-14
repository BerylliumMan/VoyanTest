import { apiPost } from '@/utils/apiRequest';

/**
 * 092 Agent Harness「交给 Agent」统一入口。
 *
 * 各业务页面（报告 / 用例）只需给出目标与 Profile，
 * 这里负责创建会话并返回 Agent 工作台的深链。
 */
export interface AgentHandoffOptions {
  /** 交给 Agent 的自然语言目标 */
  goal: string;
  /** 会话标题，缺省取目标前 40 字 */
  title?: string;
  /** 关联项目，缺省为全局会话 */
  projectId?: number | null;
  /** Profile 名，缺省 ui-executor */
  profileName?: string;
}

export interface AgentSessionCreated {
  id: string;
  status: string;
}

export async function handoffToAgent(opts: AgentHandoffOptions): Promise<string> {
  const goal = (opts.goal || '').trim();
  if (!goal) {
    throw new Error('交给 Agent 的目标不能为空');
  }
  const res = await apiPost<AgentSessionCreated>(
    '/api/agent/sessions',
    {
      goal,
      title: opts.title || goal.slice(0, 40),
      project_id: opts.projectId || undefined,
      profile_name: opts.profileName || 'ui-executor',
      auto_start: true,
    },
    '已交给 Agent，会话开始执行'
  );
  return res.id;
}

/** Agent 工作台深链：/agent_workspace?session=<id> */
export function agentWorkspacePath(sessionId: string): string {
  return `/agent_workspace?session=${encodeURIComponent(sessionId)}`;
}
