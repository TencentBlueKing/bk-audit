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
  <smart-action
    class="step1-action"
    :offset-target="getSmartActionOffsetTarget">
    <bk-loading
      class="step1-content"
      :loading="isEditDataLoading">
      <audit-form
        ref="formRef"
        class="collector-form"
        :model="localFormData"
        :rules="formRules">
        <div class="content-section">
          <div class="section-header">
            <span class="section-title">{{ t('前置：记录日志') }}</span>
            <span class="section-divider" />
            <span class="section-desc">{{ t('可用于在上报列表进行区分') }}</span>
          </div>
          <bk-form-item
            :label="t('任务名称')"
            property="collector_config_name"
            required>
            <bk-input
              v-model="localFormData.collector_config_name"
              class="form-item-common"
              :maxlength="32"
              :placeholder="t('请输入任务名称')"
              show-word-limit />
          </bk-form-item>

          <bk-form-item
            :label="t('英文名称')"
            property="collector_config_name_en"
            required>
            <bk-input
              v-model="localFormData.collector_config_name_en"
              class="form-item-common"
              :placeholder="t('请输入英文名称')"
              :readonly="isEditMode" />
          </bk-form-item>
        </div>

        <div class="content-section">
          <div class="section-header">
            <span class="section-title">{{ t('源日志信息') }}</span>
            <span class="section-divider" />
            <span class="section-desc">{{ t('源日志存的服务器、路径等配置') }}</span>
          </div>

          <bk-form-item
            :label="t('环境选择')"
            property="environment"
            required>
            <container-environment-type
              v-model:collectorEnvironment="localFormData.environment"
              :readonly="isEditMode"
              @change="handleCollectorEnvironment" />
          </bk-form-item>

          <bk-form-item
            :label="t('所属空间')"
            property="bk_biz_id"
            required>
            <bk-loading
              class="form-item-common"
              :loading="isBizListLoading || isSpacePermissionLoading">
              <bk-select
                ref="bizSelectRef"
                :clearable="false"
                :disabled="isEditMode || isSpacePermissionLoading || isSubmiting"
                display-key="displayName"
                enable-virtual-render
                filterable
                id-key="id"
                :input-search="false"
                :list="bizList"
                :model-value="localFormData.bk_biz_id"
                :no-match-text="t('无匹配数据')"
                :placeholder="t('请选择所属空间')"
                :popover-options="{
                  extCls: 'bk-biz-id-select',
                }"
                :search-placeholder="t('请输入关键字')"
                @update:model-value="handleBizIdChange">
                <template #virtualScrollRender="{ item }">
                  <div
                    class="biz-option-row"
                    @click.capture="handleBizOptionClick($event, item.id)">
                    <auth-component
                      :action-id="createAction"
                      :label="`${item.name}(${item.id})`"
                      :permission="!deniedSpaceIds.has(item.id)"
                      :resource="item.id"
                      :value="item.id">
                      <div style="display: flex;">
                        <span>{{ item.name }}({{ item.id }})</span>
                        <!-- bk-tag 会拦截点击，点标签时选项收不到事件，下拉关掉但不选中 -->
                        <bk-tag
                          :style="{
                            'margin-left': '12px',
                            'pointer-events': 'none',
                            'background': item.space_type_id !== 'bkcc' ? '#f0f1f5' : ''
                          }"
                          theme="danger">
                          {{ item.space_type_name }}
                        </bk-tag>
                      </div>
                    </auth-component>
                  </div>
                </template>
              </bk-select>
            </bk-loading>
          </bk-form-item>

          <component
            :is="renderComponent"
            ref="componentRef"
            v-bind="renderCom === 'physics' ? { authorizedSpaceId } : {}"
            :data="localFormData"
            :is-edit-mode="isEditMode"
            :space-type-id="spaceTypeId"
            @change="handeUpdate"
            @check-yaml="handleCheckYaml" />
        </div>

        <div
          v-if="renderCom === 'physics'"
          class="content-section">
          <div class="section-header">
            <span class="section-title">{{ t('日志过滤') }}</span>
            <span class="section-divider" />
            <span class="section-desc">{{ t('过滤掉不符合要求日志内容') }}</span>
          </div>

          <bk-form-item :label="t('过滤内容')">
            <log-filter v-model="localFormData.params.conditions" />
          </bk-form-item>
        </div>
      </audit-form>
    </bk-loading>
    <permission-dialog
      v-if="spaceApplyData"
      :apply-data="spaceApplyData"
      close-on-applied
      @cancel="spaceApplyData = undefined" />
    <template #action>
      <bk-button @click="handlePrevious">
        {{ t('上一步') }}
      </bk-button>
      <bk-button
       
        :disabled="!isFormValid || isSpacePermissionLoading"
        :loading="isSubmiting"
        theme="primary"
        @click="handleNext" style="margin-left: var(--bk-theme-space-8)">
        {{ t('下一步') }}
      </bk-button>
      <bk-button
       
        @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
        {{ t('取消') }}
      </bk-button>
    </template>
  </smart-action>
