import React, { useState, useEffect } from 'react';
import {
  Card,
  Table,
  Tag,
  Button,
  Input,
  Space,
  Spin,
  Select,
  Message,
  Badge,
  Modal,
} from '@arco-design/web-react';
import {
  IconRecord,
  IconStop,
  IconSwap,
  IconRefresh,
  IconSave,
  IconHistory,
  IconDesktop,
} from '@arco-design/web-react/icon';
import useLocale from '@/utils/useLocale';
import { apiRequest } from '@/utils/apiRequest';
import { useRecordings, RecordedEvent, TestStep, RecordingStatus } from './hooks';
import SaveAsCaseDialog from './components/SaveAsCaseDialog';
import RecordingHistory from './components/RecordingHistory';
import styles from './index.module.less';

/**
 * 录制控制页：启动/停止 CDP 录制、查看录制事件、把事件转换为测试步骤。
 *
 * API 契约（与 app/routers/recordings_router.py 一致）：
 *   POST /api/recordings/start                        -> { session_id, status, ... }
 *   POST /api/recordings/{session_id}/stop            -> { session_id, status, ... }
 *   GET  /api/recordings/{session_id}/events          -> RecordedEvent[]
 *   POST /api/recordings/{session_id}/convert         -> { steps: [{ step_description, expected_result }], ... }
 */

// 把秒级时间戳格式化成本地时间字符串
const formatTimestamp = (ts: number | string | null | undefined): string => {
  if (ts === null || ts === undefined || ts === '') return '-';
  const n = typeof ts === 'string' ? Number(ts) : ts;
  if (!Number.isFinite(n) || n <= 0) return '-';
  // 后端 timestamp 是秒；如果是毫秒级（> 1e12），按毫秒处理
  const ms = n > 1e12 ? n : n * 1000;
  return new Date(ms).toLocaleString();
};

// 截断长字符串并保留完整内容到 title 属性
const truncate = (s: string | null | undefined, max = 40): string => {
  if (s === null || s === undefined) return '-';
  const str = String(s);
  return str.length > max ? `${str.slice(0, max)}…` : str;
};

// 录制中状态点的脉冲动画（不需要单独的 .less 文件）
const pulseStyle = `
@keyframes recording-pulse {
  0%   { box-shadow: 0 0 0 0 rgba(245, 63, 63, 0.65); }
  70%  { box-shadow: 0 0 0 8px rgba(245, 63, 63, 0); }
  100% { box-shadow: 0 0 0 0 rgba(245, 63, 63, 0); }
}
.recording-pulse-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: #f53f3f;
  animation: recording-pulse 1.4s ease-in-out infinite;
}
`;

