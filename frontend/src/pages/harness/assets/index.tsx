import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useHistory, useLocation } from 'react-router-dom';
import {
  Drawer,
  Input,
  Message,
  Modal,
  Pagination,
  Popconfirm,
  Select,
  Table,
  Tooltip,
} from '@arco-design/web-react';
import {
  IconDelete,
  IconEdit,
  IconPlus,
  IconRefresh,
  IconRobot,
  IconSearch,
  IconSend,
  IconThunderbolt,
} from '@arco-design/web-react/icon';
import { useHarness } from '../shell/context';
import {
  AiDigest,
  EmptyState,
  HarnessBar,
  HarnessPanel,
  LoadingBlock,
  ProvenanceBadge,
  RawDrawer,
} from '../shell/shared';
import {
  type AssetHealth,
  type CaseStep,
  type ChangeItem,
  type EnvironmentItem,
  type StepAssertion,
  type SuiteItem,
  type TestCaseItem,
  createSession,
  deleteCase,
  errorMessage,
  fetchAllCases,
  fetchAssetHealth,
  fetchCase,
  fetchChanges,
  fetchEnvironments,
  fetchSuites,
  runBatch,
  updateCase,
} from '../api';
import pageStyles from '../pages.module.less';
import styles from './assets.module.less';

type KindKey = 'functional' | 'ui' | 'api' | 'suite' | 'changes';
type FilterKey = 'all' | 'no_assert' | 'no_steps' | 'never_run' | 'failing';

const PAGE_SIZE = 20;

const KIND_TABS: Array<{ key: KindKey; label: string; hint: string }> = [
  { key: 'functional', label: '功能用例', hint: '自然语言步骤' },
  { key: 'ui', label: 'UI 用例', hint: '录制回放 / 结构化步骤' },
  { key: 'api', label: '接口用例', hint: 'api_spec 请求与断言' },
  { key: 'suite', label: '套件', hint: '用例集合' },
  { key: 'changes', label: '变更记录', hint: 'Harness 修改留痕' },
];

const FILTERS: Array<{ key: FilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'no_assert', label: '缺断言' },
  { key: 'no_steps', label: '缺步骤' },
  { key: 'never_run', label: '从未执行' },
  { key: 'failing', label: '近 7 天失败' },
];

const PRIORITY_OPTIONS = [
  { value: 'high', label: '高' },
  { value: 'medium', label: '中' },
  { value: 'low', label: '低' },
];

const API_ASSERTION_TYPES = ['status_code', 'jsonpath', 'header', 'body_contains', 'response_time'];
const UI_ASSERTION_TYPES = ['text_contains', 'heading_contains', 'url_contains', 'title_contains', 'element_visible', 'element_count'];
const CONDITION_OPTIONS = ['equals', 'contains', 'not_equals', 'gte', 'lte'];

const KIND_LABEL: Record<string, string> = { functional: '功能', ui: 'UI', api: '接口' };

function kindClass(kind: string): string {
  if (kind === 'api') return pageStyles.tagBlue;
  if (kind === 'ui') return pageStyles.tagViolet;
  return pageStyles.tagGreen;
}

function stepCountOf(c: TestCaseItem): number {
  if (c.case_kind === 'api') {
    const steps = c.api_spec && Array.isArray((c.api_spec as any).steps) ? (c.api_spec as any).steps : [];
    return steps.length;
  }
  return Array.isArray(c.steps) ? c.steps.length : 0;
}

function assertionCountOf(c: TestCaseItem): number {
  if (c.case_kind === 'api') {
    const steps = c.api_spec && Array.isArray((c.api_spec as any).steps) ? (c.api_spec as any).steps : [];
    return steps.reduce((n: number, s: any) => n + (Array.isArray(s.assertions) ? s.assertions.length : 0), 0);
  }
  return (c.steps || []).reduce((n, s) => n + (Array.isArray(s.assertions) ? s.assertions.length : 0), 0);
}

/* ───────────────────────── 断言编辑器 ───────────────────────── */

interface DraftAssertion {
  type: string;
  value?: string;
  expected?: string;
  condition?: string;
  expression?: string;
  raw: Record<string, any>;
}

interface DraftStep {
  description: string;
  assertions: DraftAssertion[];
  raw: CaseStep;
}

function toDraftAssertion(a: StepAssertion, api: boolean): DraftAssertion {
  return {
    type: String(a.type || (api ? 'status_code' : 'text_contains')),
    value: a.value != null ? String(a.value) : '',
    expected: a.expected != null ? String(a.expected) : '',
    condition: String(a.condition || 'equals'),
    expression: a.expression != null ? String(a.expression) : '',
    raw: { ...a },
  };
}

function cleanAssertion(a: DraftAssertion, api: boolean): Record<string, any> {
  if (api) {
    const out: Record<string, any> = {
      ...a.raw,
      type: a.type,
      expected: a.expected ?? '',
      condition: a.condition || 'equals',
      enable: a.raw.enable !== false,
    };
    if (a.expression != null && a.expression !== '') out.expression = a.expression;
    else delete out.expression;
    return out;
  }
  const out: Record<string, any> = { ...a.raw, type: a.type, value: a.value ?? '' };
  delete out.expected;
  delete out.condition;
  delete out.expression;
  return out;
}

