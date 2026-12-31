<template>
  <section class="basic-setting">
    <div class="section">
      <div class="section-head">
        <div class="section-title">
          <span>{{ t('通知消息收敛') }}</span>
          <audit-icon
            v-bk-tooltips="{
              content: t('相同通知类型、接收对象、通知渠道和场景空间的消息，将在收敛窗口结束后合并为一条摘要发送，避免短时间内频繁打扰。'),
              extCls: 'convergence-tips',
            }"
            class="tips-icon"
            type="tishi" />
        </div>
        <span
          v-if="updater"
          class="updater">{{ updater }}</span>
      </div>
      <bk-button
        theme="primary"
        @click="openRule()">
        <audit-icon
          class="add-icon"
          type="add" />
        {{ t('新增收敛规则') }}
      </bk-button>
      <table class="rule-table">
        <thead>
          <tr>
            <th>{{ t('规则名称') }}</th>
            <th>{{ t('通知类型') }}</th>
            <th>{{ t('窗口') }}</th>
            <th>{{ t('启停') }}</th>
            <th>{{ t('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!rules.length">
            <td
              class="empty-cell"
              colspan="5">
              {{ t('未配置收敛规则时，通知逐条发送') }}
            </td>
          </tr>
          <tr
            v-for="rule in rules"
            :key="rule.id">
            <td>{{ rule.name }}</td>
            <td>
              <div class="tag-list">
                <span
                  v-for="typeId in rule.types"
                  :key="typeId"
                  class="capsule">
                  {{ labelMap[typeId] || typeId }}
                </span>
              </div>
            </td>
            <td>{{ t('{minutes} 分钟', { minutes: rule.windowMinutes }) }}</td>
            <td>
              <audit-popconfirm
                :cancel-text="t('取消')"
                :confirm-handler="() => toggleRuleEnabled(rule)"
                :confirm-text="t('确认')"
                :content="rule.enabled
                  ? t('停用后，对应通知将逐条发送，请确认是否停用')
                  : t('启用后，对应通知将在收敛窗口结束后合并发送，请确认是否启用')"
                :title="rule.enabled ? t('停用收敛规则确认') : t('启用收敛规则确认')">
                <bk-switcher
                  size="small"
                  theme="primary"
                  :model-value="rule.enabled" />
              </audit-popconfirm>
            </td>
            <td class="actions">
              <bk-button
                text
                theme="primary"
                @click="openRule(rule)">
                {{ t('编辑') }}
              </bk-button>
              <audit-popconfirm
                :cancel-text="t('取消')"
                :confirm-handler="() => removeRule(rule.id)"
                :confirm-text="t('删除')"
                :content="t('确认删除「{name}」？删除后不可恢复。', { name: rule.name })"
                placement="bottom-end"
                :title="t('确认删除该收敛规则？')">
                <bk-button
                  text
                  theme="primary">
                  {{ t('删除') }}
                </bk-button>
              </audit-popconfirm>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div
      v-if="showManagementProxy"
      class="section">
      <div class="section-head">
        <div class="section-title">
          <span>{{ t('管理层通知代收') }}</span>
        </div>
      </div>
      <div
        v-for="level in levels"
        :key="level.id"
        class="proxy-row">
        <div class="proxy-name">{{ level.label }}</div>
        <div class="proxy-main">
          <bk-radio-group
            :model-value="proxy[level.id].mode"
            @change="(value: string) => changeMode(level.id, value)">
            <bk-radio label="self">{{ t('通知本人') }}</bk-radio>
            <bk-radio label="designated">{{ t('指定通知对象') }}</bk-radio>
          </bk-radio-group>
          <div
            v-if="proxy[level.id].mode === 'designated'"
            class="proxy-targets">
            <bk-checkbox
              :model-value="hasRole(level.id, 'system_admin')"
              @change="(checked: boolean) => toggleRole(level.id, 'system_admin', checked)">
              {{ t('系统管理员') }}
            </bk-checkbox>
            <bk-checkbox
              :model-value="hasRole(level.id, 'scene_admin')"
              @change="(checked: boolean) => toggleRole(level.id, 'scene_admin', checked)">
              {{ t('场景管理员') }}
            </bk-checkbox>
            <audit-user-selector-tenant
              allow-create
              class="user-select"
              :model-value="userTargets(level.id)"
              multiple
              :placeholder="t('搜索并选择内部用户')"
              @change="(value: string | string[]) => changeUsers(level.id, value)" />
            <p
              v-if="proxyError[level.id]"
              class="error-text">
              {{ proxyError[level.id] }}
            </p>
          </div>
        </div>
      </div>
    </div>

    <bk-dialog
      v-model:is-show="ruleVisible"
      class="rule-dialog"
      :quick-close="false"
      :title="editingId ? t('编辑收敛规则') : t('新增收敛规则')"
      width="480">
      <audit-form
        ref="formRef"
        form-type="vertical"
        :model="draft"
        :rules="formRules">
        <bk-form-item
          :label="t('规则名称')"
          property="name"
          required>
          <bk-input
            v-model="draft.name"
            :maxlength="30"
            :placeholder="t('请输入')"
            :with-validate="false" />
        </bk-form-item>
        <bk-form-item
          :label="t('通知类型')"
          property="types"
          required>
          <bk-select
            v-model="draft.types"
            multiple
            :placeholder="t('请选择')"
            :with-validate="false">
            <bk-option
              v-for="item in selectableTypes"
              :id="item.id"
              :key="item.id"
              :disabled="occupiedName(item.id) !== ''"
              :name="t(item.label)">
              <span
                v-bk-tooltips="{
                  content: occupiedTip(item.id),
                  disabled: occupiedName(item.id) === '',
                  boundary: 'body',
                  extCls: 'occupy-type-tips',
                  onShow: raiseOccupyTip,
                }"
                class="type-option">
                {{ t(item.label) }}
              </span>
            </bk-option>
          </bk-select>
        </bk-form-item>
        <div class="rule-inline">
          <bk-form-item
            class="rule-window"
            :label="t('窗口')"
            property="windowMinutes"
            required>
            <bk-input
              v-model="draft.windowMinutes"
              :max="60"
              :min="1"
              :suffix="t('分钟')"
              type="number"
              :with-validate="false" />
          </bk-form-item>
          <bk-form-item :label="t('启停')">
            <bk-switcher
              v-model="draft.enabled"
              theme="primary" />
          </bk-form-item>
        </div>
      </audit-form>
      <template #footer>
        <bk-button
          theme="primary"
          @click="saveRule">
          {{ t('确定') }}
        </bk-button>
        <bk-button
          class="bk-dialog-cancel"
          @click="ruleVisible = false">
          {{ t('取消') }}
        </bk-button>
      </template>
    </bk-dialog>
  </section>
</template>
<script setup lang="ts">
  import { computed, nextTick, reactive, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import useMessage from '@hooks/use-message';

  import { noticeTypes } from '@/components/notification-template/catalog';

  export interface ConvergenceRule {
    id: string;
    name: string;
    types: string[];
    windowMinutes: number;
    enabled: boolean;
  }

  export interface ProxyTarget {
    kind: 'system_admin' | 'scene_admin' | 'user';
    id: string;
  }

  export interface ProxyLevel {
    mode: 'self' | 'designated';
    targets: ProxyTarget[];
  }

  export type ProxyMap = Record<'base' | 'middle' | 'high', ProxyLevel>;

  interface Props {
    rules: ConvergenceRule[];
    proxy: ProxyMap;
    updater?: string;
    saveRules?: (value: ConvergenceRule[]) => Promise<boolean>;
  }
  interface Emits {
    (event: 'update:rules', value: ConvergenceRule[]): void;
    (event: 'update:proxy', value: ProxyMap): void;
    (event: 'restore-leave-flag'): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();
  const { t } = useI18n();
  // 管理层通知代收暂不展示，逻辑保留。
  const showManagementProxy = false;
  const { messageSuccess, messageError } = useMessage();
  const ruleVisible = ref(false);
  const formRef = ref<{
    validate: () => Promise<unknown>;
    clearValidate: () => void;
  }>();
  const formRules = {
    name: [
      {
        validator: (value: string) => {
          const name = `${value || ''}`.trim();
          return name.length >= 1 && name.length <= 30;
        },
        message: t('规则名称需要 1～30 个字符'),
        trigger: 'change',
      },
    ],
    windowMinutes: [
      {
        validator: (value: number) => {
          const minutes = Number(value);
          return Number.isInteger(minutes) && minutes >= 1 && minutes <= 60;
        },
        message: t('收敛窗口为 1～60 的整数'),
        trigger: 'change',
      },
    ],
  };
  const editingId = ref('');
  const draft = reactive({
    name: '',
    types: [] as string[],
    windowMinutes: 5,
    enabled: true,
  });
  const proxyError = reactive<Record<string, string>>({});
  const levels = [
    { id: 'base' as const, label: t('基干') },
    { id: 'middle' as const, label: t('中干') },
    { id: 'high' as const, label: t('高干') },
  ];
  const selectableTypes = computed(() => noticeTypes.filter(item => item.convergeSelectable));
  const labelMap = computed(() => Object.fromEntries(noticeTypes.map(item => [item.id, t(item.label)])));

  const occupiedName = (typeId: string) => {
    const hit = props.rules.find(rule => rule.id !== editingId.value
      && rule.enabled
      && rule.types.includes(typeId));
    return hit?.name || '';
  };
  const occupiedTip = (typeId: string) => t('该通知类型已在收敛规则「{name}」中存在，不可重复添加。', {
    name: occupiedName(typeId),
  });
  const raiseOccupyTip = () => {
    nextTick(() => {
      const tip = document.querySelector('.occupy-type-tips[data-show]') as HTMLElement | null;
      const dropdown = document.querySelector('.bk-select-popover.visible') as HTMLElement | null;
      if (!tip) {
        return;
      }
      const dropdownZ = dropdown ? Number.parseInt(getComputedStyle(dropdown).zIndex, 10) : 0;
      tip.style.zIndex = String((Number.isNaN(dropdownZ) ? 0 : dropdownZ) + 1);
    });
  };

  const restoreLeaveFlag = () => {
    nextTick(() => emit('restore-leave-flag'));
  };

  const openRule = (rule?: ConvergenceRule) => {
    editingId.value = rule?.id || '';
    draft.name = rule?.name || '';
    draft.types = rule ? [...rule.types] : [];
    draft.windowMinutes = rule?.windowMinutes || 5;
    draft.enabled = rule ? rule.enabled : true;
    ruleVisible.value = true;
    nextTick(() => formRef.value?.clearValidate());
    restoreLeaveFlag();
  };

  watch(ruleVisible, (visible) => {
    if (!visible) {
      restoreLeaveFlag();
    }
  });

  const conflictingEnabled = (types: string[], enabled: boolean, selfId: string) => {
    if (!enabled) {
      return '';
    }
    const hit = props.rules.find(rule => rule.id !== selfId && rule.enabled && rule.types.some(type => types.includes(type)));
    return hit?.name || '';
  };

  const persistRules = async (next: ConvergenceRule[]) => {
    if (!props.saveRules) {
      emit('update:rules', next);
      return true;
    }
    return props.saveRules(next);
  };

  const saveRule = async () => {
    try {
      await formRef.value?.validate();
    } catch {
      return;
    }
    const name = draft.name.trim();
    const windowMinutes = Number(draft.windowMinutes);
    const conflict = conflictingEnabled(draft.types, draft.enabled, editingId.value);
    if (conflict) {
      messageError(t('通知类型与已启用规则「{name}」冲突', { name: conflict }));
      return;
    }
    const next = props.rules.slice();
    const payload: ConvergenceRule = {
      id: editingId.value || `rule-${Date.now()}`,
      name,
      types: [...draft.types],
      windowMinutes,
      enabled: draft.enabled,
    };
    const index = next.findIndex(item => item.id === payload.id);
    if (index >= 0) {
      next.splice(index, 1, payload);
    } else {
      next.push(payload);
    }
    const saved = await persistRules(next);
    if (!saved) {
      return;
    }
    messageSuccess(editingId.value ? t('编辑成功') : t('新增成功'));
    ruleVisible.value = false;
  };

  const removeRule = async (id: string) => {
    const next = props.rules.filter(item => item.id !== id);
    if (await persistRules(next)) {
      messageSuccess(t('删除成功'));
    }
  };

  const setRuleEnabled = async (rule: ConvergenceRule, enabled: boolean) => {
    if (enabled === rule.enabled) {
      return;
    }
    const conflict = conflictingEnabled(rule.types, enabled, rule.id);
    if (conflict) {
      messageError(t('不能启用，通知类型与「{name}」冲突', { name: conflict }));
      return;
    }
    const next = props.rules.map(item => (item.id === rule.id ? { ...item, enabled } : item));
    if (await persistRules(next)) {
      messageSuccess(enabled ? t('已启用收敛规则') : t('已停用收敛规则'));
    }
  };

  const toggleRuleEnabled = (rule: ConvergenceRule) => setRuleEnabled(rule, !rule.enabled);

  const cloneProxy = () => JSON.parse(JSON.stringify(props.proxy)) as ProxyMap;

  const changeMode = (level: keyof ProxyMap, mode: string) => {
    const next = cloneProxy();
    next[level].mode = mode === 'designated' ? 'designated' : 'self';
    if (next[level].mode === 'self') {
      next[level].targets = [];
      proxyError[level] = '';
    }
    emit('update:proxy', next);
  };

  const hasRole = (level: keyof ProxyMap, kind: 'system_admin' | 'scene_admin') => (
    props.proxy[level].targets.some(item => item.kind === kind)
  );

  const toggleRole = (level: keyof ProxyMap, kind: 'system_admin' | 'scene_admin', checked: boolean) => {
    const next = cloneProxy();
    next[level].targets = next[level].targets.filter(item => item.kind !== kind);
    if (checked) {
      next[level].targets.push({ kind, id: kind });
    }
    proxyError[level] = next[level].targets.length ? '' : t('指定通知对象至少选择一个');
    emit('update:proxy', next);
  };

  const userTargets = (level: keyof ProxyMap) => props.proxy[level].targets
    .filter(item => item.kind === 'user')
    .map(item => item.id);

  const changeUsers = (level: keyof ProxyMap, value: string[] | string) => {
    const list = Array.isArray(value) ? value : (value ? [value] : []);
    const emails = list.filter(item => item.includes('@'));
    if (emails.length) {
      messageError(t('不支持邮箱地址'));
    }
    const next = cloneProxy();
    const roles = next[level].targets.filter(item => item.kind !== 'user');
    const users = list.filter(item => item && !item.includes('@')).map(id => ({ kind: 'user' as const, id }));
    next[level].targets = [...roles, ...users];
    proxyError[level] = next[level].targets.length ? '' : t('指定通知对象至少选择一个');
    emit('update:proxy', next);
  };
</script>
<style lang="postcss" scoped>
  .basic-setting {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-32);
  }

  .section {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-16);
    align-items: flex-start;
    width: 100%;
  }

  .section-head,
  .section-title,
  .tag-list,
  .actions,
  .proxy-row,
  .proxy-targets {
    display: flex;
    align-items: center;
  }

  .section-head {
    justify-content: space-between;
    width: 100%;
  }

  .section-title {
    gap: var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .tips-icon {
    font-size: var(--bk-theme-font-size-base);
    color: var(--bk-theme-text-weak);
  }

  .add-icon {
    margin-right: var(--bk-theme-space-4);
  }

  .updater,
  .empty-cell {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-weak);
  }

  .rule-table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .rule-table th,
  .rule-table td {
    height: var(--bk-theme-table-row-height);
    padding: 0 var(--bk-theme-space-16);
    text-align: left;
    border-bottom: 1px solid var(--bk-theme-border-weak);
  }

  .rule-table th {
    font-weight: var(--bk-theme-font-weight-regular);
    color: var(--bk-theme-table-header-text);
    background: var(--bk-theme-surface-subtle);
  }

  .tag-list {
    gap: var(--bk-theme-space-4);
  }

  .actions {
    gap: var(--bk-theme-space-16);
  }

  .capsule {
    display: inline-flex;
    align-items: center;
    height: var(--bk-theme-tag-height);
    padding: 0 var(--bk-theme-space-8);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-surface-soft);
    border-radius: var(--bk-theme-radius-full);
  }

  .proxy-row {
    align-items: flex-start;
    gap: var(--bk-theme-space-16);
    width: 100%;
  }

  .proxy-name {
    flex: 0 0 48px;
    line-height: 32px;
    color: var(--bk-theme-text-default);
  }

  .proxy-main {
    display: flex;
    flex: 1;
    flex-flow: row wrap;
    gap: var(--bk-theme-space-16);
    align-items: center;
    min-width: 0;
  }

  .proxy-targets {
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-16);
  }

  .user-select {
    flex: 1;
    min-width: 240px;
  }

  .type-option {
    display: block;
    width: 100%;
  }

  .rule-inline {
    display: flex;
    gap: var(--bk-theme-space-24);
  }

  .rule-inline .bk-form-item {
    flex: 1;
    min-width: 0;
  }

  .rule-window :deep(.bk-input--text) {
    flex: 0 0 auto;
    width: auto;
    min-width: 1ch;
    padding-right: 0;
    field-sizing: content;
  }

  .rule-window :deep(.bk-input--suffix-area) {
    order: 1;
    padding-right: 0;
    padding-left: 4px;
    color: var(--bk-theme-text-default);
    background: transparent;
    border: 0;
  }

  .rule-window :deep(.bk-input--number-control) {
    order: 2;
    margin-left: auto;
  }

  .error-text {
    flex-basis: 100%;
    margin: 0;
    color: var(--bk-theme-color-danger-2);
  }
</style>
<style lang="postcss">
  .rule-dialog .bk-modal-header {
    font-size: var(--bk-theme-page-title-size);
    font-weight: var(--bk-theme-font-weight-regular);
  }

  .bk-popper.convergence-tips {
    width: 420px;
    max-width: 420px;
    word-break: break-all;
    white-space: normal;
  }
</style>
