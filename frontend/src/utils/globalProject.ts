import { useEffect, useState } from 'react';

// 072：全局项目上下文（顶部切换器 <-> 业务页面）
export const GLOBAL_PROJECT_KEY = 'global.projectId';
export const GLOBAL_PROJECT_EVENT = 'global-project-change';

export function getGlobalProjectId(): number | undefined {
  const v = Number(localStorage.getItem(GLOBAL_PROJECT_KEY) || 0);
  return v || undefined;
}

export function setGlobalProjectId(id?: number) {
  if (id) localStorage.setItem(GLOBAL_PROJECT_KEY, String(id));
  else localStorage.removeItem(GLOBAL_PROJECT_KEY);
  window.dispatchEvent(new CustomEvent(GLOBAL_PROJECT_EVENT, { detail: id }));
}

export function useGlobalProject(): [number | undefined, (id?: number) => void] {
  const [projectId, setProjectId] = useState<number | undefined>(getGlobalProjectId);
  useEffect(() => {
    const handler = (e: Event) => setProjectId((e as CustomEvent).detail as number | undefined);
    window.addEventListener(GLOBAL_PROJECT_EVENT, handler as EventListener);
    return () => window.removeEventListener(GLOBAL_PROJECT_EVENT, handler as EventListener);
  }, []);
  return [projectId, setGlobalProjectId];
}
