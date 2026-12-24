import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Checkbox,
  Input,
  InputNumber,
  Message,
  Select,
  Tooltip,
} from '@arco-design/web-react';
import {
  IconCheckCircle,
  IconCloseCircle,
  IconEdit,
  IconExclamationCircle,
  IconRefresh,
  IconRobot,
  IconSafe,
  IconSettings,
  IconThunderbolt,
} from '@arco-design/web-react/icon';
import { useHarness } from '../shell/context';
import {
  EmptyState,
  LoadingBlock,
} from '../shell/shared';
import {
  type ChangeItem,
  type ProfileItem,
  type SettingsOverview,
  checkSettings,
  errorMessage,
  fetchAiConfig,
  fetchSettingsOverview,
  saveAiConfig,
  testAiConfig,
  updateProfile,
} from '../api';
import pageStyles from '../pages.module.less';
import styles from './settings.module.less';

interface AiForm {
  model: string;
  api_base: string;
  api_key: string;
  temperature: number;
  max_context_tokens: number;
  enable_thinking: boolean;
}

interface CheckItem {
  id: string;
  label: string;
  ok: boolean;
  detail?: string;
}

function riskTone(risk?: string): string {
  if (risk === 'high' || risk === 'write') return pageStyles.tagRed;
  if (risk === 'medium' || risk === 'exec') return pageStyles.tagAmber;
  return pageStyles.tagSlate;
}

function riskLabel(risk?: string): string {
  const map: Record<string, string> = { low: '低风险', medium: '中风险', high: '高风险', read: '只读', write: '写入', exec: '执行' };
  return risk ? map[risk] || risk : '未知';
}

function fmtTime(v?: string | null): string {
  if (!v) return '—';
  return String(v).replace('T', ' ').slice(0, 16);
}

/* ───────────────────────── Profile 编辑弹层 ───────────────────────── */

