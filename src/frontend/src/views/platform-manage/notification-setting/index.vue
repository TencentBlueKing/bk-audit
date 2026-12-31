<template>
  <div class="notification-setting">
    <bk-tab
      class="setting-tabs"
      :active="activeTab"
      :before-change="beforeTabChange"
      type="card-grid"
      @update:active="activeTab = $event">
      <bk-tab-panel
        :label="t('基本设置')"
        name="basic">
        <basic-setting
          :proxy="proxy"
          :rules="rules"
          :save-rules="updateRules"
          :updater="settingsUpdater"
          @restore-leave-flag="syncLeaveFlag"
          @update:proxy="updateProxy"
          @update:rules="updateRules" />
      </bk-tab-panel>
      <bk-tab-panel
        :label="t('通知模板')"
        name="template">
        <notification-template
          ref="templateRef"
          persist-platform
          :preview-ready="templatesReady"
          :mode="templateMode"
          :model-value="templates"
          :notice-type="noticeType"
          :builtin-templates="builtinTemplates"
          :updater="templateUpdater"
          @request-edit="templateMode = 'edit'"
          @request-preview="templateMode = 'preview'"
          @saved="loadTemplates"
          @update:dirty="templateDirty = $event"
          @update:model-value="updateTemplates"
          @update:notice-type="noticeType = $event" />
      </bk-tab-panel>
    </bk-tab>
  </div>
</template>
<script setup lang="ts">
  import {
    computed,
    onMounted,
    onUnmounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import { type ConvergenceRulePayload } from '@model/notice/notification';

  import NotificationService from '@service/notification';

  import useMessage from '@hooks/use-message';

  import { changeConfirm } from '@utils/assist';

  import NotificationTemplate from '@/components/notification-template/index.vue';
  import {
    type NoticeTemplateMap,
    cloneTemplates,
    createBuiltinTemplates,
  } from '@/components/notification-template/catalog';
  import {
    latestTemplateUpdater,
    templatesFromApi,
    toApiConvergenceRules,
    toLocalConvergenceRules,
  } from '@/components/notification-template/protocol-map';

  import BasicSetting, {
    type ConvergenceRule,
    type ProxyMap,
  } from './basic-setting.vue';

  const { t } = useI18n();
  const { messageError } = useMessage();
  const route = useRoute();
  const router = useRouter();
  const activeTab = ref(route.query.tab === 'template' ? 'template' : 'basic');
  const templateMode = ref<'edit' | 'preview'>('preview');
  const templateDirty = ref(false);
  const templateRef = ref<{ revert: () => void }>();
  const noticeType = ref('risk_handle');
  const rules = ref<ConvergenceRule[]>([]);
  const settingsUpdater = ref('');
  const templateRecords = ref<Array<{
    local_type?: string;
    updated_by?: string;
    updated_at?: string | null;
  }>>([]);
  const formatUpdater = (record?: { updated_by?: string; updated_at?: string | null }) => {
    const user = record?.updated_by || '';
    const time = record?.updated_at || '';
    if (user && time) {
      return t('{user} 更新于 {time}', { user, time });
    }
    if (time) {
      return t('更新于 {time}', { time });
    }
    return user;
  };
  const templateUpdater = computed(() => formatUpdater(latestTemplateUpdater(
    templateRecords.value.filter(item => item.local_type === noticeType.value),
  )));
  const templates = ref<NoticeTemplateMap>(createBuiltinTemplates());
  const builtinTemplates = ref<NoticeTemplateMap>(createBuiltinTemplates());
  const templatesReady = ref(false);
  const rememberBuiltins = (list: Array<{
    local_type?: string;
    local_channel?: string;
    source?: string;
    title?: string;
    body?: string;
  }>) => {
    const next = cloneTemplates(builtinTemplates.value);
    list.forEach((item) => {
      const type = item.local_type || '';
      const channel = item.local_channel as keyof NoticeTemplateMap[string] | undefined;
      if (item.source !== 'builtin' || !next[type] || !channel || !next[type][channel]) {
        return;
      }
      next[type][channel] = {
        subject: item.title || '',
        body: item.body || '',
      };
    });
    builtinTemplates.value = next;
  };
  const proxy = ref<ProxyMap>({
    base: { mode: 'self', targets: [] },
    middle: { mode: 'designated', targets: [{ kind: 'system_admin', id: 'system_admin' }] },
    high: { mode: 'designated', targets: [{ kind: 'system_admin', id: 'system_admin' }] },
  });
  const syncLeaveFlag = () => {
    window.changeConfirm = templateDirty.value;
  };

  watch(templateDirty, syncLeaveFlag);

  watch(activeTab, (tab) => {
    const query = { ...route.query };
    if (tab === 'template') {
      query.tab = 'template';
    } else {
      delete query.tab;
    }
    router.replace({ query });
  });

  const leaveTemplate = async (tab: string) => {
    try {
      await changeConfirm();
    } catch {
      return;
    }
    templateRef.value?.revert();
    templateMode.value = 'preview';
    activeTab.value = tab;
  };

  // bk-tab 只识别同步返回的 false，异步确认需先拦截再手动切换
  const beforeTabChange = (tab: string) => {
    if (tab === activeTab.value) {
      return false;
    }
    if (!templateDirty.value) {
      return true;
    }
    leaveTemplate(tab);
    return false;
  };

  const applySettings = (data: { convergence_rules?: ConvergenceRulePayload[]; updated_by?: string; updated_at?: string }) => {
    rules.value = toLocalConvergenceRules(data.convergence_rules || []);
    settingsUpdater.value = formatUpdater(data);
  };

  const loadSettings = async () => {
    const data = await NotificationService.fetchSettings();
    applySettings(data);
  };

  const loadTemplates = async () => {
    try {
      const list = await NotificationService.fetchTemplates();
      templates.value = templatesFromApi(list);
      rememberBuiltins(list);
      templateRecords.value = list;
    } finally {
      templatesReady.value = true;
    }
  };

  const updateRules = async (value: ConvergenceRule[]): Promise<boolean> => {
    try {
      const data = await NotificationService.saveSettings({
        convergence_rules: toApiConvergenceRules(value),
      });
      applySettings(data);
      return true;
    } catch (error) {
      messageError((error as { message?: string } | null)?.message || t('保存失败'));
      return false;
    }
  };
  const updateProxy = (value: ProxyMap) => {
    proxy.value = value;
  };
  const updateTemplates = (value: NoticeTemplateMap) => {
    templates.value = cloneTemplates(value);
  };

  onMounted(() => {
    window.changeConfirm = false;
    loadSettings();
    loadTemplates();
  });
  onUnmounted(() => {
    window.changeConfirm = false;
  });
</script>
<style lang="postcss" scoped>
  .setting-tabs :deep(.bk-tab-content) {
    padding: var(--bk-theme-space-24);
    background: var(--bk-theme-card-bg);
    border-radius: 0 var(--bk-theme-card-radius) var(--bk-theme-card-radius) var(--bk-theme-card-radius);
  }
</style>