function AssertionRows({
  assertions,
  api,
  onChange,
}: {
  assertions: DraftAssertion[];
  api: boolean;
  onChange: (next: DraftAssertion[]) => void;
}) {
  const types = api ? API_ASSERTION_TYPES : UI_ASSERTION_TYPES;
  const patch = (idx: number, p: Partial<DraftAssertion>) => {
    onChange(assertions.map((a, i) => (i === idx ? { ...a, ...p } : a)));
  };
  return (
    <div className={styles.assertList}>
      {assertions.map((a, idx) => (
        <div className={styles.assertRow} key={idx}>
          <Select
            size="small"
            value={a.type}
            options={types.map((t) => ({ label: t, value: t }))}
            onChange={(v) => patch(idx, { type: String(v) })}
            style={{ width: 150 }}
          />
          {api && a.type === 'jsonpath' ? (
            <Input
              size="small"
              value={a.expression || ''}
              placeholder="表达式，如 $.status"
              onChange={(v) => patch(idx, { expression: v })}
              style={{ width: 150 }}
            />
          ) : null}
          {api && a.type === 'header' ? (
            <Input
              size="small"
              value={a.expression || ''}
              placeholder="响应头，如 content-type"
              onChange={(v) => patch(idx, { expression: v })}
              style={{ width: 150 }}
            />
          ) : null}
          {api ? (
            <>
              <Select
                size="small"
                value={a.condition || 'equals'}
                options={CONDITION_OPTIONS.map((c) => ({ label: c, value: c }))}
                onChange={(v) => patch(idx, { condition: String(v) })}
                style={{ width: 108 }}
              />
              <Input
                size="small"
                value={a.expected ?? ''}
                placeholder="期望值"
                onChange={(v) => patch(idx, { expected: v })}
                style={{ flex: 1, minWidth: 120 }}
              />
            </>
          ) : (
            <Input
              size="small"
              value={a.value ?? ''}
              placeholder="期望文本 / 值"
              onChange={(v) => patch(idx, { value: v })}
              style={{ flex: 1, minWidth: 140 }}
            />
          )}
          <button
            type="button"
            className={styles.iconOnly}
            title="删除断言"
            onClick={() => onChange(assertions.filter((_, i) => i !== idx))}
          >
            <IconDelete />
          </button>
        </div>
      ))}
      <button
        type="button"
        className={styles.addLine}
        onClick={() =>
          onChange([
            ...assertions,
            {
              type: api ? 'status_code' : 'text_contains',
              value: '',
              expected: '',
              condition: 'equals',
              expression: '',
              raw: {},
            },
          ])
        }
      >
        <IconPlus /> 添加断言
      </button>
    </div>
  );
}

/* ───────────────────────── 用例编辑抽屉 ───────────────────────── */

interface CaseDrawerProps {
  caseId: number | null;
  projectId: number | null;
  onClose: () => void;
  onSaved: () => void;
}

