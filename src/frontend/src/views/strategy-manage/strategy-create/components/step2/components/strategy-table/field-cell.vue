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
  <div class="field-cell">
    <!-- 字段名 -->
    <tooltips
      v-if="fieldKey === 'field_name'"
      :data="localEventItem.field_name"
      :line="1" />

    <!-- 字段显示名 -->
    <tooltips
      v-else-if="fieldKey === 'display_name'"
      :data="localEventItem.display_name"
      :line="1" />


    <!-- 是否重点展示 -->
    <bk-switcher
      v-else-if="fieldKey === 'is_priority'"
      v-model="localEventItem.is_priority"
      v-bk-tooltips="{
        content: t('风险关键字段，禁止取消重点展示'),
        disabled: !disabledList.includes(localEventItem.field_name),
      }"
      :disabled="disabledList.includes(localEventItem.field_name)"
      size="small"
      style="margin-left: 8px;"
      theme="primary" />


    <!-- 字段下钻 -->
    <template v-else-if="fieldKey === 'drill_config' && localEventItem.drill_config">
      <div
        v-if="!localEventItem.drill_config.length"
        class="field-cell-div"
        style="color: #c4c6cc;"
        @click="() => handleClick()">
        <tooltips
          :data="t('请点击配置')"
          :line="1" />
      </div>
      <div
        v-else
        class="field-cell-div"
        @click="() => handleClick(localEventItem.drill_config)"
        @mouseleave="handleDrillMouseLeave">
        <bk-popover
          boundary="body"
          class="field-cell-text"
          placement="top"
          theme="black">
          <span style="cursor: pointer;">
            {{ t('已配置') }}
            <span style="color: #3a84ff;">{{ localEventItem.drill_config.length }}</span>
            {{ t('个工具') }}
          </span>
          <template #content>
            <div>
              <div
                v-for="config in localEventItem.drill_config"
                :key="config.tool.uid">
                {{ getDrillDisplayName(config) }}
              </div>
            </div>
          </template>
        </bk-popover>
        <div class="field-cell-actions">
          <audit-popconfirm
            ref="drillPopconfirmRef"
            :confirm-handler="() => handleRemove()"
            :content="t('移除操作无法撤回，请谨慎操作！')"
            :title="t('确认移除以下工具？')"
            @hide="handleDrillPopconfirmHide">
            <audit-icon
              class="remove-btn"
              :class="{ 'is-popconfirm-visible': isDrillPopconfirmVisible }"
              type="delete-fill"
              @click="handleDrillPopconfirmShow" />
            <template #content>
              <bk-table
                ref="refTable"
                :columns="columns"
                :data="localEventItem.drill_config"
                height="auto"
                max-height="100%"
                show-overflow-tooltip
                stripe />
            </template>
          </audit-popconfirm>
          <bk-popover
            v-if="localEventItem.drill_config
              .some(drill => !(drill.tool.version >= (toolMaxVersionMap[drill.tool.uid] || 1)))"
            boundary="body"
            placement="top"
            theme="black">
            <audit-icon
              class="renew-tips"
              type="info-fill" />
            <template #content>
              <div>
                <div>{{ t('以下工具已更新，请确认：') }}</div>
                <div
                  v-for="drill in localEventItem.drill_config
                    .filter(drill => !(drill.tool.version >= (toolMaxVersionMap[drill.tool.uid] || 1)))"
                  :key="drill.tool.uid">
                  {{ getDrillDisplayName(drill) }}
                </div>
              </div>
            </template>
          </bk-popover>
        </div>
      </div>
      <!-- 字段下钻 -->
      <field-reference
        ref="fieldReferenceRef"
        v-model:showFieldReference="showFieldReference"
        :all-tools-data="allToolsData"
        :flat-tool-list="isPlatformStrategy"
        :new-tool-name="strategyName"
        :output-fields="outputFields"
        :tag-data="tagData"
        @open-tool="handleOpenTool"
        @refresh-tool-list="handleRefreshToolList"
        @submit="handleFieldSubmit" />
    </template>

    <!-- 描述 -->
    <!-- <bk-input
      v-else-if="fieldKey === 'description'"
      v-model="localEventItem.description"
      class="description-input"
      :maxlength="100"
      :show-word-limit="false" /> -->

    <!-- 仅查看 -->
    <tooltips
      v-else
      :data="textValue(localEventItem[fieldKey])"
      :line="1" />
  </div>
</template>

