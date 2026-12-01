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
      <edit-tag :data="users">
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
    display: flex;
    width: 100%;
    max-width: 480px;
    gap: var(--bk-theme-space-8);
    align-items: flex-start;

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
      height: auto;
      min-height: 32px;
      line-height: normal;
    }

    :deep(.bk-user-selector .tag-list) {
      align-content: flex-start;
      line-height: normal;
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
  /* 与 inline-tag 同理：主题写死 t-table / bk-table 行高后，编辑态需让单元格随人员选择器撑高，
     否则下拉按错误触发高度定位，会盖住激活框内的 tag，且选项行高被表格 line-height 撑乱 */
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

  /* 下拉挂到 body，仍可能吃到全局异常行高；选项固定单行避免字叠字 */
  .bk-user-selector-popover .dropdown-content .user-option {
    line-height: normal;
  }

  .bk-user-selector-popover .dropdown-content .user-option .user-name,
  .bk-user-selector-popover .dropdown-content .user-option .audit-user-render-item__name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
