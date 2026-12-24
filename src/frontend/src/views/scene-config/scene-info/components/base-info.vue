<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
-->
<template>
  <div class="section bk-theme-card">
    <div class="section-title">
      {{ t('基础信息') }}
    </div>
    <table class="info-table">
      <tbody>
        <tr
          v-for="row in infoRows"
          :key="row.key">
          <td class="info-label">
            <!-- 带 tooltip 的标签 -->
            <bk-popover
              v-if="row.tooltip"
              placement="top"
              theme="dark">
              <span class="dashed-underline">{{ row.label }}</span>
              <template #content>
                <div>{{ row.tooltip }}</div>
              </template>
            </bk-popover>
            <!-- 普通标签 -->
            <template v-else>
              {{ row.label }}
            </template>
          </td>
          <td class="info-value">
            <audit-skeleton
              v-if="loading"
              :height="20"
              :width="valueSkeletonWidth[row.key] || 160" />
            <!-- 人员选择字段：编辑态 -->
            <template v-else-if="row.type === 'user-selector'">
              <div
                v-if="editingField === row.key"
                :ref="(el: any) => setEditorRef(row.key, el)"
                class="editor-wrapper">
                <audit-user-selector-tenant
                  v-model="editUserValue"
                  allow-create
                  auto-focus
                  multiple />
                <div class="edit-actions">
                  <audit-icon
                    v-bk-tooltips="{ content: t('确定'), placement: 'top' }"
                    class="confirm-icon"
                    svg
                    type="check-line"
                    @click.stop="handleUserSave(row.key)"
                    @mousedown.prevent />
                  <audit-icon
                    v-bk-tooltips="{ content: t('取消'), placement: 'top' }"
                    class="cancel-icon"
                    svg
                    type="close"
                    @click.stop="handleCancelEdit"
                    @mousedown.prevent />
                </div>
              </div>
              <!-- 人员选择字段：查看态 -->
              <span
                v-else
                class="user-info">
                <edit-tag
                  :data="row.rawValue"
                  is-user
                  :max="5">
                  <template #suffix>
                    <audit-icon
                      v-if="canEdit && savingField !== row.key"
                      class="edit-icon"
                      type="edit-fill"
                      @click="handleUserEdit(row.key, row.rawValue)" />
                    <audit-icon
                      v-else-if="savingField === row.key"
                      class="edit-loading"
                      type="loading" />
                  </template>
                </edit-tag>
              </span>
            </template>
            <!-- 可编辑字段：编辑态 -->
            <div
              v-else-if="row.editable && editingField === row.key"
              :ref="(el: any) => setEditorRef(row.key, el)"
              class="editor-wrapper">
              <bk-input
                :ref="(el: any) => setInputRef(row.key, el)"
                v-model="editValue"
                class="inline-edit-input"
                @enter="handleSave(row.key)" />
              <div class="edit-actions">
                <audit-icon
                  v-bk-tooltips="{ content: t('确定'), placement: 'top' }"
                  class="confirm-icon"
                  svg
                  type="check-line"
                  @click.stop="handleSave(row.key)"
                  @mousedown.prevent />
                <audit-icon
                  v-bk-tooltips="{ content: t('取消'), placement: 'top' }"
                  class="cancel-icon"
                  svg
                  type="close"
                  @click.stop="handleCancelEdit"
                  @mousedown.prevent />
              </div>
            </div>
            <!-- 可编辑字段：查看态 -->
            <span
              v-else-if="row.editable"
              class="user-info">
              {{ displayText(row.value) }}
              <audit-icon
                v-if="canEdit && savingField !== row.key"
                class="edit-icon"
                type="edit-fill"
                @click="handleEdit(row.key, row.value ?? '')" />
              <audit-icon
                v-else-if="savingField === row.key"
                class="edit-loading"
                type="loading" />
            </span>
            <!-- 普通字段 -->
            <audit-user-display
              v-else-if="row.key === 'updatedBy'"
              :user-id="row.value" />
            <template v-else>
              {{ displayText(row.value) }}
            </template>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
  import {
    computed,
    nextTick,
    ref,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import useMessage from '@hooks/use-message';

  import EditTag from '@components/edit-box/tag.vue';

  interface SceneData {
    id: number;
    name: string;
    description: string;
    manager: string[];
    users: string[];
    updatedBy: string;
    updatedAt: string;
  }

  const { sceneData, savingField, canEdit, loading = false } = defineProps<{
    sceneData: SceneData;
    savingField: string;
    canEdit: boolean;
    loading?: boolean;
  }>();

  const valueSkeletonWidth: Record<string, number> = {
    id: 48,
    name: 180,
    description: 240,
    manager: 120,
    users: 96,
    updatedBy: 100,
    updatedAt: 160,
  };

  const emit = defineEmits<{
    'update:sceneData': [value: SceneData, changedKey: string];
  }>();

  const { t } = useI18n();
  const { messageWarn } = useMessage();
  const infoRows = computed(() => [
    {
      key: 'id',
      label: t('场景ID'),
      value: sceneData.id,
      editable: false,
    },
    {
      key: 'name',
      label: t('场景名称'),
      value: sceneData.name,
      editable: false,
    },
    {
      key: 'description',
      label: t('场景描述'),
      value: sceneData.description,
      editable: true,
    },
    {
      key: 'manager',
      label: t('场景管理员'),
      value: sceneData.manager?.join('、') || '--',
      rawValue: sceneData.manager || [],
      tooltip: t('拥有场景的完整管理权限，包括策略配置、数据源管理、成员管理等'),
      type: 'user-selector',
    },
    {
      key: 'users',
      label: t('场景使用者'),
      value: sceneData.users?.join('、') || '--',
      rawValue: sceneData.users || [],
      tooltip: t('拥有场景下资源的只读使用权限（检索、报表、工具），无法更改场景配置'),
      type: 'user-selector',
    },
    {
      key: 'updatedBy',
      label: t('更新人'),
      value: sceneData.updatedBy,
      editable: false,
    },
    {
      key: 'updatedAt',
      label: t('更新时间'),
      value: sceneData.updatedAt,
      editable: false,
    },
  ]);
  const displayText = (value: unknown) => {
    if (value === null || value === undefined || value === '') return '--';
    return String(value);
  };
  const editingField = ref('');
  const editValue = ref('');
  const editUserValue = ref<string[]>([]);
  const inputRefs: Record<string, any> = {};
  const editorRefs: Record<string, HTMLElement | null> = {};
  // 防止重复点击确认导致重复保存
  let isSaving = false;

  const setInputRef = (key: string, el: any) => {
    if (el) {
      inputRefs[key] = el;
    }
  };

  const setEditorRef = (key: string, el: HTMLElement | null) => {
    editorRefs[key] = el;
  };

  // 普通文本字段编辑
  const handleEdit = (key: string, value: any) => {
    editValue.value = String(value);
    editingField.value = key;
    nextTick(() => {
      inputRefs[key]?.focus();
    });
  };

  // 取消编辑，不保存
  const handleCancelEdit = () => {
    editingField.value = '';
    editValue.value = '';
    editUserValue.value = [];
    isSaving = false;
  };

  // 普通文本字段保存
  const handleSave = (key: string) => {
    if (isSaving) return;
    isSaving = true;
    // 值未变化时不触发更新
    const originalValue = String((sceneData as any)[key] ?? '');
    if (editValue.value === originalValue) {
      editingField.value = '';
      nextTick(() => {
        isSaving = false;
      });
      return;
    }
    emit('update:sceneData', {
      ...sceneData,
      [key]: editValue.value,
    }, key);
    editingField.value = '';
    nextTick(() => {
      isSaving = false;
    });
  };

  // 人员选择字段编辑
  const handleUserEdit = (key: string, value: string[]) => {
    editUserValue.value = [...value];
    editingField.value = key;
  };

  // 人员选择字段保存
  const handleUserSave = (key: string) => {
    if (isSaving) return;
    isSaving = true;
    if (key === 'manager' && editUserValue.value.length === 0) {
      messageWarn(t('场景管理员至少保留一个'));
      nextTick(() => {
        isSaving = false;
      });
      return;
    }
    // 值未变化时不触发更新
    const originalValue = (sceneData as any)[key] || [];
    const isSame = originalValue.length === editUserValue.value.length
      && originalValue.every((item: string, index: number) => item === editUserValue.value[index]);
    if (isSame) {
      editingField.value = '';
      nextTick(() => {
        isSaving = false;
      });
      return;
    }
    emit('update:sceneData', {
      ...sceneData,
      [key]: editUserValue.value,
    }, key);
    editingField.value = '';
    nextTick(() => {
      isSaving = false;
    });
  };
</script>

<style lang="postcss" scoped>
  @keyframes spin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }

  .section {
    margin-bottom: var(--bk-theme-page-gap);
  }

  .section-title {
    display: flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-8);
    align-items: center;
    margin-bottom: var(--bk-theme-space-16);
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  .dashed-underline {
    cursor: pointer;
    border-bottom: 1px dashed var(--bk-theme-border-strong);
  }

  .edit-icon {
    flex-shrink: 0;
    margin-left: var(--bk-theme-space-4);
    font-size: 14px;
    color: var(--bk-theme-text-default);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-color-brand-2);
    }
  }

  .edit-loading {
    flex-shrink: 0;
    margin-left: var(--bk-theme-space-4);
    font-size: 14px;
    color: var(--bk-theme-color-brand-2);
    animation: spin 1s linear infinite;
  }

  .inline-edit-input {
    flex: 1;
    min-width: 0;
  }

  .editor-wrapper {
    display: flex;
    width: 480px;
    max-width: 100%;
    gap: var(--bk-theme-space-8);
    align-items: flex-start;

    :deep(.audit-user-selector),
    :deep(.bk-select),
    :deep(.bk-user-selector) {
      flex: 1;
      min-width: 0;
      height: auto !important;
      min-height: 32px;
    }

    :deep(.bk-user-selector .tags-container) {
      height: auto;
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

  /* 基础信息表格 */
  .info-table {
    width: 100%;
    overflow: hidden;
    border: 1px solid var(--bk-theme-border-default);
    border-collapse: separate;
    border-spacing: 0;
    border-radius: var(--bk-theme-radius-8);

    td {
      border-bottom: 1px solid var(--bk-theme-border-default);
    }

    tr:last-child td {
      border-bottom: none;
    }

    tr:first-child .info-label {
      border-top-left-radius: var(--bk-theme-radius-8);
    }

    tr:first-child .info-value {
      border-top-right-radius: var(--bk-theme-radius-8);
    }

    tr:last-child .info-label {
      border-bottom-left-radius: var(--bk-theme-radius-8);
    }

    tr:last-child .info-value {
      border-bottom-right-radius: var(--bk-theme-radius-8);
    }

    .info-label {
      width: 160px;padding: var(--bk-theme-space-8) var(--bk-theme-space-8);
      font-size: 12px;
      line-height: 20px;
      color: var(--bk-theme-text-default);
      text-align: right;
      vertical-align: top;
      background-color: var(--bk-theme-table-header-bg);
      border-right: 1px solid var(--bk-theme-border-default);
    }

    .info-value {
      padding: var(--bk-theme-space-8) var(--bk-theme-space-16);
      font-size: 12px;
      line-height: 20px;
      color: var(--bk-theme-text-strong);
      vertical-align: top;
      overflow: visible;
    }
  }

  .user-info {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
  }
</style>