</template>
<script setup lang="ts">
  import _ from 'lodash';
  import { computed, markRaw, onBeforeUnmount, onDeactivated, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import BizService from '@service/biz-manage';
  import CollectorManageService from '@service/collector-manage';
  import IamManageService from '@service/iam-manage';

  import CollectorCreateResultModel from '@model/collector/collector-create-result';
  import CollectorDetailModel from '@model/collector/collector-detail';
  import type ApplyDataModel from '@model/iam/apply-data';

  import useMessage from '@hooks/use-message';
  import useUrlSearch from '@hooks/use-url-search';

  import PermissionDialog from '@components/apply-permission/dialog.vue';

  import ContainerEnvironmentType from './components/container/environment-type.vue';
  import RenderContainer from './components/container/render-container.vue';
  import RenderPhysics from './components/container/render-physics.vue';
  import LogFilter from './components/log-filer/index.vue';
  import { compareEditData } from './components/utils';

  import useRequest from '@/hooks/use-request';

  export type TFormData = typeof props.formData;

  interface Props {
    formData: Record<string, any>
  }
  interface Emits {
    (e: 'next', step?: number): void;
    (e: 'previous', step?: number): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();
  const formRef = ref();
  const bizSelectRef = ref();
  const { t } = useI18n();
  const { messageError } = useMessage();
  const route = useRoute();
  const router = useRouter();
  const { appendSearchParams } = useUrlSearch();

  const getSmartActionOffsetTarget = () => document.querySelector('.step1-action');
  const isEditMode = route.name === 'logCollectorEdit';
  const comMap = {
    physics: RenderPhysics,
    container: RenderContainer,
  };

  const isSubmiting = ref(false);
  const isEditDataLoading = ref(false);
  const createAction = 'create_collection_v2_bk_log';
  const spaceApplyData = ref<ApplyDataModel>();
  const deniedSpaceIds = ref(new Set<number>());
  const authorizedSpaceId = ref<number>();
  const activeSpaceCheck = ref<symbol>();
  const isSpacePermissionLoading = computed(() => activeSpaceCheck.value !== undefined);
  const renderCom = ref('physics');
  const localFormData = ref({ ...props.formData });
  const yaml = ref('');

  let editCollectorData: CollectorDetailModel | undefined;
  let editCollectorFormDataClone: typeof localFormData.value | undefined;

  const renderComponent = computed(() => comMap[renderCom.value as keyof typeof comMap]);

  // 必填项规则：trigger 含 blur，激活并失焦后即触发前端校验并展示表单报错
  const requiredRule = (message: string) => [{
    required: true,
    message,
    trigger: ['change', 'blur'],
  }];
  const formRules = {
    collector_config_name: requiredRule(t('任务名称不能为空')),
    collector_config_name_en: [
      ...requiredRule(t('英文名称不能为空')),
      {
        message: t('请确保这个字段至少包含 5 个字符'),
        trigger: ['change', 'blur'],
        validator: (value: string) => (value?.length ?? 0) >= 5,
      },
    ],
    bk_biz_id: requiredRule(t('所属空间不能为空')),
    environment: requiredRule(t('环境选择不能为空')),
    target_nodes: requiredRule(t('采集目标不能为空')),
    'params.paths': [{
      required: true,
      message: t('采集路径不能为空'),
      trigger: ['change', 'blur'],
      // 初始值为 ['']，需判断是否存在非空路径
      validator: (value: string[]) => (value || []).some(path => !!String(path ?? '').trim()),
    }],
    data_encoding: requiredRule(t('日志字符集不能为空')),
    bcs_cluster_id: requiredRule(t('集群选择不能为空')),
    yaml_config: requiredRule(t('采集配置不能为空')),
  };

  // 与 bkui required 校验口径一致，必填项未完成时禁用下一步
  const isFormValid = computed(() => {
    const data = localFormData.value;
    const filled = (value: any) => (typeof value === 'number' || typeof value === 'boolean' ? true : !_.isEmpty(value));
    if (![data.collector_config_name, data.collector_config_name_en, data.bk_biz_id, data.environment].every(filled)) {
      return false;
    }
    if (renderCom.value !== 'physics') {
      return [data.bcs_cluster_id, data.yaml_config].every(filled);
    }
    return filled(data.target_nodes)
      && (data.params?.paths || []).some((path: string) => !!String(path ?? '').trim())
      && filled(data.data_encoding);
  });
  const spaceTypeId = computed(() => {
    if (localFormData.value.bk_biz_id && bizList.value.length) {
      const matched = bizList.value.find(item => Number(item.id) === Number(localFormData.value.bk_biz_id));
      return matched?.space_type_id || '';
    }
    return '';
  });

  if (isEditMode) {
    // 编辑状态 collector_config_name_en 不可编辑，不需要验证
    // delete (rules as { collector_config_name_en?: any }).collector_config_name_en;

    isEditDataLoading.value = true;
    useRequest(CollectorManageService.fetchCollectorsById, {
      defaultParams: {
        id: route.params.collectorConfigId,
      },
      defaultValue: new CollectorDetailModel(),
      manual: true,
      onFinally: () => {
        isEditDataLoading.value = false;
      },
      onSuccess: (data) => {
        localFormData.value.collector_config_id = data.collector_config_id;
        localFormData.value.collector_config_name = data.collector_config_name;
        localFormData.value.collector_config_name_en = data.collector_config_name_en;
        localFormData.value.bk_biz_id = data.bk_biz_id;
        localFormData.value.target_node_type = data.target_node_type;
        localFormData.value.target_nodes = data.target;
        localFormData.value.data_encoding = data.data_encoding;
        localFormData.value.params.paths = data.params.paths;
        // 后端返回conditions只有type字段时，把缺少的字段补上，故是合并，不是直接赋值
        // eslint-disable-next-line max-len
        localFormData.value.params.conditions = Object.assign({}, localFormData.value.params.conditions, data.params.conditions);
        localFormData.value.bcs_cluster_id = data.bcs_cluster_id;
        localFormData.value.yaml_config = decodeURIComponent(escape(atob(data.yaml_config)));
        yaml.value = data.yaml_config;
        localFormData.value.environment = data.environment || 'linux';
        if (data.environment === 'container') {
          localFormData.value.environment = data.configs[0].collector_type;
          renderCom.value = data.environment;
        }
        editCollectorData = data;
        editCollectorFormDataClone = _.cloneDeep(localFormData.value);

        // 触发更改steps
        // emits('changeEnvironment', data.environment);
      },
    });
  }

  // 业务列表
  const {
    loading: isBizListLoading,
    data: bizList,
  } = useRequest(async () => {
    const spaces = await BizService.fetchList(isEditMode ? {} : { has_permission: true });
    for (const space of spaces) {
      space.id = Number(space.id);
    }
    // 查看权限只用于排序，不代表可以新建采集。
    const [viewable, others] = _.partition(spaces, space => space.permission?.view_business_v2_bk_log);
    // 空间列表只整体替换，权限状态独立维护，避免为十万级选项建立深层响应式依赖。
    return markRaw(viewable.concat(others));
  }, {
    defaultValue: [],
    manual: true,
  });

  const {
    run: handleSubmitCollectorBcs,
  } = useRequest(isEditMode ? CollectorManageService.updateBcs : CollectorManageService.createBcs, {
    defaultValue: new CollectorCreateResultModel(),
    onSuccess(data) {
      window.changeConfirm = false;
      appendSearchParams({
        collector_config_id: data.collector_config_id,
        task_id_list: data.task_id_list ? data.task_id_list.join(',') : '',
        environment: 'container',
      });
      // 容器无物理机式 task 下发，跳过第 3 步，直接进入字段清洗
      emit('next', 4);
    },
  });

  const {
    run: handleSubmitCollector,
  } = useRequest(isEditMode ? CollectorManageService.update : CollectorManageService.create, {
    defaultValue: new CollectorCreateResultModel(),
    onSuccess(data) {
      window.changeConfirm = false;
      appendSearchParams({
        collector_config_id: data.collector_config_id,
        task_id_list: data.task_id_list.join(','),
      });
      emit('next', 3);
    },
  });

  // 步骤由 keep-alive 缓存，离开时废弃未完成的检查，防止晚到的响应覆盖表单或弹窗。
  const invalidateSpaceCheck = () => {
    activeSpaceCheck.value = undefined;
    spaceApplyData.value = undefined;
  };
  onDeactivated(invalidateSpaceCheck);
  onBeforeUnmount(invalidateSpaceCheck);

  const handleBizIdChange = async (id: number) => {
    if (isEditMode || isSubmiting.value || isSpacePermissionLoading.value || spaceApplyData.value
      || id === localFormData.value.bk_biz_id || !Number.isSafeInteger(id)
      || !bizList.value.some(item => item.id === id)) {
      return;
    }
    const check = Symbol();
    activeSpaceCheck.value = check;
    const params = { action_ids: createAction, resources: String(id) };
    const payload = { catchError: true, silent: true };
    try {
      const result = await IamManageService.check(params, payload).catch(() => undefined);
      if (activeSpaceCheck.value !== check) {
        return;
      }
      const allowed = result?.[createAction];
      if (typeof allowed !== 'boolean') {
        messageError(t('采集新建权限校验失败，请重试'));
        return;
      }
      if (!allowed) {
        deniedSpaceIds.value.add(id);
        // 公共弹窗会把空链接解释成已有权限；此处只以 check 为准。
        const data = await IamManageService.getApplyData(params, payload).catch(() => undefined);
        if (activeSpaceCheck.value !== check) {
          return;
        }
        if (typeof data?.apply_url !== 'string' || !data.apply_url.trim()) {
          messageError(t('获取采集新建权限申请链接失败，请重试'));
          return;
        }
        spaceApplyData.value = data;
        return;
      }
      // 容器组件监听 bk_biz_id 并重置集群，只能在确认有权限后写入。
      deniedSpaceIds.value.delete(id);
      authorizedSpaceId.value = id;
      localFormData.value.bk_biz_id = id;
      localFormData.value.bcs_cluster_id = '';
      localFormData.value.target_node_type = '';
      localFormData.value.target_nodes = [];
    } finally {
      if (activeSpaceCheck.value === check) {
        activeSpaceCheck.value = undefined;
      }
    }
  };

  const handleBizOptionClick = (event: MouseEvent, id: number) => {
    if (deniedSpaceIds.value.has(id)) {
      // 重新选择已锁定的空间时先复查，不让遮罩直接重复打开申请弹窗。
      event.stopPropagation();
      bizSelectRef.value?.hidePopover();
      handleBizIdChange(id);
    }
  };

  // 动态校验yaml
  const handleCheckYaml = () => {
    // localFormData.value.yaml_config = value;
    formRef.value.validate('yaml_config');
  };

  // 同步值
  const handeUpdate = (modelValue: TFormData) => {
    localFormData.value.target_node_type = modelValue.target_node_type || localFormData.value.target_node_type;
    localFormData.value.target_nodes = modelValue.target_nodes || localFormData.value.target_nodes;
    localFormData.value.data_encoding = modelValue.data_encoding || localFormData.value.data_encoding;
    localFormData.value.params = modelValue.params || localFormData.value.params;
    localFormData.value.bcs_cluster_id = modelValue.bcs_cluster_id;
    localFormData.value.yaml_config = modelValue.yaml_config;
  };

  const handleCollectorEnvironment = (value: string) => {
    renderCom.value = value;
    // emits('changeEnvironment', value);
  };

  const handlePrevious = () => {
    emit('previous');
  };

  // 提交采集
  const handleNext = () => {
    if (isSpacePermissionLoading.value || isSubmiting.value) {
      return;
    }
    isSubmiting.value = true;
    formRef.value.validate()
      .then(() => {
        const params = { ...localFormData.value };
        // BCS（容器环境）
        if (renderCom.value !== 'physics') {
          // 编辑且数据未变更：跳过采集下发，直接进入字段清洗
          if (isEditMode && editCollectorFormDataClone && compareEditData(editCollectorFormDataClone, params)) {
            window.changeConfirm = false;
            appendSearchParams({
              collector_config_id: localFormData.value.collector_config_id,
              task_id_list: '',
              environment: 'container',
            });
            emit('next', 4);
            return;
          }
          const bcsData = {
            collector_config_name: localFormData.value.collector_config_name,
            collector_config_name_en: localFormData.value.collector_config_name_en,
            bcs_cluster_id: localFormData.value.bcs_cluster_id,
            yaml_config: btoa(unescape(encodeURIComponent(localFormData.value.yaml_config))),
            bk_biz_id: localFormData.value.bk_biz_id,
            collector_config_id: localFormData.value.collector_config_id,
          };
          return handleSubmitCollectorBcs({
            system_id: route.params.systemId as string,
            ...bcsData,
          });
        }
        // 物理机
        if (localFormData.value.params?.conditions?.type === 'match' || localFormData.value.params?.conditions?.type === 'none') {
          params.params.conditions.separator = '';
          params.params.conditions.separator_filters = [];
        }
        // 编辑采集时
        // 如果用户没有修改过数据
        // 点击下一步直接调转到字段清洗（第4步）
        if (isEditMode
          && editCollectorFormDataClone
          && editCollectorData
          && compareEditData(editCollectorFormDataClone, params)) {
          appendSearchParams({
            collector_config_id: editCollectorData.collector_config_id,
            task_id_list: editCollectorData.task_id_list.join(','),
          });
          emit('next', 4);
          return;
        }
        return handleSubmitCollector({
          ...localFormData.value,
          system_id: route.params.systemId as string,
        });
      })
      .finally(() => {
        isSubmiting.value = false;
      });
  };

  const handleCancel = () => {
    router.push({
      name: 'systemDetail',
      params: {
        id: route.params.systemId,
      },
      query: {
        contentType: 'dataReport',
      },
    });
  };
</script>
<style scoped lang="postcss">
.step1-action {
  height: 100%;
}

.step1-content {
  .content-section {
    .section-header {
      display: flex;
      align-items: center;
      margin-bottom: var(--bk-theme-space-16);

      .section-title {
        font-size: 14px;
        font-weight: 600;
        color: var(--bk-theme-text-strong);
      }

      .section-divider {
        width: 1px;
        height: 12px;
        margin: 0 var(--bk-theme-space-12);
        background: var(--bk-theme-text-weak);
      }

      .section-desc {
        font-size: 12px;
        color: var(--bk-theme-text-weak);
      }
    }
  }

  .bkbase-form {
    width: 66%;
  }

  .select-tip {
    position: absolute;
    top: 50%;
    right: 8px;
    z-index: 10;
    transform: translateY(-50%);

    .tip-number {
      display: inline-flex;
      width: 20px;
      height: 20px;
      font-size: 12px;
      color: var(--bk-theme-surface-default);
      background: #6366f1;
      border-radius: 50%;
      align-items: center;
      justify-content: center;
    }
  }
}

.collector-form {
  width: 66%;

  .recommend-text {
    padding: var(--bk-theme-space-2) var(--bk-theme-space-4);
    font-size: 10px;
    color: var(--bk-theme-surface-default);background: var(--bk-theme-color-warn-2);
    border-radius: var(--bk-theme-tag-radius);
  }

  .description-box {
    width: 300px;
    padding: 0 var(--bk-theme-space-8);
    margin-top: var(--bk-theme-space-8);
    font-size: 12px;
    color: var(--bk-theme-text-weak);
    background: var(--bk-theme-surface-subtle);
  }

  .sdk-support {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-6);

    .sdk-support-desc {
      font-size: 12px;
      color: var(--bk-theme-text-weak);
    }

    .sdk-support-footer {
      padding: 0 var(--bk-theme-space-12);
      margin-top: var(--bk-theme-space-6);
      font-size: 12px;
      color: var(--bk-theme-text-default);
      background-color: var(--bk-theme-surface-subtle);
    }
  }

  .log-create-notice {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-6);
  }
}
</style>

<!-- 下拉浮层由 popover 渲染，需用 extCls 限定的全局样式 -->
<style lang="postcss">
.bk-biz-id-select .biz-option-row {
  width: 100%;
}

/* 无权限空间：权限遮罩撑满整行，hover 整行显示锁、点击整行申请权限且不触发选中 */
.bk-biz-id-select .bk-select-option .permission-disable-component {
  display: flex;
  width: calc(100% + 24px);
  min-height: 32px;
  margin: 0 -12px;
  padding: 0 12px;
  align-items: center;
}
</style>
