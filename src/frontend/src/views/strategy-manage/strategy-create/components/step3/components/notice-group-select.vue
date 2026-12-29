<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<template>
  <bk-loading
    :loading="loading"
    style="width: 100%;">
    <bk-select
      v-model="localValue"
      class="bk-select"
      :collapse-tags="multiple"
      :disabled="disabled"
      display-key="name"
      filterable
      id-key="id"
      :input-search="false"
      :multiple="multiple"
      :multiple-mode="multiple ? 'tag' : 'default'"
      :placeholder="placeholderText"
      :popover-options="{
        zIndex: 1000,
      }"
      :search-placeholder="t('请输入关键字')">
      <bk-option
        v-for="item in displayGroupList"
        :key="item.id"
        :label="item.name"
        :value="item.id" />
      <template #extension>
        <div class="create-notice-group">
          <auth-router-link
            action-id="create_notice_group_v2"
            class="create_notice_group_v2"
            :permission="checkResultMap.create_notice_group_v2"
            :resource="sceneId"
            target="_blank"
            :to="createNoticeGroupRoute">
            <audit-icon
              style="font-size: 14px;color: #3a84ff;"
              type="plus-circle" />
            {{ t('新增用户组') }}
          </auth-router-link>
        </div>
        <div
          class="refresh"
          @click="emits('refresh')">
          <audit-icon
            v-if="loading"
            class="rotate-loading"
            svg
            type="loading" />
          <template v-else>
            <audit-icon type="refresh" />
            {{ t('刷新') }}
          </template>
        </div>
      </template>
    </bk-select>
  </bk-loading>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import NoticeManageService from '@service/notice-group';

  interface Props {
    modelValue: Array<string | number>;
    groupList: Array<{ id: string | number; name: string }>;
    nameList?: Array<{ id: string | number; name: string }>;
    checkResultMap: Record<string, boolean>;
    sceneId?: string | number | '';
    loading?: boolean;
    disabled?: boolean;
    multiple?: boolean;
  }

  interface Emits {
    (e: 'update:modelValue', value: Array<string | number>): void;
    (e: 'refresh'): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    loading: false,
    disabled: false,
    sceneId: '',
    multiple: true,
    nameList: () => [],
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();

  const normalizeGroupId = (id: string | number | null | undefined) => {
    if (id === '' || id === null || id === undefined) {
      return id as '';
    }
    const num = Number(id);
    return Number.isNaN(num) ? id : num;
  };

  const normalizedGroupList = computed(() => (props.groupList || []).map(item => ({
    id: normalizeGroupId(item.id) as string | number,
    name: item.name,
  })));
  const resolvedNames = ref<Record<string, string>>({});

  watch(
    () => [
      props.modelValue,
      props.groupList,
      props.nameList,
    ],
    async () => {
      const known = new Set([
        ...(props.groupList || []).map(item => String(item.id)),
        ...(props.nameList || []).map(item => String(item.id)),
      ]);
      const missing = (props.modelValue || []).filter(id => (
        id !== '' && id !== null && id !== undefined
        && !known.has(String(id))
        && !resolvedNames.value[String(id)]
      ));
      await Promise.all(missing.map(async (id) => {
        try {
          const detail = await NoticeManageService.getGroupDetail({ group_id: String(id) });
          if (detail?.group_name) {
            resolvedNames.value = {
              ...resolvedNames.value,
              [String(id)]: detail.group_name,
            };
          }
        } catch {
          // 详情失败时继续用数字 ID 展示
        }
      }));
    },
    { immediate: true, deep: true },
  );

  const displayGroupList = computed(() => {
    const optionMap = new Map<string, { id: string | number; name: string }>();
    normalizedGroupList.value.forEach((item) => {
      optionMap.set(String(item.id), item);
    });
    (props.modelValue || []).forEach((id) => {
      const key = String(id);
      if (!optionMap.has(key)) {
        const named = (props.nameList || []).find(item => String(item.id) === key);
        optionMap.set(key, {
          id: normalizeGroupId(id) as string | number,
          name: named?.name || resolvedNames.value[key] || key,
        });
      }
    });
    return Array.from(optionMap.values());
  });

  const localValue = computed({
    get: () => {
      const list = (props.modelValue || []).map(id => normalizeGroupId(id)).filter(id => id !== '');
      return props.multiple ? list : (list[0] ?? '');
    },
    set: (value: Array<string | number> | string | number) => {
      const list = Array.isArray(value) ? value : [value];
      emits('update:modelValue', list
        .filter(id => id !== '' && id !== null && id !== undefined)
        .map(id => normalizeGroupId(id) as string | number));
    },
  });

  const placeholderText = computed(() => (
    props.disabled ? t('请先选择分派场景空间') : t('请选择用户组')
  ));

  const createNoticeGroupRoute = computed(() => ({
    name: 'noticeGroupList',
    query: {
      create: true,
      ...(props.sceneId !== '' && props.sceneId !== null && props.sceneId !== undefined
        ? { scene_id: props.sceneId }
        : {}),
    },
  }));
</script>
<style lang="postcss" scoped>
.create-notice-group {
  padding: 0 var(--bk-theme-space-12);
  text-align: center;
  flex: 1;
}

.refresh {
  padding: 0 var(--bk-theme-space-12);
  color: var(--bk-theme-color-brand-2);
  text-align: center;
  cursor: pointer;
  border-left: 1px solid var(--bk-theme-border-default);
  flex: 1;
}
</style>
