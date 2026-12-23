# -*- coding: utf-8 -*-
"""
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
"""

from bk_resource import resource
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import IAMPermission


class PlatformNotificationBaseView(APIView):
    def get_permissions(self):
        return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]


class PlatformNotificationSettingsView(PlatformNotificationBaseView):
    def get(self, request):
        return Response(resource.notice.get_notification_settings.request({}, _request=request))

    def put(self, request):
        return Response(resource.notice.update_notification_settings.request(request.data, _request=request))


class PlatformNotificationTemplatesView(PlatformNotificationBaseView):
    def get(self, request):
        data = request.query_params.dict()
        return Response(resource.notice.list_platform_templates.request(data, _request=request))


class PlatformNotificationTemplateDetailView(PlatformNotificationBaseView):
    def patch(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.update_platform_template.request(data, _request=request))

    def delete(self, request, template_type, channel):
        data = {"template_type": template_type, "channel": channel}
        return Response(resource.notice.restore_platform_template.request(data, _request=request))


class PlatformNotificationTemplatePreviewView(PlatformNotificationBaseView):
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.preview_platform_template.request(data, _request=request))


class PlatformNotificationTemplateTestSendView(PlatformNotificationBaseView):
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.send_test_platform_template.request(data, _request=request))