function CaseDrawer({ caseId, projectId, onClose, onSaved }: CaseDrawerProps) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [rawCase, setRawCase] = useState<TestCaseItem | null>(null);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState('medium');
  const [tags, setTags] = useState('');
  const [steps, setSteps] = useState<DraftStep[]>([]);
  const [apiSpecText, setApiSpecText] = useState('');
  const [apiSpec, setApiSpec] = useState<any>(null);
  const [apiError, setApiError] = useState('');
  const [showRaw, setShowRaw] = useState(false);

  const isApi = rawCase?.case_kind === 'api';

  useEffect(() => {
    if (!caseId) {
      setRawCase(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setLoadError('');
    fetchCase(caseId)
      .then((c) => {
        if (cancelled) return;
        setRawCase(c);
        setName(c.name || '');
        setDescription(c.description || '');
        setPriority(c.priority || 'medium');
        setTags(c.tags || '');
        setSteps(
          (c.steps || []).map((s) => ({
            description: s.description || '',
            assertions: (Array.isArray(s.assertions) ? s.assertions : []).map((a) => toDraftAssertion(a, false)),
            raw: s,
          })),
        );
        const spec = c.case_kind === 'api' && c.api_spec && typeof c.api_spec === 'object' ? c.api_spec : null;
        setApiSpec(spec);
        setApiSpecText(spec ? JSON.stringify(spec, null, 2) : '');
        setApiError('');
        setShowRaw(false);
      })
      .catch((e) => {
        if (!cancelled) setLoadError(errorMessage(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [caseId]);

  const onApiText = (text: string) => {
    setApiSpecText(text);
    try {
      const parsed = JSON.parse(text);
      setApiSpec(parsed);
      setApiError('');
    } catch (e: any) {
      setApiError(`JSON 解析失败：${e?.message || '格式错误'}`);
    }
  };

  const syncApiText = (next: any) => {
    setApiSpec(next);
    setApiSpecText(JSON.stringify(next, null, 2));
    setApiError('');
  };

  const patchApiAssertions = (stepIdx: number, next: DraftAssertion[]) => {
    const base = apiSpec && typeof apiSpec === 'object' ? JSON.parse(JSON.stringify(apiSpec)) : { steps: [] };
    const apiSteps = Array.isArray(base.steps) ? base.steps : [];
    if (!apiSteps[stepIdx]) return;
    apiSteps[stepIdx].assertions = next.map((a) => cleanAssertion(a, true));
    syncApiText({ ...base, steps: apiSteps });
  };

  const save = async () => {
    if (!rawCase || !caseId) return;
    const trimmed = name.trim();
    if (!trimmed) {
      Message.warning('用例名称不能为空');
      return;
    }
    setSaving(true);
    try {
      if (isApi) {
        let spec = apiSpec;
        try {
          spec = JSON.parse(apiSpecText);
        } catch {
          Message.error('api_spec JSON 无法解析，请修正后再保存');
          setSaving(false);
          return;
        }
        if (!spec || typeof spec !== 'object') {
          Message.error('api_spec 必须是 JSON 对象');
          setSaving(false);
          return;
        }
        await updateCase(caseId, {
          name: trimmed,
          description: description || null,
          priority,
          tags: tags || null,
          case_kind: 'api',
          steps: [],
          api_spec: spec,
        });
      } else {
        const payloadSteps = steps.map((s, i) => {
          const raw = s.raw || {};
          const out: Record<string, any> = {
            step_order: i + 1,
            description: (s.description || '').trim() || `步骤 ${i + 1}`,
            assertions: s.assertions.map((a) => cleanAssertion(a, false)),
          };
          if (raw.parsed_result != null) out.parsed_result = raw.parsed_result;
          if (raw.retry_max != null) out.retry_max = raw.retry_max;
          if (raw.retry_delay != null) out.retry_delay = raw.retry_delay;
          if (raw.structured_step != null) out.structured_step = raw.structured_step;
          if (raw.cacheable === false) out.cacheable = false;
          if (raw.learned_locator != null) out.learned_locator = raw.learned_locator;
          if (raw.healed_selector != null) out.healed_selector = raw.healed_selector;
          return out;
        });
        await updateCase(caseId, {
          name: trimmed,
          description: description || null,
          priority,
          tags: tags || null,
          case_kind: rawCase.case_kind,
          steps: payloadSteps,
        });
      }
      Message.success('用例已保存，变更已留痕');
      onSaved();
      onClose();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Drawer
      visible={Boolean(caseId)}
      width={760}
      title={rawCase ? `编辑用例 #${rawCase.id} · ${rawCase.name}` : '编辑用例'}
      onCancel={onClose}
      unmountOnExit
    >
      {loading ? (
        <LoadingBlock text="正在读取用例…" />
      ) : loadError ? (
        <div className={pageStyles.errorBox}>
          <span>{loadError}</span>
          <button type="button" onClick={onClose}>关闭</button>
        </div>
      ) : rawCase ? (
        <div className={styles.drawerBody}>
          <div className={styles.formGrid}>
            <label className={styles.field}>
              <span className={styles.fieldLabel}>名称</span>
              <Input value={name} onChange={setName} maxLength={255} showWordLimit />
            </label>
            <label className={styles.field}>
              <span className={styles.fieldLabel}>描述</span>
              <Input.TextArea value={description} onChange={setDescription} autoSize={{ minRows: 2, maxRows: 5 }} placeholder="这个用例验证什么？" />
            </label>
            <div className={styles.formRow}>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>优先级</span>
                <Select value={priority} options={PRIORITY_OPTIONS} onChange={(v) => setPriority(String(v))} />
              </label>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>标签</span>
                <Input value={tags} onChange={setTags} placeholder="如：冒烟,登录,回归" />
              </label>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>类型</span>
                <span className={`${pageStyles.tag} ${kindClass(rawCase.case_kind)}`}>{KIND_LABEL[rawCase.case_kind] || rawCase.case_kind}</span>
              </label>
            </div>
          </div>

          {isApi ? (
            <div className={styles.section}>
              <div className={styles.sectionHead}>
                <div>
                  <div className={styles.sectionTitle}>接口断言</div>
                  <div className={styles.sectionSub}>按 api_spec 的步骤编辑断言；也可在下方直接改完整 JSON。</div>
                </div>
              </div>
              {apiError ? <div className={styles.inlineWarn}>{apiError}</div> : null}
              {apiSpec && Array.isArray(apiSpec.steps) && apiSpec.steps.length ? (
                apiSpec.steps.map((apiStep: any, si: number) => (
                  <div className={styles.apiStepBox} key={si}>
                    <div className={styles.apiStepHead}>
                      <span className={styles.methodTag}>{String(apiStep.method || 'GET').toUpperCase()}</span>
                      <span className={styles.apiStepPath}>{apiStep.path || apiStep.url || '(未设置路径)'}</span>
                      <span className={styles.muted}>{apiStep.name || `步骤 ${si + 1}`}</span>
                    </div>
                    <AssertionRows
                      api
                      assertions={(Array.isArray(apiStep.assertions) ? apiStep.assertions : []).map((a: StepAssertion) => toDraftAssertion(a, true))}
                      onChange={(next) => patchApiAssertions(si, next)}
                    />
                  </div>
                ))
              ) : (
                <div className={styles.muted}>该接口用例暂无步骤；请在下方 JSON 中添加 steps。</div>
              )}
              <button type="button" className={styles.addLine} onClick={() => setShowRaw((v) => !v)}>
                {showRaw ? '收起原始 api_spec' : '编辑原始 api_spec（高级）'}
              </button>
              {showRaw ? (
                <Input.TextArea
                  value={apiSpecText}
                  onChange={onApiText}
                  autoSize={{ minRows: 8, maxRows: 22 }}
                  className={styles.codeArea}
                  placeholder='{"steps":[{"method":"GET","path":"/health","assertions":[{"type":"status_code","expected":"200"}]}]}'
                />
              ) : null}
            </div>
          ) : (
            <div className={styles.section}>
              <div className={styles.sectionHead}>
                <div>
                  <div className={styles.sectionTitle}>步骤与断言</div>
                  <div className={styles.sectionSub}>修改描述或断言不会破坏已录制的结构化步骤；删除步骤会移除对应录制动作。</div>
                </div>
                <button
                  type="button"
                  className={pageStyles.actionBtn}
                  onClick={() =>
                    setSteps((prev) => [...prev, { description: '', assertions: [], raw: {} }])
                  }
                >
                  <IconPlus /> 添加步骤
                </button>
              </div>
              {steps.length === 0 ? <div className={styles.muted}>暂无步骤，点击「添加步骤」。</div> : null}
              {steps.map((step, idx) => (
                <div className={styles.stepBox} key={idx}>
                  <div className={styles.stepHead}>
                    <span className={styles.stepNo}>{idx + 1}</span>
                    <Input
                      value={step.description}
                      placeholder="步骤描述（必填）"
                      onChange={(v) =>
                        setSteps((prev) => prev.map((s, i) => (i === idx ? { ...s, description: v } : s)))
                      }
                    />
                    <button
                      type="button"
                      className={styles.iconOnly}
                      title="删除步骤"
                      onClick={() => setSteps((prev) => prev.filter((_, i) => i !== idx))}
                    >
                      <IconDelete />
                    </button>
                  </div>
                  <div className={styles.stepMeta}>
                    {step.raw?.structured_step ? <span className={styles.chipMini}>含结构化动作</span> : null}
                    {step.raw?.parsed_result ? <span className={styles.muted}>预期：{String(step.raw.parsed_result).slice(0, 60)}</span> : null}
                  </div>
                  <AssertionRows
                    api={false}
                    assertions={step.assertions}
                    onChange={(next) =>
                      setSteps((prev) => prev.map((s, i) => (i === idx ? { ...s, assertions: next } : s)))
                    }
                  />
                </div>
              ))}
            </div>
          )}

          <div className={styles.drawerFoot}>
            <button type="button" className={pageStyles.actionBtn} onClick={onClose}>取消</button>
            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`} disabled={saving} onClick={save}>
              {saving ? '保存中…' : '保存并留痕'}
            </button>
          </div>
        </div>
      ) : null}
    </Drawer>
  );
}

/* ───────────────────────── 新建用例 ───────────────────────── */

const NEW_API_SPEC = {
  steps: [
    {
      name: '步骤 1',
      method: 'GET',
      path: '/health',
      headers: {},
      params: {},
      body: { type: 'none' },
      assertions: [{ name: '状态码', type: 'status_code', enable: true, expected: '200', condition: 'equals' }],
    },
  ],
};

function NewCaseModal({
  visible,
  projectId,
  onClose,
  onCreated,
}: {
  visible: boolean;
  projectId: number | null;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [kind, setKind] = useState<'functional' | 'ui' | 'api'>('functional');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [stepText, setStepText] = useState('');
  const [apiText, setApiText] = useState(JSON.stringify(NEW_API_SPEC, null, 2));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (visible) {
      setKind('functional');
      setName('');
      setDescription('');
      setStepText('');
      setApiText(JSON.stringify(NEW_API_SPEC, null, 2));
    }
  }, [visible]);

  const submit = async () => {
    if (!projectId) return;
    if (!name.trim()) {
      Message.warning('请填写用例名称');
      return;
    }
    setSaving(true);
    try {
      const payload: Record<string, any> = {
        project_id: projectId,
        name: name.trim(),
        description: description || null,
        case_kind: kind,
        priority: 'medium',
        steps: [],
      };
      if (kind === 'api') {
        let spec: any;
        try {
          spec = JSON.parse(apiText);
        } catch {
          Message.error('api_spec JSON 解析失败');
          setSaving(false);
          return;
        }
        payload.api_spec = spec;
      } else {
        const text = stepText.trim() || '打开页面并验证页面可访问';
        payload.steps = [{ step_order: 1, description: text, assertions: [] }];
      }
      const { apiPost } = await import('../api');
      await apiPost('/api/testcases/', payload);
      Message.success('用例已创建');
      onCreated();
      onClose();
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      visible={visible}
      title="新建用例"
      onCancel={onClose}
      onOk={submit}
      okText="创建用例"
      cancelText="取消"
      confirmLoading={saving}
      unmountOnExit
      style={{ width: 620 }}
    >
      <div className={styles.modalBody}>
        <div className={styles.formRow}>
          <label className={styles.field}>
            <span className={styles.fieldLabel}>类型</span>
            <Select
              value={kind}
              options={[
                { value: 'functional', label: '功能用例' },
                { value: 'ui', label: 'UI 用例' },
                { value: 'api', label: '接口用例' },
              ]}
              onChange={(v) => setKind(v as any)}
            />
          </label>
          <label className={`${styles.field} ${styles.flex1}`}>
            <span className={styles.fieldLabel}>名称</span>
            <Input value={name} onChange={setName} placeholder="如：健康检查接口返回 200" maxLength={255} />
          </label>
        </div>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>描述</span>
          <Input value={description} onChange={setDescription} placeholder="可选" />
        </label>
        {kind === 'api' ? (
          <label className={styles.field}>
            <span className={styles.fieldLabel}>api_spec（JSON，保存时会校验）</span>
            <Input.TextArea value={apiText} onChange={setApiText} autoSize={{ minRows: 8, maxRows: 18 }} className={styles.codeArea} />
          </label>
        ) : (
          <label className={styles.field}>
            <span className={styles.fieldLabel}>首个步骤描述</span>
            <Input.TextArea value={stepText} onChange={setStepText} autoSize={{ minRows: 2, maxRows: 5 }} placeholder="如：打开 /health 并确认页面返回 ok" />
          </label>
        )}
        <div className={styles.modalHint}>创建后可在「用例资产」中让 Harness 补充断言，或直接手工编辑。</div>
      </div>
    </Modal>
  );
}

/* ───────────────────────── 主页面 ───────────────────────── */

export default function AssetsPage() {
  const { projectId, navigate, refreshOverview } = useHarness();
  const history = useHistory();
  const location = useLocation();

  const [cases, setCases] = useState<TestCaseItem[]>([]);
  const [suites, setSuites] = useState<SuiteItem[]>([]);
  const [health, setHealth] = useState<AssetHealth | null>(null);
  const [envs, setEnvs] = useState<EnvironmentItem[]>([]);
  const [envId, setEnvId] = useState<number | null>(null);
  const [changes, setChanges] = useState<ChangeItem[]>([]);
  const [changeMap, setChangeMap] = useState<Record<number, ChangeItem[]>>({});
  const [changesLoaded, setChangesLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const [kindTab, setKindTab] = useState<KindKey>('functional');
  const [filter, setFilter] = useState<FilterKey>('all');
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number[]>([]);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [digestKey, setDigestKey] = useState(0);
  const [editCaseId, setEditCaseId] = useState<number | null>(null);
  const [newOpen, setNewOpen] = useState(false);
  const [rawChange, setRawChange] = useState<ChangeItem | null>(null);

  const queryApplied = useRef(false);

  const load = useCallback(async (silent = false) => {
    if (!projectId) {
      setCases([]);
      setSuites([]);
      setHealth(null);
      setChanges([]);
      setChangeMap({});
      return;
    }
    if (!silent) setLoading(true);
    setError('');
    try {
      const [allCases, h, envList, suiteList] = await Promise.all([
        fetchAllCases(projectId),
        fetchAssetHealth(projectId).catch(() => null),
        fetchEnvironments(projectId).catch(() => [] as EnvironmentItem[]),
        fetchSuites(projectId).catch(() => [] as SuiteItem[]),
      ]);
      setCases(allCases);
      setHealth(h);
      setEnvs(envList);
      setSuites(suiteList);
      setEnvId((prev) => {
        if (prev != null) return prev;
        const def = envList.find((e) => e.is_default) || envList[0];
        return def ? def.id : null;
      });
      try {
        const ch = await fetchChanges({ entity_type: 'case', project_id: projectId, limit: 200 });
        const items = ch.items || [];
        setChanges(items);
        const map: Record<number, ChangeItem[]> = {};
        for (const it of items) {
          const eid = Number(it.entity_id);
          if (!Number.isNaN(eid)) (map[eid] ||= []).push(it);
        }
        setChangeMap(map);
      } catch {
        setChanges([]);
        setChangeMap({});
      } finally {
        setChangesLoaded(true);
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [projectId]);

  useEffect(() => {
    setKindTab('functional');
    setFilter('all');
    setKeyword('');
    setPage(1);
    setSelected([]);
    setChangesLoaded(false);
    queryApplied.current = false;
    load();
  }, [load]);

  /* 处理首页/外壳带来的查询参数：?filter=no_assert&tab=assertions / ?tab=changes / ?case=805 / ?session= */
  useEffect(() => {
    if (!projectId || queryApplied.current) return;
    const q = new URLSearchParams(location.search);
    const f = q.get('filter');
    const t = q.get('tab');
    const cid = q.get('case');
    const sid = q.get('session');
    let applied = false;
    if (t === 'changes') {
      setKindTab('changes');
      applied = true;
    } else if (t === 'assertions' || f === 'no_assert') {
      setKindTab('functional');
      setFilter('no_assert');
      applied = true;
    } else if (f === 'never_run') {
      setFilter('never_run');
      applied = true;
    } else if (f === 'failing') {
      setFilter('failing');
      applied = true;
    }
    if (cid && /^\d+$/.test(cid)) {
      setEditCaseId(Number(cid));
      applied = true;
    }
    if (sid) {
      setSessionId(sid);
      applied = true;
    }
    if (applied) queryApplied.current = true;
  }, [projectId, location.search]);

  const askHarness = async (goal: string, context?: Record<string, any>) => {
    if (!projectId) {
      Message.warning('请先选择项目');
      return;
    }
    setBusy(true);
    try {
      const s = await createSession({
        goal,
        project_id: projectId,
        surface: 'assets',
        context: { project_id: projectId, ...(context || {}) },
        auto_start: true,
      });
      setSessionId(s.id);
      Message.success('已交给 Harness，正在自主执行…');
      refreshOverview();
      load(true);
    } catch (e) {
      Message.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const handleChanged = useCallback(() => {
    load(true);
    refreshOverview();
    setDigestKey((k) => k + 1);
    setSelected([]);
  }, [load, refreshOverview]);

  const kindCounts = useMemo(() => {
    const counts: Record<string, number> = { functional: 0, ui: 0, api: 0 };
    for (const c of cases) counts[c.case_kind] = (counts[c.case_kind] || 0) + 1;
    return counts;
  }, [cases]);

  const neverRunSet = useMemo(() => new Set<number>(health?.never_run_ids || []), [health]);
  const failingMap = useMemo(() => {
    const m = new Map<number, { failed_count: number; last_failed_at?: string | null }>();
    for (const f of health?.recently_failing_cases || []) m.set(f.case_id, f);
    return m;
  }, [health]);

  const kindCases = useMemo(() => {
    if (kindTab === 'suite' || kindTab === 'changes') return [];
    return cases.filter((c) => c.case_kind === kindTab);
  }, [cases, kindTab]);

  const filterCounts = useMemo(() => {
    return {
      all: kindCases.length,
      no_assert: kindCases.filter((c) => assertionCountOf(c) === 0).length,
      no_steps: kindCases.filter((c) => stepCountOf(c) === 0).length,
      never_run: kindCases.filter((c) => neverRunSet.has(c.id)).length,
      failing: kindCases.filter((c) => failingMap.has(c.id)).length,
    } as Record<FilterKey, number>;
  }, [kindCases, neverRunSet, failingMap]);

  const filteredCases = useMemo(() => {
    let list = kindCases;
    if (filter === 'no_assert') list = list.filter((c) => assertionCountOf(c) === 0);
    else if (filter === 'no_steps') list = list.filter((c) => stepCountOf(c) === 0);
    else if (filter === 'never_run') list = list.filter((c) => neverRunSet.has(c.id));
    else if (filter === 'failing') list = list.filter((c) => failingMap.has(c.id));
    const kw = keyword.trim().toLowerCase();
    if (kw) {
      list = list.filter((c) => {
        const hay = `${c.id} ${c.name} ${c.description || ''} ${c.tags || ''} ${c.project_case_number || ''}`.toLowerCase();
        return hay.includes(kw);
      });
    }
    return list;
  }, [kindCases, filter, keyword, neverRunSet, failingMap]);

  const filteredSuites = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    if (!kw) return suites;
    return suites.filter((s) => `${s.id} ${s.name} ${s.description || ''}`.toLowerCase().includes(kw));
  }, [suites, keyword]);

  const filteredChanges = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    if (!kw) return changes;
    return changes.filter((c) => `${c.entity_id} ${c.entity_label || ''} ${c.summary || ''} ${c.action || ''}`.toLowerCase().includes(kw));
  }, [changes, keyword]);

  useEffect(() => {
    setPage(1);
    setSelected([]);
  }, [kindTab, filter, keyword]);

  const pagedCases = useMemo(
    () => filteredCases.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    [filteredCases, page],
  );

  const handleRunOne = async (c: TestCaseItem) => {
    try {
      const res = await runBatch({ case_ids: [c.id], environment_id: envId, concurrency: 1 });
      Message.success(`已提交执行：批次 #${res.batch_id ?? '—'}`);
      refreshOverview();
      load(true);
    } catch (e) {
      Message.error(errorMessage(e));
    }
  };

  const handleBatchRun = async () => {
    if (!selected.length) return;
    try {
      const res = await runBatch({ case_ids: selected, environment_id: envId, concurrency: Math.min(4, selected.length) });
      Message.success(`已提交执行：批次 #${res.batch_id ?? '—'}，共 ${selected.length} 条`);
      setSelected([]);
      refreshOverview();
      load(true);
    } catch (e) {
      Message.error(errorMessage(e));
    }
  };

  const handleDelete = async (c: TestCaseItem) => {
    try {
      await deleteCase(c.id);
      Message.success(`已删除用例 #${c.id}`);
      load(true);
      refreshOverview();
    } catch (e) {
      Message.error(errorMessage(e));
    }
  };

  const askAboutSelected = (action: 'assertions' | 'locators') => {
    if (!selected.length) return;
    const ids = selected.join(', ');
    if (action === 'assertions') {
      void askHarness(
        `请为选中的用例（ID: ${ids}）检查并补充缺失断言。先读取用例详情与断言，提出修改计划；实际修改前会走审批。`,
        { selected_ids: selected, action: 'add_assertions' },
      );
    } else {
      void askHarness(
        `请检查选中的用例（ID: ${ids}）的定位器与步骤稳定性；如发现重复按钮或脆弱定位，请先说明问题与修改计划，再通过工具修正并留痕。`,
        { selected_ids: selected, action: 'fix_locators' },
      );
    }
  };

  const handleSelectAll = () => {
    const ids = pagedCases.map((c) => c.id);
    setSelected((prev) => {
      const allSelected = ids.length > 0 && ids.every((id) => prev.includes(id));
      if (allSelected) return prev.filter((id) => !ids.includes(id));
      return Array.from(new Set([...prev, ...ids]));
    });
  };

  const caseColumns: any[] = [
    {
      title: '用例',
      dataIndex: 'name',
      width: 330,
      render: (_: any, r: TestCaseItem) => (
        <div className={styles.caseCell}>
          <div className={styles.caseTitle}>
            <span className={styles.caseId}>#{r.id}</span>
            <span className={styles.caseName} title={r.name}>{r.name}</span>
          </div>
          <div className={styles.caseMeta}>
            {r.project_case_number ? `编号 ${r.project_case_number}` : ''}
            {r.tags ? `${r.project_case_number ? ' · ' : ''}${r.tags}` : ''}
            {!r.project_case_number && !r.tags && (r.description || '—')}
          </div>
        </div>
      ),
    },
    {
      title: '类型',
      dataIndex: 'case_kind',
      width: 74,
      render: (_: any, r: TestCaseItem) => (
        <span className={`${pageStyles.tag} ${kindClass(r.case_kind)}`}>{KIND_LABEL[r.case_kind] || r.case_kind}</span>
      ),
    },
    {
      title: '覆盖',
      width: 150,
      render: (_: any, r: TestCaseItem) => {
        const sc = stepCountOf(r);
        const ac = assertionCountOf(r);
        return (
          <div className={styles.coverCell}>
            <span className={pageStyles.mono}>{sc} 步 / {ac} 断言</span>
            <div className={pageStyles.tags}>
              {ac === 0 ? <span className={`${pageStyles.tag} ${pageStyles.tagAmber}`}>缺断言</span> : null}
              {sc === 0 ? <span className={`${pageStyles.tag} ${pageStyles.tagSlate}`}>缺步骤</span> : null}
            </div>
          </div>
        );
      },
    },
    {
      title: '质量',
      width: 150,
      render: (_: any, r: TestCaseItem) => {
        const failing = failingMap.get(r.id);
        const never = neverRunSet.has(r.id);
        if (!failing && !never) return <span className={pageStyles.muted}>—</span>;
        return (
          <div className={pageStyles.tags}>
            {failing ? (
              <Tooltip content={`最近失败 ${failing.failed_count} 次${failing.last_failed_at ? `，最近 ${failing.last_failed_at}` : ''}`}>
                <span className={`${pageStyles.tag} ${pageStyles.tagRed}`}>近 7 天失败 {failing.failed_count}</span>
              </Tooltip>
            ) : null}
            {never ? <span className={`${pageStyles.tag} ${pageStyles.tagSlate}`}>未执行</span> : null}
          </div>
        );
      },
    },
    {
      title: '来源',
      width: 104,
      render: (_: any, r: TestCaseItem) =>
        changesLoaded ? (
          <ProvenanceBadge entityType="case" entityId={r.id} projectId={projectId} changes={changeMap[r.id] || []} />
        ) : (
          <span className={pageStyles.muted}>…</span>
        ),
    },
    {
      title: '操作',
      width: 232,
      render: (_: any, r: TestCaseItem) => (
        <div className={styles.rowActions}>
          <Tooltip content="交给 Harness 检查/修改">
            <button
              type="button"
              className={pageStyles.actionBtn}
              onClick={() =>
                void askHarness(
                  `请查看用例 #${r.id}「${r.name}」：读取详情与断言，指出问题并给出 1-2 条改进建议；如需修改，先给出计划并等待审批。`,
                  { case_id: r.id },
                )
              }
            >
              <IconRobot /> 问 Harness
            </button>
          </Tooltip>
          <Tooltip content="提交执行">
            <button type="button" className={pageStyles.actionBtn} onClick={() => void handleRunOne(r)}>
              <IconThunderbolt />
            </button>
          </Tooltip>
          <Tooltip content="手工编辑">
            <button type="button" className={pageStyles.actionBtn} onClick={() => setEditCaseId(r.id)}>
              <IconEdit />
            </button>
          </Tooltip>
          <Popconfirm
            title={`确定删除用例 #${r.id}「${r.name}」？`}
            content="删除后不可恢复，相关轮次快照会保留用例名。"
            okText="删除"
            cancelText="取消"
            onOk={() => handleDelete(r)}
          >
            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionDanger}`} title="删除用例">
              <IconDelete />
            </button>
          </Popconfirm>
        </div>
      ),
    },
  ];

  const suiteColumns: any[] = [
    {
      title: '套件',
      dataIndex: 'name',
      render: (_: any, r: SuiteItem) => (
        <div className={styles.caseCell}>
          <div className={styles.caseTitle}>
            <span className={styles.caseId}>#{r.id}</span>
            <span className={styles.caseName}>{r.name}</span>
          </div>
          <div className={styles.caseMeta}>{r.description || '—'}</div>
        </div>
      ),
    },
    {
      title: '用例数',
      width: 90,
      render: (_: any, r: SuiteItem) => (
        <span className={pageStyles.mono}>{r.case_count ?? (Array.isArray(r.case_ids) ? r.case_ids.length : 0)}</span>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 150,
      render: (v: string) => <span className={pageStyles.muted}>{v ? String(v).replace('T', ' ').slice(0, 16) : '—'}</span>,
    },
    {
      title: '操作',
      width: 150,
      render: (_: any, r: SuiteItem) => (
        <button
          type="button"
          className={pageStyles.actionBtn}
          onClick={() =>
            void askHarness(
              `请查看套件 #${r.id}「${r.name}」中的用例，评估覆盖缺口，并给出补充或执行建议；如需改动请先说明计划。`,
              { suite_id: r.id },
            )
          }
        >
          <IconRobot /> 问 Harness
        </button>
      ),
    },
  ];

  const changeColumns: any[] = [
    {
      title: '时间',
      dataIndex: 'created_at',
      width: 150,
      render: (v: string) => <span className={pageStyles.muted}>{v ? String(v).replace('T', ' ').slice(0, 16) : '—'}</span>,
    },
    {
      title: '对象',
      width: 210,
      render: (_: any, r: ChangeItem) => (
        <div className={styles.caseCell}>
          <div className={styles.caseTitle}>
            <span className={styles.caseId}>#{r.entity_id}</span>
            <span className={styles.caseName}>{r.entity_label || r.entity_type || '用例'}</span>
          </div>
          <div className={styles.caseMeta}>{r.action || 'update'}</div>
        </div>
      ),
    },
    {
      title: '摘要',
      dataIndex: 'summary',
      render: (v: string) => <span className={styles.changeSummary}>{v || '—'}</span>,
    },
    {
      title: '会话',
      width: 130,
      render: (_: any, r: ChangeItem) =>
        r.session_id ? (
          <button type="button" className={styles.linkBtn} onClick={() => setSessionId(r.session_id || null)}>
            {String(r.session_id).slice(0, 10)}…
          </button>
        ) : (
          <span className={pageStyles.muted}>—</span>
        ),
    },
    {
      title: '详情',
      width: 74,
      render: (_: any, r: ChangeItem) => (
        <button type="button" className={pageStyles.actionBtn} onClick={() => setRawChange(r)}>
          查看
        </button>
      ),
    },
  ];

  const currentTotal =
    kindTab === 'suite' ? filteredSuites.length : kindTab === 'changes' ? filteredChanges.length : filteredCases.length;

  return (
    <div className={pageStyles.page}>
      <div className={pageStyles.inner}>
        <div className={pageStyles.pageHead}>
          <div>
            <div className={pageStyles.eyebrow}>CASE ASSETS</div>
            <h1 className={pageStyles.title}>用例资产</h1>
            <p className={pageStyles.sub}>
              看清每个用例的步骤、断言与历史质量，再让 Harness 补断言、修定位器或直接跑起来。
            </p>
          </div>
          <div className={pageStyles.headActions}>
            <button
              type="button"
              className={pageStyles.actionBtn}
              onClick={() => {
                setRefreshing(true);
                load(true);
              }}
              disabled={loading}
            >
              <IconRefresh className={refreshing ? styles.spinning : ''} /> 刷新
            </button>
            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`} onClick={() => setNewOpen(true)}>
              <IconPlus /> 新建用例
            </button>
          </div>
        </div>

        <AiDigest surface="assets" refreshKey={digestKey} />

        <div className={styles.healthRow}>
          {[
            { key: 'all' as FilterKey, label: '用例总数', value: health?.total ?? cases.length, sub: '全部用例', tone: 'blue' },
            { key: 'no_assert' as FilterKey, label: '缺断言', value: health?.cases_without_assertions ?? 0, sub: '步骤无断言', tone: 'amber' },
            { key: 'no_steps' as FilterKey, label: '缺步骤', value: health?.cases_without_steps ?? 0, sub: '无法执行', tone: 'amber' },
            { key: 'never_run' as FilterKey, label: '从未执行', value: health?.never_run ?? 0, sub: '尚未跑过', tone: 'slate' },
            { key: 'failing' as FilterKey, label: '近 7 天失败', value: health?.recently_failing ?? 0, sub: '需要关注', tone: 'red' },
          ].map((card) => (
            <button
              key={card.key}
              type="button"
              className={`${styles.healthCard} ${filter === card.key && kindTab !== 'suite' && kindTab !== 'changes' ? styles.healthCardActive : ''}`}
              onClick={() => {
                if (kindTab === 'suite' || kindTab === 'changes') setKindTab('functional');
                setFilter(card.key);
              }}
            >
              <span className={styles.healthLabel}>{card.label}</span>
              <span className={`${styles.healthValue} ${styles[`health_${card.tone}`] || ''}`}>{card.value}</span>
              <span className={styles.healthSub}>{card.sub}</span>
            </button>
          ))}
        </div>

        <div className={pageStyles.card}>
          <HarnessBar
            surface="assets"
            busy={busy}
            placeholder="描述要 Harness 做的事：例如「给所有缺断言的接口用例补上状态码断言」「检查登录用例的定位器」…"
            examples={[
              { label: '补断言', text: '检查当前项目里缺断言的用例，先给出计划，再为接口用例补上状态码断言。' },
              { label: '查失败', text: '分析最近 7 天失败的用例，找出共同原因并给出修复建议。' },
              { label: '改定位器', text: '检查 UI 用例的定位器是否唯一稳定，先说明问题再修改。' },
            ]}
            onRun={(text) => askHarness(text, { surface: 'assets' })}
          >
            <div className={styles.barHint}>
              <IconRobot /> 修改会先进入审批；证据与变更都会留痕。
            </div>
          </HarnessBar>
        </div>

        <div className={styles.tabBar}>
          {KIND_TABS.map((tab) => {
            const count =
              tab.key === 'suite' ? suites.length : tab.key === 'changes' ? changes.length : kindCounts[tab.key] || 0;
            return (
              <button
                key={tab.key}
                type="button"
                className={`${styles.kindTab} ${kindTab === tab.key ? styles.kindTabActive : ''}`}
                onClick={() => setKindTab(tab.key)}
              >
                <span className={styles.kindTabLabel}>{tab.label}</span>
                <span className={styles.kindTabCount}>{count}</span>
              </button>
            );
          })}
          <div className={styles.tabSpacer} />
          {kindTab !== 'suite' && kindTab !== 'changes' ? (
            <div className={styles.filterChips}>
              {FILTERS.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`${pageStyles.chip} ${filter === f.key ? pageStyles.chipActive : ''} ${f.key === 'failing' ? pageStyles.chipDanger : ''}`}
                  onClick={() => setFilter(f.key)}
                >
                  {f.label} <b>{filterCounts[f.key] ?? 0}</b>
                </button>
              ))}
            </div>
          ) : null}
        </div>

        <div className={pageStyles.toolbar}>
          <Input
            prefix={<IconSearch />}
            allowClear
            value={keyword}
            onChange={setKeyword}
            placeholder={kindTab === 'changes' ? '搜索变更摘要 / 用例…' : '搜索名称、编号、标签…'}
            style={{ width: 250 }}
          />
          {kindTab !== 'suite' && kindTab !== 'changes' ? (
            <Select
              size="small"
              value={envId ?? undefined}
              placeholder="执行环境"
              allowClear
              onChange={(v) => setEnvId(v == null ? null : Number(v))}
              style={{ width: 170 }}
            >
              {envs.map((e) => (
                <Select.Option key={e.id} value={e.id}>
                  {e.name}
                </Select.Option>
              ))}
            </Select>
          ) : null}
          <div className={pageStyles.toolbarSpacer} />
          {kindTab !== 'suite' && kindTab !== 'changes' ? (
            <div className={styles.selectionTools}>
              <button type="button" className={pageStyles.actionBtn} onClick={handleSelectAll} disabled={!pagedCases.length}>
                {pagedCases.length > 0 && pagedCases.every((c) => selected.includes(c.id)) ? '取消本页' : '选择本页'}
              </button>
              {selected.length > 0 ? (
                <span className={pageStyles.muted}>已选 {selected.length} 条</span>
              ) : (
                <span className={pageStyles.muted}>勾选用例后可批量交办</span>
              )}
            </div>
          ) : null}
        </div>

        {selected.length > 0 && kindTab !== 'suite' && kindTab !== 'changes' ? (
          <div className={pageStyles.batchBar}>
            <span className={pageStyles.batchCount}>{selected.length}</span>
            <span className={pageStyles.batchLabel}>条用例已选中</span>
            <button type="button" className={pageStyles.actionBtn} onClick={() => askAboutSelected('assertions')} disabled={busy}>
              <IconRobot /> 让 Harness 补断言
            </button>
            <button type="button" className={pageStyles.actionBtn} onClick={() => askAboutSelected('locators')} disabled={busy}>
              <IconRobot /> 让 Harness 改定位器
            </button>
            <button type="button" className={pageStyles.actionBtn} onClick={() => history.push(`/harness/execution?cases=${selected.join(',')}`)}>
              <IconThunderbolt /> 加入执行中心
            </button>
            <button type="button" className={`${pageStyles.actionBtn} ${pageStyles.actionPrimary}`} onClick={() => void handleBatchRun()}>
              <IconThunderbolt /> 批量运行
            </button>
            <div className={pageStyles.batchSpacer} />
            <button type="button" className={styles.linkBtn} onClick={() => setSelected([])}>
              清空选择
            </button>
          </div>
        ) : null}

        {error ? (
          <div className={pageStyles.errorBox}>
            <span>{error}</span>
            <button type="button" onClick={() => load()}>重试</button>
          </div>
        ) : null}

        {!projectId ? (
          <div className={pageStyles.card}>
            <EmptyState icon="🧭" title="还没有选择项目" desc="在顶部选择项目后，这里会展示项目的用例资产与质量缺口。" />
          </div>
        ) : loading && !cases.length ? (
          <div className={pageStyles.card}>
            <LoadingBlock text="正在读取用例资产…" />
          </div>
        ) : kindTab === 'suite' ? (
          <div className={pageStyles.tableCard}>
            {filteredSuites.length ? (
              <Table columns={suiteColumns} data={filteredSuites} rowKey="id" pagination={false} />
            ) : (
              <div className={pageStyles.emptyWrap}>
                <EmptyState icon="📦" title="暂无套件" desc="套件在「测试资产 → 测试用例」里维护；创建后 Harness 可帮你检查覆盖。" />
              </div>
            )}
          </div>
        ) : kindTab === 'changes' ? (
          <div className={pageStyles.tableCard}>
            {filteredChanges.length ? (
              <Table columns={changeColumns} data={filteredChanges} rowKey={(r: ChangeItem) => String(r.id)} pagination={false} />
            ) : (
              <div className={pageStyles.emptyWrap}>
                <EmptyState icon="🧾" title="暂无变更记录" desc="Harness 修改用例后会在这里留痕，包含修改前后与所属会话。" />
              </div>
            )}
          </div>
        ) : filteredCases.length === 0 ? (
          <div className={pageStyles.card}>
            <EmptyState
              icon="🗂️"
              title={keyword || filter !== 'all' ? '没有符合条件的用例' : '这个分类下还没有用例'}
              desc={
                keyword || filter !== 'all'
                  ? '试试清空搜索或切换筛选；也可以直接让 Harness 帮你梳理缺口。'
                  : '可以在右上角新建用例，或让 Harness 从需求/页面生成用例。'
              }
              action={
                keyword || filter !== 'all' ? (
                  <button
                    type="button"
                    className={pageStyles.actionBtn}
                    onClick={() => {
                      setKeyword('');
                      setFilter('all');
                    }}
                  >
                    清空筛选
                  </button>
                ) : undefined
              }
            />
          </div>
        ) : (
          <div className={pageStyles.tableCard}>
            <Table
              columns={caseColumns}
              data={pagedCases}
              rowKey="id"
              pagination={false}
              rowSelection={{
                selectedRowKeys: selected,
                onChange: (keys) => setSelected(keys.map((k) => Number(k))),
              }}
            />
            <div className={pageStyles.pager}>
              <span>
                共 {filteredCases.length} 条 · 第 {page} / {Math.max(1, Math.ceil(filteredCases.length / PAGE_SIZE))} 页
              </span>
              <Pagination
                size="small"
                current={page}
                pageSize={PAGE_SIZE}
                total={filteredCases.length}
                onChange={(p) => setPage(p)}
                showTotal={false}
              />
            </div>
          </div>
        )}

        <div className={styles.footNote}>
          <IconRobot /> 试试在顶部搜索框按 ⌘K 全局搜索，或把任意用例交给 Harness 检查断言与定位器。
          {currentTotal >= 0 ? <span className={styles.footDot}>·</span> : null}
          <span>当前视图共 {currentTotal} 条</span>
        </div>
      </div>

      <CaseDrawer
        caseId={editCaseId}
        projectId={projectId}
        onClose={() => setEditCaseId(null)}
        onSaved={handleChanged}
      />
      <NewCaseModal
        visible={newOpen}
        projectId={projectId}
        onClose={() => setNewOpen(false)}
        onCreated={() => {
          handleChanged();
          setKindTab('functional');
          setFilter('all');
        }}
      />
      {rawChange ? (
        <RawDrawer
          title={`变更 #${rawChange.id}`}
          description={`${rawChange.entity_type || '用例'} #${rawChange.entity_id} · ${rawChange.action || 'update'}`}
          data={rawChange}
          onClose={() => setRawChange(null)}
        />
      ) : null}
      <HarnessPanel sessionId={sessionId} onClose={() => setSessionId(null)} onChanged={handleChanged} />
    </div>
  );
}