<script setup lang="tsx">
  import type { Column } from 'bkui-vue/lib/table/props';
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import ToolDetailModel from '@model/tool/tool-detail';

  import Tooltips from '@components/show-tooltips-text/index.vue';

  import type StrategyFieldEvent from '@/domain/model/strategy/strategy-field-event';
  import FieldReference from '@/views/scene-config/tool-manege/create-tool/components/data-search/components/field-reference/index.vue';
  import { getStrategyBindingScope } from '@/views/strategy-manage/utils/strategy-routes';


  interface Props {
    eventItem: StrategyFieldEvent['risk_meta_field_config'][0];
    fieldKey: keyof StrategyFieldEvent['risk_meta_field_config'][0];
    strategyName: string;
    outputFields: Array<{
      raw_name: string;
      display_name: string;
      description: string;
      target_field_type: string;
    }>;
    allToolsData: Array<ToolDetailModel>;
    tagData: Array<{
      tag_id: string
      tag_name: string;
      tool_count: number;
    }>;
  }

  interface Emits {
    (e: 'openTool', value: string): void;
    (e: 'refresh-tool-list'): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();
  const { t } = useI18n();
  const route = useRoute();
  const isPlatformStrategy = getStrategyBindingScope(route).isPlatform;

  const localEventItem = ref(props.eventItem);
  const showFieldReference = ref(false);

  const fieldMappingRef = ref();
  const fieldReferenceRef = ref();
  const displayNameRef = ref();
  const drillPopconfirmRef = ref();
  const isDrillPopconfirmVisible = ref(false);

  // const iconMap = {
  //   data_search: 'sqlxiao',
  //   api: 'apixiao',
  //   bk_vision: 'bkvisonxiao',
  // };

  const columns = [{
    label: () => t('工具列表'),
    render: ({ data }: {data: NonNullable<Props['eventItem']['drill_config']>[0]}) => <div>{getDrillDisplayName(data)}</div>,
  }] as Column[];

  const disabledList = ['risk_level', 'status', 'current_operator'];

  const textValue = (value: unknown) => {
    if (value === null || value === undefined || value === '') {
      return '';
    }
    if (typeof value === 'string' || typeof value === 'number') {
      return value;
    }
    return '';
  };

  const toolMaxVersionMap = computed(() => props.allToolsData.reduce((res, item) => {
    res[item.uid] = item.version;
    return res;
  }, {} as Record<string, number>));

  const handleClick = (drillConfig?: StrategyFieldEvent['risk_meta_field_config'][0]['drill_config']) => {
    showFieldReference.value = true;
    if (drillConfig) {
      fieldReferenceRef.value.setFormData(drillConfig);
    }
  };

  const handleFieldSubmit = (drillConfig: any) => {
    localEventItem.value.drill_config = drillConfig;
  };

  // 字段下钻气泡框显示/隐藏处理
  const handleDrillPopconfirmShow = () => {
    isDrillPopconfirmVisible.value = true;
  };

  const handleDrillPopconfirmHide = () => {
    isDrillPopconfirmVisible.value = false;
  };

  const handleDrillMouseLeave = () => {
    // 如果气泡框未显示，则关闭气泡框
    if (drillPopconfirmRef.value && !isDrillPopconfirmVisible.value) {
      drillPopconfirmRef.value.hide();
    }
  };

  // 删除值
  const handleRemove = async () => {
    localEventItem.value.drill_config = [];
  };

  // 打开工具
  const handleOpenTool = async (uids: string) => {
    emit('openTool', uids);
  };

  const handleRefreshToolList = () => {
    emit('refresh-tool-list');
  };

  const getToolNameAndType = (uid: string) => {
    const tool = props.allToolsData.find(item => item.uid === uid);
    return tool ? {
      name: tool.name,
      type: tool.tool_type,
    } : {
      name: '',
      type: '',
    };
  };

  const getDrillDisplayName = (config: {
    tool?: { uid?: string };
    drill_name?: string;
  }) => getToolNameAndType(config.tool?.uid || '').name
    || config.tool?.uid
    || config.drill_name
    || '--';

  watch(() => props.eventItem, (value) => {
    localEventItem.value = value;
  });

  defineExpose({
    getValue() {
      if (!fieldMappingRef.value && !displayNameRef.value) {
        return Promise.resolve();
      }
      if (displayNameRef.value) {
        return displayNameRef.value.getValue();
      }
      if (fieldMappingRef.value) {
        return fieldMappingRef.value.getValue();
      }
    },
  });
</script>

<style lang="postcss" scoped>
.field-cell {
  display: flex;
  flex: 1 1 0%;
  width: auto;
  min-width: 0;
  height: 100%;
  overflow: hidden;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  align-items: center;

  :deep(.show-tooltips-text) {
    width: 100%;
    min-width: 0;
    font-size: var(--bk-theme-font-size-sm);
  }

  :deep(.bk-input) {
    height: 40px;
    border: none;
  }

  .description-input {
    border: none;
  }

  .field-cell-div {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
    height: 100%;
    padding: 0 var(--bk-theme-space-8);
    line-height: 33px;
    cursor: pointer;

    &:hover {
      .remove-btn {
        display: block;
      }
    }

    .field-cell-text {
      flex: 1 1 auto;
      min-width: 0;
      max-width: 100%;
      overflow: hidden;
      font-size: var(--bk-theme-font-size-sm);
    }

    .field-cell-actions {
      display: inline-flex;
      flex: none;
      align-items: center;
      margin-left: auto;
      gap: var(--bk-theme-space-8);

      :deep(.audit-popconfirm) {
        display: inline-flex;
        align-items: center;
        line-height: 1;
      }
    }

    .remove-btn {
      display: none;
      font-size: 12px;
      line-height: 1;
      color: var(--bk-theme-border-strong);
      transition: all .15s;

      &:hover {
        color: var(--bk-theme-text-weak);
      }

      &.is-popconfirm-visible {
        display: block;
      }
    }

    .renew-tips {
      font-size: var(--bk-theme-font-size-sm);
      line-height: 1;
      color: var(--bk-theme-color-brand-2);
    }
  }
}
</style>
