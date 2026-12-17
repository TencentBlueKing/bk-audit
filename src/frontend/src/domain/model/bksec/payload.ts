/*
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
*/

import type { BksecConfigPayload } from './config';

export interface PreviewRiskPayload {
  strategy_id?: string | number;
  strategy_type?: string;
}

export interface TicketPreviewRequest {
  risk_id: string;
  /** 策略配置页预览时传；风险列表手动发单不传，由后端按策略反查 */
  bksec_config?: BksecConfigPayload;
}

export interface BksecDispatchRequest {
  risk_ids: string[];
}

export interface BksecDispatchResult {
  success_count: number;
  failed: Array<{ risk_id: string; reason: string }>;
}

export interface TestSendRequest {
  risk_id: string;
  test_receivers: string[];
  bksec_config: BksecConfigPayload;
}
