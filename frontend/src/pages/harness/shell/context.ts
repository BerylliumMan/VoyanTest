import { createContext, useContext } from 'react';
import type { OverviewData, ProjectItem, UserInfo } from '../api';

export interface HarnessContextValue {
  projectId: number | null;
  setProjectId: (id: number | null) => void;
  projects: ProjectItem[];
  projectName: string;
  user: UserInfo | null;
  overview: OverviewData | null;
  refreshOverview: () => void;
  navigate: (target: string) => void;
  openPalette: () => void;
}

export const HarnessContext = createContext<HarnessContextValue | null>(null);

export function useHarness(): HarnessContextValue {
  const ctx = useContext(HarnessContext);
  if (!ctx) throw new Error('useHarness must be used inside HarnessShell');
  return ctx;
}