function ProfileEditor({
  profile,
  tools,
  onClose,
  onSaved,
}: {
  profile: ProfileItem | null;
  tools: Array<{ name: string; description?: string; risk?: string }>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [displayName, setDisplayName] = useState('');
  const [description, setDescription] = useState('');
  const [systemPrompt, setSystemPrompt] = useState('');
  const [maxTurns, setMaxTurns] = useState<number | undefined>(undefined);
  const [maxToolCalls, setMaxToolCalls] = useState<number | undefined>(undefined);
  const [timeoutS, setTimeoutS] = useState<number | undefined>(undefined);
  const [allowlist, setAllowlist] = useState<string[]>([]);
  const [approvalTools, setApprovalTools] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!profile) return;
    setDisplayName(profile.display_name || '');
    setDescription(profile.description || '');
    setSystemPrompt(profile.system_prompt || '');
    setMaxTurns(profile.max_turns ?? undefined);
    setMaxToolCalls(profile.max_tool_calls ?? undefined);
    setTimeoutS(profile.timeout_s ?? undefined);
    setAllowlist(Array.isArray(profile.tool_allowlist) ? profile.tool_allowlist : []);
    setApprovalTools(Array.isArray(profile.approval_tools) ? profile.approval_tools : []);
  }, [profile]);

  if (!profile) return null;
  const toolOptions = tools.map((t) => ({ label: `${t.name}（${riskLabel(t.risk)}）`, value: t.name }));

  const save = async () => {
    setSaving(true);
    try {
      await updateProfile(profile.id, {
        display_name: displayName || null,
        description: description || null,
        system_prompt: systemPrompt || null,
        max_turns: maxTurns ?? null,
        max_tool_calls: maxToolCalls ?? null,
        timeout_s: timeoutS ?? null,
        tool_allowlist: allowlist.length ? allowlist : [],
        approval_tools: approvalTools,
      });
      Message.success('Profile 已保存');
      onSaved();
      onClose();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.modalMask} role="dialog" aria-modal="true">
      <div className={styles.modalCard}>
        <div className={styles.modalHead}>
          <div>
            <div className={pageStyles.cardTitle}>编辑 Profile · {profile.name}</div>
            <div className={pageStyles.cardSub}>
              精确控制该 Profile 的提示词、工具白名单、审批工具与运行上限；仅管理员可改。
            </div>
          </div>
          <button type="button" className={pageStyles.actionBtn} onClick={onClose}>关闭</button>
        </div>
        <div className={styles.modalBody}>
          <div className={styles.formRow}>
            <label className={styles.field}>
              <span className={styles.label}>显示名称</span>
              <Input value={displayName} onChange={setDisplayName} maxLength={100} />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>说明</span>
              <Input value={description} onChange={setDescription} maxLength={255} />
            </label>
          </div>
          <label className={styles.field}>
            <span className={styles.label}>系统提示词</span>
            <Input.TextArea
              value={systemPrompt}
              onChange={setSystemPrompt}
              autoSize={{ minRows: 5, maxRows: 12 }}
              className={styles.promptArea}
            />
          </label>
          <div className={styles.formRow}>
            <label className={styles.field}>
              <span className={styles.label}>最大轮次</span>
              <InputNumber value={maxTurns} onChange={(v) => setMaxTurns(v as number | undefined)} min={1} max={100} />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>最大工具调用</span>
              <InputNumber value={maxToolCalls} onChange={(v) => setMaxToolCalls(v as number | undefined)} min={1} max={500} />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>超时（秒）</span>
              <InputNumber value={timeoutS} onChange={(v) => setTimeoutS(v as number | undefined)} min={10} max={3600} />
            </label>
          </div>
          <label className={styles.field}>
            <span className={styles.label}>
              工具白名单
              <span className={styles.labelHint}>留空 = 全部工具；只勾选允许该 Profile 使用的工具</span>
            </span>
            <Select
              mode="multiple"
              value={allowlist}
              options={toolOptions}
              onChange={(v) => setAllowlist((v as string[]) || [])}
              placeholder="留空 = 全部工具"
              allowClear
              maxTagCount={4}
            />
          </label>
          <label className={styles.field}>
            <span className={styles.label}>
              需审批工具
              <span className={styles.labelHint}>这些工具执行前必须人工审批；与风险策略叠加</span>
            </span>
            <Select
              mode="multiple"
              value={approvalTools}
              options={toolOptions}
              onChange={(v) => setApprovalTools((v as string[]) || [])}
              placeholder="选择需要审批的工具"
              allowClear
              maxTagCount={4}
            />
          </label>
        </div>
        <div className={styles.modalFoot}>
          <button type="button" className={pageStyles.actionBtn} onClick={onClose}>取消</button>
          <button
            type="button"
            className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`}
            disabled={saving}
            onClick={() => void save()}
          >
            {saving ? '保存中…' : '保存 Profile'}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ───────────────────────── 主页面 ───────────────────────── */

export default function SettingsPage() {
  const { projectId, refreshOverview, navigate } = useHarness();

  const [overview, setOverview] = useState<SettingsOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const [ai, setAi] = useState<AiForm>({
    model: '',
    api_base: '',
    api_key: '',
    temperature: 0.2,
    max_context_tokens: 131072,
    enable_thinking: true,
  });
  const [aiMasked, setAiMasked] = useState('');
  const [aiReadOnly, setAiReadOnly] = useState(false);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiSaving, setAiSaving] = useState(false);
  const [aiTesting, setAiTesting] = useState(false);
  const [aiTestResult, setAiTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  const [checking, setChecking] = useState(false);
  const [useLlm, setUseLlm] = useState(false);
  const [checks, setChecks] = useState<CheckItem[]>([]);
  const [checkSummary, setCheckSummary] = useState('');
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [checkedAt, setCheckedAt] = useState('');

  const [editProfile, setEditProfile] = useState<ProfileItem | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const ov = await fetchSettingsOverview(projectId);
      setOverview(ov);
      try {
        const cfg = await fetchAiConfig();
        setAi({
          model: cfg.model || '',
          api_base: cfg.api_base || '',
          api_key: '',
          temperature: Number(cfg.temperature ?? 0.2),
          max_context_tokens: Number(cfg.max_context_tokens ?? 131072),
          enable_thinking: cfg.enable_thinking !== false,
        });
        setAiMasked(cfg.api_key_masked || '');
        setAiReadOnly(false);
      } catch (e: any) {
        if (e?.status === 403) {
          setAiReadOnly(true);
          if (ov?.ai) {
            setAi((prev) => ({
              ...prev,
              model: ov.ai.model || '',
              api_base: ov.ai.api_base || '',
              temperature: Number(ov.ai.temperature ?? 0.2),
              max_context_tokens: Number(ov.ai.max_context_tokens ?? 131072),
              enable_thinking: ov.ai.enable_thinking !== false,
            }));
            setAiMasked(ov.ai.api_key_set ? '已配置（仅管理员可见）' : '');
          }
        } else {
          setAiReadOnly(false);
        }
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    load();
  }, [load]);

  const runCheck = async () => {
    setChecking(true);
    try {
      const res = await checkSettings(projectId, useLlm);
      setChecks(res.checks || []);
      setCheckSummary(res.summary || '');
      setSuggestions(res.suggestions || []);
      setCheckedAt(new Date().toLocaleTimeString('zh-CN', { hour12: false }));
      Message.success('系统检查完成');
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setChecking(false);
    }
  };

  const handleSaveAi = async () => {
    setAiSaving(true);
    setAiTestResult(null);
    try {
      const payload: Record<string, any> = {
        model: ai.model.trim(),
        api_base: ai.api_base.trim(),
        temperature: ai.temperature,
        max_context_tokens: ai.max_context_tokens,
        enable_thinking: ai.enable_thinking,
      };
      if (ai.api_key.trim()) payload.api_key = ai.api_key.trim();
      const saved = await saveAiConfig(payload);
      setAiMasked(saved?.api_key_masked || '');
      setAi((prev) => ({ ...prev, api_key: '' }));
      Message.success('AI 配置已保存');
      load();
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setAiSaving(false);
    }
  };

  const handleTestAi = async () => {
    setAiTesting(true);
    setAiTestResult(null);
    try {
      const res = await testAiConfig({
        model: ai.model.trim() || undefined,
        api_base: ai.api_base.trim() || undefined,
        api_key: ai.api_key.trim() || undefined,
      });
      setAiTestResult({ ok: Boolean(res.success), text: res.message || (res.success ? '连接成功' : '连接失败') });
      if (res.success) Message.success(res.message || '连接成功');
      else Message.error(res.message || '连接失败');
    } catch (e) {
      const msg = errorMessage(e);
      setAiTestResult({ ok: false, text: msg });
      Message.error(msg);
    } finally {
      setAiTesting(false);
    }
  };

  const profiles = overview?.profiles || [];
  const tools = overview?.tools || [];
  const workers = overview?.workers || {};
  const recentChanges: ChangeItem[] = overview?.recent_changes || [];
  const okCount = checks.filter((c) => c.ok).length;
  const failedChecks = checks.filter((c) => !c.ok);

  const aiStatus = useMemo(() => {
    if (overview?.ai?.configured) return { ok: true, text: `已配置 · ${overview.ai.model || '—'}` };
    return { ok: false, text: '未配置' };
  }, [overview]);

  return (
    <div className={pageStyles.page}>
      <div className={pageStyles.inner}>
        <div className={pageStyles.pageHead}>
          <div>
            <div className={pageStyles.eyebrow}>SETTINGS</div>
            <h1 className={pageStyles.title}>设置</h1>
            <p className={pageStyles.sub}>
              配置模型与 Agent Profile、查看执行资源与工具权限，并运行一次系统自检。仅管理员可修改配置。
            </p>
          </div>
          <div className={pageStyles.headActions}>
            <button type="button" className={pageStyles.actionBtn} onClick={() => void load()} disabled={loading}>
              <IconRefresh className={loading ? styles.spinning : ''} /> 刷新
            </button>
            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`} onClick={() => void runCheck()} disabled={checking}>
              <IconSafe /> {checking ? '检查中…' : '运行系统检查'}
            </button>
          </div>
        </div>

        {error ? (
          <div className={pageStyles.errorBox}>
            <span>{error}</span>
            <button type="button" onClick={() => void load()}>重试</button>
          </div>
        ) : null}

        {loading && !overview ? (
          <div className={pageStyles.card}>
            <LoadingBlock text="正在读取设置…" />
          </div>
        ) : (
          <>
            <div className={pageStyles.twoCol}>
              {/* AI 配置 */}
              <div className={pageStyles.card}>
                <div className={pageStyles.cardHead}>
                  <div>
                    <div className={pageStyles.cardTitle}>
                      <IconRobot /> AI 模型
                      <span className={`${pageStyles.tag} ${aiStatus.ok ? pageStyles.tagGreen : pageStyles.tagAmber}`} style={{ marginLeft: 6 }}>
                        {aiStatus.text}
                      </span>
                    </div>
                    <div className={pageStyles.cardSub}>
                      Harness 的规划、分析与页面洞察都使用这里的模型配置；API Key 留空表示保持原值。
                    </div>
                  </div>
                  {aiReadOnly ? (
                    <span className={`${pageStyles.tag} ${pageStyles.tagSlate}`}>只读（非管理员）</span>
                  ) : null}
                </div>

                {aiReadOnly ? (
                  <div className={styles.readonlyNote}>
                    <IconExclamationCircle /> 当前账号不是管理员，只能查看摘要；保存、测试与修改 Profile 需要管理员权限。
                  </div>
                ) : null}

                <div className={styles.aiForm}>
                  <div className={styles.formRow}>
                    <label className={`${styles.field} ${styles.flex2}`}>
                      <span className={styles.label}>模型</span>
                      <Input value={ai.model} onChange={(v) => setAi((p) => ({ ...p, model: v }))} placeholder="如 deepseek-v4.1-flash" disabled={aiReadOnly} />
                    </label>
                    <label className={`${styles.field} ${styles.flex2}`}>
                      <span className={styles.label}>API Base</span>
                      <Input value={ai.api_base} onChange={(v) => setAi((p) => ({ ...p, api_base: v }))} placeholder="https://…/v1" disabled={aiReadOnly} />
                    </label>
                  </div>
                  <div className={styles.formRow}>
                    <label className={`${styles.field} ${styles.flex2}`}>
                      <span className={styles.label}>API Key</span>
                      <Input.Password
                        value={ai.api_key}
                        onChange={(v) => setAi((p) => ({ ...p, api_key: v }))}
                        placeholder={aiMasked ? `已配置：${aiMasked}（留空不修改）` : '输入 API Key'}
                        disabled={aiReadOnly}
                      />
                    </label>
                    <label className={styles.field}>
                      <span className={styles.label}>Temperature</span>
                      <InputNumber
                        value={ai.temperature}
                        onChange={(v) => setAi((p) => ({ ...p, temperature: Number(v ?? 0) }))}
                        min={0}
                        max={2}
                        step={0.1}
                        disabled={aiReadOnly}
                      />
                    </label>
                    <label className={styles.field}>
                      <span className={styles.label}>上下文窗口</span>
                      <InputNumber
                        value={ai.max_context_tokens}
                        onChange={(v) => setAi((p) => ({ ...p, max_context_tokens: Number(v ?? 131072) }))}
                        min={4096}
                        max={2000000}
                        step={4096}
                        disabled={aiReadOnly}
                      />
                    </label>
                  </div>
                  <div className={styles.aiOptions}>
                    <label className={styles.optCheck}>
                      <Checkbox
                        checked={ai.enable_thinking}
                        onChange={(v) => setAi((p) => ({ ...p, enable_thinking: Boolean(v) }))}
                        disabled={aiReadOnly}
                      />
                      <span>启用思考模式（模型支持时）</span>
                    </label>
                    <div className={pageStyles.toolbarSpacer} />
                    <button type="button" className={pageStyles.actionBtn} onClick={() => void handleTestAi()} disabled={aiTesting}>
                      <IconThunderbolt /> {aiTesting ? '测试中…' : '测试连接'}
                    </button>
                    <button
                      type="button"
                      className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`}
                      onClick={() => void handleSaveAi()}
                      disabled={aiSaving || aiReadOnly}
                    >
                      {aiSaving ? '保存中…' : '保存 AI 配置'}
                    </button>
                  </div>
                  {aiTestResult ? (
                    <div className={`${styles.testResult} ${aiTestResult.ok ? styles.testOk : styles.testBad}`}>
                      {aiTestResult.ok ? <IconCheckCircle /> : <IconCloseCircle />}
                      <span>{aiTestResult.text}</span>
                    </div>
                  ) : null}
                </div>
              </div>

              {/* 系统检查 */}
              <div className={pageStyles.card}>
                <div className={pageStyles.cardHead}>
                  <div>
                    <div className={pageStyles.cardTitle}>
                      <IconSafe /> 系统检查
                      {checks.length ? (
                        <span className={`${pageStyles.tag} ${failedChecks.length ? pageStyles.tagAmber : pageStyles.tagGreen}`} style={{ marginLeft: 6 }}>
                          {okCount} / {checks.length} 通过
                        </span>
                      ) : null}
                    </div>
                    <div className={pageStyles.cardSub}>
                      {checkedAt ? `上次检查 ${checkedAt}` : '检查数据库、模型、执行节点、浏览器与工具配置是否就绪。'}
                    </div>
                  </div>
                  <button type="button" className={pageStyles.actionBtn} onClick={() => void runCheck()} disabled={checking}>
                    <IconSafe /> {checking ? '检查中…' : '重新检查'}
                  </button>
                </div>

                <div className={styles.checkOptions}>
                  <label className={styles.optCheck}>
                    <Checkbox checked={useLlm} onChange={(v) => setUseLlm(Boolean(v))} />
                    <span>用模型复核（更全面，可能耗时数秒）</span>
                  </label>
                </div>

                {checks.length === 0 ? (
                  <EmptyState icon="🩺" title="还没有检查结果" desc="点击「重新检查」运行一次自检；会给出每项是否通过与修复建议。" />
                ) : (
                  <>
                    {checkSummary ? <div className={styles.checkSummary}>{checkSummary}</div> : null}
                    <div className={styles.checkList}>
                      {checks.map((c) => (
                        <div key={c.id} className={`${styles.checkItem} ${c.ok ? '' : styles.checkItemBad}`}>
                          <span className={styles.checkIcon}>{c.ok ? <IconCheckCircle /> : <IconCloseCircle />}</span>
                          <div className={styles.checkText}>
                            <div className={styles.checkLabel}>{c.label}</div>
                            {c.detail ? <div className={styles.checkDetail}>{c.detail}</div> : null}
                          </div>
                          <span className={`${pageStyles.tag} ${c.ok ? pageStyles.tagGreen : pageStyles.tagAmber}`}>{c.ok ? '通过' : '待处理'}</span>
                        </div>
                      ))}
                    </div>
                    {suggestions.length ? (
                      <div className={styles.suggestions}>
                        <div className={styles.suggestionsTitle}>建议</div>
                        <ul>
                          {suggestions.map((s, i) => (
                            <li key={i}>{s}</li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                  </>
                )}
              </div>
            </div>

            {/* Agent Profiles */}
            <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
              <div className={pageStyles.cardHead}>
                <div>
                  <div className={pageStyles.cardTitle}>Agent Profiles</div>
                  <div className={pageStyles.cardSub}>
                    每个 Profile 决定系统提示词、可用工具、审批工具与运行上限；Harness 会话会按 Profile 执行。
                  </div>
                </div>
                <span className={pageStyles.muted}>共 {profiles.length} 个</span>
              </div>
              {profiles.length === 0 ? (
                <EmptyState icon="🧩" title="暂无 Profile" desc="Profile 由后端内置或管理员创建；请检查后端初始化。" />
              ) : (
                <div className={styles.profileGrid}>
                  {profiles.map((p) => {
                    const allow = Array.isArray(p.tool_allowlist) && p.tool_allowlist.length ? p.tool_allowlist : null;
                    const approval = Array.isArray(p.approval_tools) ? p.approval_tools : [];
                    return (
                      <div key={p.id} className={styles.profileCard}>
                        <div className={styles.profileHead}>
                          <div className={styles.profileTitleWrap}>
                            <span className={styles.profileName}>{p.display_name || p.name}</span>
                            <span className={styles.profileKey}>{p.name}</span>
                            {p.is_builtin ? <span className={`${pageStyles.tag} ${pageStyles.tagSlate}`}>内置</span> : null}
                          </div>
                          <Tooltip content={aiReadOnly ? '仅管理员可编辑 Profile' : '编辑 Profile'}>
                            <button type="button" className={pageStyles.actionBtn} disabled={aiReadOnly} onClick={() => setEditProfile(p)}>
                              <IconEdit /> 编辑
                            </button>
                          </Tooltip>
                        </div>
                        {p.description ? <div className={styles.profileDesc}>{p.description}</div> : null}
                        <div className={styles.profileMeta}>
                          <span>最大轮次 <b>{p.max_turns ?? '—'}</b></span>
                          <span>工具调用 <b>{p.max_tool_calls ?? '—'}</b></span>
                          <span>超时 <b>{p.timeout_s ?? '—'}s</b></span>
                        </div>
                        <div className={styles.profileTools}>
                          {allow ? (
                            allow.slice(0, 8).map((t) => (
                              <span key={t} className={styles.toolChip}>{t}</span>
                            ))
                          ) : (
                            <span className={`${pageStyles.tag} ${pageStyles.tagBlue}`}>全部工具</span>
                          )}
                          {allow && allow.length > 8 ? <span className={pageStyles.muted}>+{allow.length - 8}</span> : null}
                          {approval.length ? (
                            <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`} title={approval.join(', ')}>
                              需审批 {approval.length} 个工具
                            </span>
                          ) : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* 执行资源 + 工具权限 */}
            <div className={`${pageStyles.twoCol} ${pageStyles.sectionGap}`}>
              <div className={pageStyles.card}>
                <div className={pageStyles.cardHead}>
                  <div>
                    <div className={pageStyles.cardTitle}>执行资源</div>
                    <div className={pageStyles.cardSub}>当前在线 worker 与执行节点；为空时批次可能只能排队。</div>
                  </div>
                  <span className={`${pageStyles.tag} ${(workers.online ?? 0) > 0 ? pageStyles.tagGreen : pageStyles.tagAmber}`}>
                    在线 {workers.online ?? 0} / {workers.total ?? 0}
                  </span>
                </div>
                {Array.isArray(workers.items) && workers.items.length ? (
                  <div className={styles.workerList}>
                    {workers.items.map((w: any, i: number) => (
                      <div key={w.id ?? w.name ?? i} className={styles.workerRow}>
                        <span className={styles.workerName}>{w.name || w.worker_id || w.hostname || `worker-${i + 1}`}</span>
                        <span className={`${pageStyles.tag} ${w.online ? pageStyles.tagGreen : pageStyles.tagSlate}`}>
                          {w.online ? '在线' : '离线'}
                        </span>
                        {w.kind || w.role ? <span className={pageStyles.muted}>{w.kind || w.role}</span> : null}
                        {w.last_heartbeat ? <span className={pageStyles.muted}>{fmtTime(w.last_heartbeat)}</span> : null}
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState icon="🖥️" title="没有 worker 记录" desc="检查 worker 容器或执行节点是否已启动；设置里的检查项也会给出提示。" />
                )}
              </div>

              <div className={pageStyles.card}>
                <div className={pageStyles.cardHead}>
                  <div>
                    <div className={pageStyles.cardTitle}>
                      <IconSettings /> 工具与权限
                    </div>
                    <div className={pageStyles.cardSub}>
                      共 {tools.length} 个 Harness 工具；风险等级与审批策略决定哪些动作会自动执行、哪些必须审批。
                    </div>
                  </div>
                </div>
                {tools.length === 0 ? (
                  <EmptyState icon="🧰" title="暂无工具信息" desc="后端未返回工具清单；请刷新或检查服务。" />
                ) : (
                  <div className={styles.toolList}>
                    {tools.map((t) => (
                      <div key={t.name} className={styles.toolRow}>
                        <span className={styles.toolName}>{t.name}</span>
                        <span className={`${pageStyles.tag} ${riskTone(t.risk)}`}>{riskLabel(t.risk)}</span>
                        <span className={styles.toolDesc}>{t.description || '—'}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* 最近变更 */}
            <div className={`${pageStyles.card} ${pageStyles.sectionGap}`}>
              <div className={pageStyles.cardHead}>
                <div>
                  <div className={pageStyles.cardTitle}>最近变更</div>
                  <div className={pageStyles.cardSub}>Harness 对用例、批次、配置与知识库的修改都会留痕；点击可回看详情。</div>
                </div>
                <button type="button" className={pageStyles.cardLink} onClick={() => navigate('/harness/assets?tab=changes')}>
                  查看全部变更 →
                </button>
              </div>
              {recentChanges.length === 0 ? (
                <EmptyState icon="🧾" title="暂无变更记录" desc="Harness 修改资产后会在这里留下审计轨迹。" />
              ) : (
                <div className={styles.recentList}>
                  {recentChanges.map((c, i) => (
                    <div key={c.id ?? i} className={styles.recentRow}>
                      <span className={styles.recentTime}>{fmtTime(c.created_at)}</span>
                      <span className={`${pageStyles.tag} ${pageStyles.tagSlate}`}>{c.action || 'update'}</span>
                      <span className={styles.recentEntity}>
                        {c.entity_type || '对象'} #{c.entity_id}
                      </span>
                      <span className={styles.recentSummary}>{c.summary || '—'}</span>
                      {c.session_id ? (
                        <span className={styles.recentSession} title={c.session_id}>
                          {String(c.session_id).slice(0, 8)}…
                        </span>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className={styles.footNote}>
              <IconExclamationCircle /> 修改 AI 配置或 Profile 会影响所有 Harness 会话；保存前建议先用「测试连接」与「系统检查」确认。
            </div>
          </>
        )}
      </div>

      <ProfileEditor
        profile={editProfile}
        tools={tools}
        onClose={() => setEditProfile(null)}
        onSaved={() => {
          load();
          refreshOverview();
        }}
      />
    </div>
  );
}
