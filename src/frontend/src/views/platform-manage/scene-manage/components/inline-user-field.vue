<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<template>
  <div class="inline-user-field">
    <div
      v-if="isEditing"
      class="editor-wrapper"
      @click.stop>
      <audit-user-selector-tenant
        v-model="editValue"
        allow-create
        auto-focus
        multiple />
      <div class="edit-actions">
        <audit-icon
          v-bk-tooltips="{ content: t('确定'), placement: 'top' }"
          class="confirm-icon"
          svg
          type="check-line"
          @click.stop="handleConfirm"
          @mousedown.prevent />
        <audit-icon
          v-bk-tooltips="{ content: t('取消'), placement: 'top' }"
          class="cancel-icon"
          svg
          type="close"
          @click.stop="handleCancel"
          @mousedown.prevent />
      </div>
    </div>
    <span
      v-else
      class="user-info">
      <edit-tag
        :data="users"
        is-user>
        <template #suffix>
          <audit-icon
            v-if="!saving"
            class="edit-icon"
            type="edit-fill"
            @click.stop="handleEdit" />
          <audit-icon
            v-else
            class="edit-loading"
            type="loading" />
        </template>
      </edit-tag>
    </span>
  </div>
</template>

<script setup lang="ts">
  import { ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import useMessage from '@hooks/use-message';

  import EditTag from '@components/edit-box/tag.vue';

  const props = withDefaults(defineProps<{
    users: string[];
    isEditing: boolean;
    saving?: boolean;
    minCount?: number;
  }>(), {
    users: () => [],
    saving: false,
    minCount: 0,
  });

  const emit = defineEmits<{
    edit: [];
    cancel: [];
    save: [value: string[]];
  }>();

  const { t } = useI18n();
  const { messageWarn } = useMessage();
  const editValue = ref<string[]>([]);

  watch(() => props.isEditing, (editing) => {
    if (editing) {
      editValue.value = [...(props.users || [])];
    }
  }, { immediate: true });

  const handleEdit = () => {
    editValue.value = [...(props.users || [])];
    emit('edit');
  };

  const handleCancel = () => {
    emit('cancel');
  };

  const handleConfirm = () => {
    if (props.minCount > 0 && editValue.value.length < props.minCount) {
      messageWarn(t('场景管理员至少保留一个'));
      return;
    }
    const original = props.users || [];
    const isSame = original.length === editValue.value.length
      && original.every((item, index) => item === editValue.value[index]);
    if (isSame) {
      emit('cancel');
      return;
    }
    emit('save', [...editValue.value]);
  };
</script>

<style lang="postcss" scoped>
  @keyframes spin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }

  .inline-user-field {
    width: 100%;
    min-width: 0;
  }

  .user-info {
    display: flex;
    align-items: center;
    width: 100%;
    min-width: 0;

    :deep(.audit-edit-tag) {
      flex: 1;
      min-width: 0;
      overflow: hidden;

      .edit-icon {
        opacity: 0;
      }

      &:hover .edit-icon {
        opacity: 1;
      }
    }
  }

  .edit-icon {
    flex-shrink: 0;
    font-size: 14px;
    color: var(--bk-theme-text-default);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-color-brand-2);
    }
  }

  .edit-loading {
    flex-shrink: 0;
    font-size: 14px;
    color: var(--bk-theme-color-brand-2);
    animation: spin 1s linear infinite;
  }

  .editor-wrapper {
    /* 宽度跟单元格走，避免撑出表格被 overflow:hidden 裁切；下拉 tippy 会跟触发器同宽 */
    display: flex;
    width: 100%;
    max-width: 100%;
    gap: var(--bk-theme-space-8);
    align-items: flex-start;
    min-width: 0;
    box-sizing: border-box;

    :deep(.audit-user-selector),
    :deep(.bk-select),
    :deep(.bk-user-selector) {
      flex: 1;
      min-width: 0;
      height: auto !important;
      min-height: 32px;
      line-height: normal;
    }

    :deep(.bk-user-selector .tags-container) {
      width: 100%;
      height: auto;
      min-height: 32px;
      overflow: hidden;
      line-height: normal;
      box-sizing: border-box;
    }

    :deep(.bk-user-selector .tag-list) {
      width: 100%;
      min-width: 0;
      align-content: flex-start;
      line-height: normal;
    }

    /* 长人名在 tag 内省略，关闭按钮留在框内 */
    :deep(.bk-user-selector .tag-wrapper) {
      display: inline-flex;
      max-width: 100%;
      min-width: 0;
      box-sizing: border-box;
    }

    :deep(.bk-user-selector .user-tag.bk-tag) {
      display: inline-flex !important;
      max-width: 100% !important;
      min-width: 0;
      overflow: hidden;
      align-items: center;
      box-sizing: border-box;
    }

    :deep(.bk-user-selector .user-tag .bk-tag-text),
    :deep(.bk-user-selector .user-tag .bk-tag-content) {
      flex: 1 1 0 !important;
      min-width: 0 !important;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    :deep(.bk-user-selector .custom-tag),
    :deep(.bk-user-selector .user-tag .user-name) {
      display: block !important;
      max-width: 100%;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    :deep(.bk-user-selector .bk-tag-close),
    :deep(.bk-user-selector .bk-user-selector-tag-close) {
      flex-shrink: 0 !important;
    }
  }

  .edit-actions {
    display: inline-flex;
    flex-shrink: 0;
    gap: var(--bk-theme-space-4);
    align-items: center;
    height: 32px;
  }

  .confirm-icon {
    font-size: 18px;
    color: var(--bk-theme-color-success-2);
    cursor: pointer;

    &:hover {
      color: #45e06f;
    }
  }

  .cancel-icon {
    font-size: 18px;
    color: var(--bk-theme-color-danger-2);
    cursor: pointer;

    &:hover {
      color: #ff5656;
    }
  }
</style>

<style lang="postcss">
  /* 主题写死表格行高后，编辑态让单元格随内容撑高，下拉按真实触发高度定位 */
  .bk-table .bk-table-body table tbody tr td:not(.empty-cell) .cell:has(.inline-user-field .editor-wrapper) {
    height: auto;
    min-height: calc(var(--bk-theme-table-row-height) - 2px);
    padding-top: var(--bk-theme-space-4);
    padding-bottom: var(--bk-theme-space-4);
    overflow: visible;
    line-height: normal;
  }

  .t-table tbody td:has(.inline-user-field .editor-wrapper),
  .t-table.t-size-m td:has(.inline-user-field .editor-wrapper) {
    height: auto;
    min-height: var(--bk-theme-table-row-height);
    overflow: visible;
    line-height: normal;
    vertical-align: middle;
  }
</style>