const Recordings: React.FC = () => {
  const t = useLocale();
  const {
    sessionId,
    setSessionId,
    status,
    setStatus,
    url,
    setUrl,
    events,
    steps,
    loading,
    converting,
    startRecording,
    stopRecording,
    refreshEvents,
    convertToSteps,
    loadHistorySession,
  } = useRecordings();

  // 仅 UI 局部状态：手动刷新按钮的 loading
  const [eventsLoading, setEventsLoading] = useState(false);
  const [saveDialogVisible, setSaveDialogVisible] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [agents, setAgents] = useState<{id: string; name: string}[]>([]);
  const [selectedAgent, setSelectedAgent] = useState<string | undefined>(undefined);
  const [assertVisible, setAssertVisible] = useState(false);
  const [assertType, setAssertType] = useState('text');
  const [assertExpected, setAssertExpected] = useState('');
  const [assertSelector, setAssertSelector] = useState('');
  const [assertDesc, setAssertDesc] = useState('');
  const [assertSuggestions, setAssertSuggestions] = useState<any[]>([]);
  const [assertSuggesting, setAssertSuggesting] = useState(false);

  // 获取在线 agent 列表
  useEffect(() => {
    apiRequest<{id: string; name: string; status: string}[]>(
      { method: 'GET', url: '/api/agents/' },
      { showSuccess: false, showError: false }
    ).then(data => {
      if (Array.isArray(data)) {
        setAgents(data.filter(a => a.status === 'online').map(a => ({ id: a.id, name: a.name })));
      }
    }).catch(() => {});
  }, []);

  const handleStart = async () => {
    if (!url.trim()) {
      Message.warning(t['recordings.url_required']);
      return;
    }
    const ok = await startRecording(url, selectedAgent);
    if (ok) {
      Message.success(t['recordings.started']);
    } else {
      Message.error(t['recordings.start_failed']);
    }
  };

  const handleStop = async () => {
    const ok = await stopRecording();
    if (ok) {
      Message.success(t['recordings.stopped_msg']);
    } else {
      Message.error(t['recordings.stop_failed']);
    }
  };

  const handleSuggestAssertions = async () => {
    if (!sessionId) return;
    setAssertSuggesting(true);
    try {
      const data = await apiRequest<any>(
        { method: 'POST', url: `/api/recordings/${sessionId}/assertions/suggest`, data: { max_items: 5 } },
        { showSuccess: false }
      );
      setAssertSuggestions(data?.suggestions || []);
      if (!data?.suggestions?.length) Message.info('模型未给出可用断言，可手动填写');
    } catch {
      // apiRequest 已提示
    } finally {
      setAssertSuggesting(false);
    }
  };

  const handleAddAssertion = async () => {
    if (!sessionId) {
      Message.warning('当前没有录制会话');
      return;
    }
    if (!assertExpected.trim()) {
      Message.warning('请填写断言期望值');
      return;
    }
    try {
      await apiRequest(
        {
          method: 'POST',
          url: `/api/recordings/${sessionId}/assertions`,
          data: {
            assertion_type: assertType,
            expected: assertExpected.trim(),
            selector: assertSelector.trim() || undefined,
            description: assertDesc.trim() || undefined,
          },
        },
        { showSuccess: false }
      );
      Message.success('断言已加入录制，转换时生成断言步骤');
      setAssertVisible(false);
      setAssertExpected('');
      setAssertSelector('');
      setAssertDesc('');
      await refreshEvents();
    } catch {
      // apiRequest 已提示错误
    }
  };

  // 手动刷新事件（录制中也可点）
  const handleRefresh = async () => {
    setEventsLoading(true);
    try {
      // 如果 sessionId 为空，先尝试获取当前录制
      if (!sessionId) {
        try {
          const data = await apiRequest<{ session_id: string; status: string }>(
            { method: 'GET', url: '/api/recordings/current' },
            { showSuccess: false, showError: false }
          );
          if (data?.session_id) {
            setSessionId(data.session_id);
            setStatus(data.status as RecordingStatus);
          }
        } catch {
          // 没有进行中的录制
        }
      }
      const ok = await refreshEvents();
      if (!ok) {
        Message.error(t['recordings.refresh_failed']);
      }
    } catch (e) {
      Message.error((e as Error)?.message || t['recordings.refresh_failed']);
    } finally {
      setEventsLoading(false);
    }
  };

  const runConvert = async () => {
    const result = await convertToSteps({ force: true });
    if (result.ok) {
      Message.success(
        result.count > 0
          ? t['recordings.steps_generated'].replace('{count}', String(result.count))
          : t['recordings.steps_empty']
      );
    } else {
      Message.error(t['recordings.convert_failed']);
    }
  };

  const handleConvert = () => {
    // 已有结果时二次点击：确认后强制按当前事件重新请求 convert
    if (steps.length > 0) {
      Modal.confirm({
        title: t['recordings.reconvert_title'] || '重新生成步骤',
        content:
          t['recordings.reconvert_confirm'] ||
          '已有转换结果。将根据当前录制事件重新生成测试步骤，是否继续？',
        okText: t['recordings.reconvert'] || '重新生成',
        cancelText: t['cancel'] || '取消',
        onOk: runConvert,
      });
      return;
    }
    void runConvert();
  };

  const handleLoadHistory = async (sid: string, sessionUrl?: string) => {
    const ok = await loadHistorySession(sid, sessionUrl);
    setShowHistory(false);
    if (ok) {
      Message.success(t['recordings.history_loaded'] || '已加载历史录制');
    } else {
      Message.error(t['recordings.history_load_failed'] || '加载历史录制失败');
    }
  };

  // 状态徽标：空闲（蓝）/ 录制中（红点脉冲）/ 已停止（灰）
  const renderStatusBadge = () => {
    if (status === 'recording') {
      return (
        <Space size={6} align="center">
          <span className="recording-pulse-dot" />
          <Tag color="red" className={styles.tagNoMargin}>{t['recordings.recording']}</Tag>
        </Space>
      );
    }
    if (status === 'stopped') {
      return (
        <Space size={6} align="center">
          <Badge dot dotStyle={{ backgroundColor: 'var(--vt-text-4)' }} />
          <Tag color="gray" className={styles.tagNoMargin}>{t['recordings.stopped']}</Tag>
        </Space>
      );
    }
    return (
      <Space size={6} align="center">
        <Badge dot dotStyle={{ backgroundColor: 'var(--vt-accent)' }} />
        <Tag color="blue" className={styles.tagNoMargin}>{t['recordings.idle']}</Tag>
      </Space>
    );
  };

  // 事件表格列定义
  const eventColumns = [
    {
      title: t['recordings.col.type'],
      dataIndex: 'event_type',
      width: 120,
      render: (v: string) => <Tag>{v || '-'}</Tag>,
    },
    {
      title: t['recordings.col.time'],
      dataIndex: 'timestamp',
      width: 180,
      render: (v: number) => formatTimestamp(v),
    },
    {
      title: t['recordings.col.selector'],
      dataIndex: 'selector',
      ellipsis: true,
      render: (v: string) => (
        <span title={v || ''} className={styles.codeText}>
          {truncate(v, 40)}
        </span>
      ),
    },
    {
      title: t['recordings.col.value'],
      dataIndex: 'value',
      width: 200,
      ellipsis: true,
      render: (v: string) => <span title={v || ''}>{truncate(v, 40)}</span>,
    },
    {
      title: t['recordings.col.url'],
      dataIndex: 'url',
      ellipsis: true,
      render: (v: string) => <span title={v || ''}>{truncate(v, 40)}</span>,
    },
  ];

  // 测试步骤列定义
  const stepColumns = [
    {
      title: '#',
      width: 56,
      render: (_: unknown, _r: TestStep, idx: number) => (
        <Tag className={styles.stepIndexTag}>{idx + 1}</Tag>
      ),
    },
    {
      title: t['recordings.col.step_desc'],
      dataIndex: 'step_description',
      render: (v: string) => v || '-',
    },
    {
      title: t['recordings.col.expected'],
      dataIndex: 'expected_result',
      render: (v: string) => v || '-',
    },
  ];

  const hasEvents = events.length > 0;
  const showEventsCard = status !== 'idle' || hasEvents;

  return (
    <>
      {/* 脉冲动画 keyframes —— 全局样式一次 */}
      <style>{pulseStyle}</style>

      <div>
        {/* A. 控制区 */}
        <Card title={t['recordings.control']} className={styles.cardMargin}>
          <Space direction="vertical" size="large" className={styles.fullWidth}>
            <Space wrap size="medium" align="center">
              <span className={styles.label}>
                {t['recordings.target_url']}
              </span>
              <Input
                className={styles.urlInput}
                placeholder={t['recordings.url_placeholder']}
                value={url}
                onChange={(v) => setUrl(v)}
                disabled={status === 'recording'}
                allowClear
              />
              <Select
                placeholder="选择 Agent（可选）"
                allowClear
                showSearch
                value={selectedAgent}
                onChange={(v) => setSelectedAgent(v)}
                style={{ width: 160 }}
                disabled={status === 'recording'}
              >
                {agents.map(a => (
                  <Select.Option key={a.id} value={a.name}>
                    <IconDesktop /> {a.name}
                  </Select.Option>
                ))}
              </Select>
              <Button
                type="primary"
                status="success"
                loading={loading}
                disabled={status === 'recording'}
                icon={<IconRecord />}
                onClick={handleStart}
              >
                {t['recordings.start']}
              </Button>
              {status === 'recording' && (
                <>
                  <Button onClick={() => setAssertVisible(true)}>
                    添加断言
                  </Button>
                  <Button
                    status="danger"
                    loading={loading}
                    icon={<IconStop />}
                    onClick={handleStop}
                  >
                    {t['recordings.stop']}
                  </Button>
                </>
              )}
            </Space>

            <Space wrap size="medium" align="center">
              <span className={styles.label}>
                {t['recordings.status']}
              </span>
              {renderStatusBadge()}
              {sessionId && (
                <span
                  className={styles.sessionId}
                  title={sessionId}
                >
                  {t['recordings.session_id']} {sessionId}
                </span>
              )}
            </Space>
          </Space>

          <Button
            size="small"
            type="text"
            icon={<IconHistory />}
            onClick={() => setShowHistory(!showHistory)}
          >
            历史录制
          </Button>
        </Card>

        {showHistory && (
          <Card className={styles.cardMargin}>
            <RecordingHistory
              onLoadSession={handleLoadHistory}
            />
          </Card>
        )}

        {/* B. 事件区 */}
        {showEventsCard && (
          <Card
            title={
              <Space>
                <span>{t['recordings.events']}</span>
                {status === 'recording' && (
                  <Button
                    size="mini"
                    icon={<IconRefresh />}
                    onClick={handleRefresh}
                    loading={eventsLoading}
                  >
                    {t['recordings.refresh']}
                  </Button>
                )}
              </Space>
            }
            className={styles.cardMargin}
          >
            <div
              className={styles.eventsCount}
            >
              {t['recordings.events_count'].replace('{count}', String(events.length))}
              {status === 'recording' && ` · ${t['recordings.auto_refresh']}`}
            </div>
            <Table
              columns={eventColumns}
              data={events}
              rowKey={(record: RecordedEvent, index?: number) =>
                `${record.timestamp}-${index ?? 0}`
              }
              pagination={{ pageSize: 20, showTotal: true }}
              scroll={{ x: 900 }}
              noDataElement={
                <div className={styles.emptyState}>
                  {status === 'recording'
                    ? t['recordings.no_events_waiting']
                    : t['recordings.no_events']}
                </div>
              }
            />
          </Card>
        )}

        {/* C. 转换区 */}
        {hasEvents && (
          <Card title={t['recordings.convert']}>
            <Space
              direction="vertical"
              size="medium"
              className={styles.fullWidth}
            >
              <Space wrap size="medium" align="center">
                <Button
                  type="primary"
                  icon={<IconSwap />}
                  loading={converting}
                  onClick={handleConvert}
                  disabled={status === 'recording'}
                >
                  {steps.length > 0
                    ? t['recordings.reconvert'] || '重新转换'
                    : t['recordings.convert']}
                </Button>
                {converting && <Spin />}
                {steps.length > 0 && (
                  <span className={styles.mutedText}>
                    {t['recordings.steps_count'].replace('{count}', String(steps.length))}
                  </span>
                )}
                {steps.length > 0 && status === 'stopped' && (
                  <Button
                    type="outline"
                    icon={<IconSave />}
                    onClick={() => setSaveDialogVisible(true)}
                  >
                    保存到用例库
                  </Button>
                )}
              </Space>

              {steps.length > 0 && (
                <Table
                  columns={stepColumns}
                  data={steps}
                  rowKey={(record: TestStep, idx?: number) =>
                    `${record.step_description}-${idx ?? 0}`
                  }
                  pagination={false}
                />
              )}
            </Space>
          </Card>
        )}
      </div>
      <Modal
        title="添加断言"
        visible={assertVisible}
        onOk={handleAddAssertion}
        onCancel={() => setAssertVisible(false)}
        okText="加入录制"
        cancelText="取消"
      >
        <Space direction="vertical" size="medium" style={{ width: '100%' }}>
          <div>
            <Button size="small" loading={assertSuggesting} onClick={handleSuggestAssertions}>AI 建议断言</Button>
            {assertSuggestions.length ? (
              <div style={{ marginTop: 8 }}>
                {assertSuggestions.map((item, idx) => (
                  <div key={idx} style={{ marginBottom: 4, fontSize: 12 }}>
                    <a onClick={() => {
                      setAssertType(item.assertion_type || 'text');
                      setAssertExpected(item.expected || '');
                      setAssertSelector(item.selector || '');
                      setAssertDesc(item.reason || '');
                    }}>
                      [{item.assertion_type}] {item.expected}
                    </a>
                    <span style={{ color: 'var(--color-text-3)', marginLeft: 6 }}>
                      {Math.round((item.confidence || 0) * 100)}% · {item.reason}
                    </span>
                  </div>
                ))}
              </div>
            ) : null}
          </div>
          <div>
            <div style={{ marginBottom: 4 }}>断言类型</div>
            <Select value={assertType} onChange={(v) => setAssertType(v)} style={{ width: '100%' }}>
              <Select.Option value="text">文本包含</Select.Option>
              <Select.Option value="visible">元素可见</Select.Option>
            </Select>
          </div>
          <div>
            <div style={{ marginBottom: 4 }}>期望值</div>
            <Input
              value={assertExpected}
              onChange={setAssertExpected}
              placeholder={assertType === 'visible' ? '元素可见文案，如：欢迎，admin' : '期望包含的文本'}
            />
          </div>
          <div>
            <div style={{ marginBottom: 4 }}>选择器（可选）</div>
            <Input
              value={assertSelector}
              onChange={setAssertSelector}
              placeholder="如 .welcome 或 text=欢迎"
            />
          </div>
          <div>
            <div style={{ marginBottom: 4 }}>备注（可选）</div>
            <Input value={assertDesc} onChange={setAssertDesc} placeholder="说明这条断言的意图" />
          </div>
        </Space>
      </Modal>
      <SaveAsCaseDialog
        visible={saveDialogVisible}
        onClose={() => setSaveDialogVisible(false)}
        steps={steps}
        onSaved={(caseId) => {
          setSaveDialogVisible(false);
          setUrl('');
          // UI cases only appear under /testcases/ui (not the functional tab)
          window.setTimeout(() => {
            window.location.assign('/testcases/ui');
          }, 400);
        }}
      />
    </>
  );
};

export default Recordings;