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
          @restore-leave-flag="syncLeaveFlag"
          @update:proxy="updateProxy"
          @update:rules="updateRules" />
      </bk-tab-panel>
      <bk-tab-panel
        :label="t('通知模板')"
        name="template">
        <notification-template
          ref="templateRef"
          :mode="templateMode"
          :model-value="templates"
          :notice-type="noticeType"
          @request-edit="templateMode = 'edit'"
          @request-preview="templateMode = 'preview'"
          @update:dirty="templateDirty = $event"
          @update:model-value="updateTemplates"
          @update:notice-type="noticeType = $event" />
      </bk-tab-panel>
    </bk-tab>
  </div>
</template>
<script setup lang="ts">
  import {
    onMounted,
    onUnmounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import { changeConfirm } from '@utils/assist';

  import NotificationTemplate from '@/components/notification-template/index.vue';
  import {
    type NoticeTemplateMap,
    cloneTemplates,
    createBuiltinTemplates,
  } from '@/components/notification-template/catalog';

  import BasicSetting, {
    type ConvergenceRule,
    type ProxyMap,
  } from './basic-setting.vue';

  const { t } = useI18n();
  const route = useRoute();
  const router = useRouter();
  const activeTab = ref(route.query.tab === 'template' ? 'template' : 'basic');
  const templateMode = ref<'edit' | 'preview'>('preview');
  const templateDirty = ref(false);
  const templateRef = ref<{ revert: () => void }>();
  const noticeType = ref('risk_handle');
  const rules = ref<ConvergenceRule[]>([
    {
      id: 'sample-regular',
      name: '常规风险通知收敛',
      types: ['risk_handle', 'risk_confirm'],
      windowMinutes: 5,
      enabled: false,
    },
  ]);
  const templates = ref<NoticeTemplateMap>(createBuiltinTemplates());
  const proxy = ref<ProxyMap>({
    base: { mode: 'self', targets: [] },
    middle: { mode: 'designated', targets: [{ kind: 'system_admin', id: 'system_admin' }] },
    high: { mode: 'designated', targets: [{ kind: 'system_admin', id: 'system_admin' }] },
  });
  const initialSnapshot = JSON.stringify({
    rules: rules.value,
    templates: templates.value,
    proxy: proxy.value,
  });

  const sessionDirty = () => JSON.stringify({
    rules: rules.value,
    templates: templates.value,
    proxy: proxy.value,
  }) !== initialSnapshot;

  const syncLeaveFlag = () => {
    window.changeConfirm = sessionDirty() || templateDirty.value;
  };

  watch([rules, templates, proxy, templateDirty], syncLeaveFlag, { deep: true });

  watch(activeTab, (tab) => {
    const query = { ...route.query };
    if (tab === 'template') {
      query.tab = 'template';
    } else {
      delete query.tab;
    }
    router.replace({ query });
  });

  const beforeTabChange = async () => {
    if (!templateDirty.value) {
      return true;
    }
    try {
      await changeConfirm();
      templateRef.value?.revert();
      templateMode.value = 'preview';
      return true;
    } catch {
      return false;
    }
  };

  const updateRules = (value: ConvergenceRule[]) => {
    rules.value = value;
  };
  const updateProxy = (value: ProxyMap) => {
    proxy.value = value;
  };
  const updateTemplates = (value: NoticeTemplateMap) => {
    templates.value = cloneTemplates(value);
  };

  onMounted(() => {
    window.changeConfirm = false;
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
