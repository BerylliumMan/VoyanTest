import React from 'react';
import GenTabs from '../components/GenTabs';
import UiPagesPage from '@/pages/ui_pages';

// 080 收口：UI 页面与用例并入 AI 生成页，作为「从页面生成」Tab
export default function GenUiPages() {
  return (
    <div>
      <GenTabs />
      <UiPagesPage />
    </div>
  );
}
