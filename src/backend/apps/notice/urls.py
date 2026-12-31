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

from bk_resource.routers import ResourceRouter
from django.urls import path

from apps.notice import views

router = ResourceRouter()
router.register_module(views)

urlpatterns = [
    path(
        "platform/notification-settings/",
        views.PlatformNotificationSettingsView.as_view(),
        name="platform-notification-settings",
    ),
    path(
        "platform/notification-template-variables/",
        views.PlatformNotificationTemplateVariablesView.as_view(),
        name="platform-notification-template-variables",
    ),
    path(
        "platform/notification-templates/",
        views.PlatformNotificationTemplatesView.as_view(),
        name="platform-notification-templates",
    ),
    path(
        "platform/notification-templates/<str:template_type>/<str:channel>/preview/",
        views.PlatformNotificationTemplatePreviewView.as_view(),
        name="platform-notification-template-preview",
    ),
    path(
        "platform/notification-templates/<str:template_type>/<str:channel>/test-send/",
        views.PlatformNotificationTemplateTestSendView.as_view(),
        name="platform-notification-template-test-send",
    ),
    path(
        "platform/notification-templates/<str:template_type>/<str:channel>/",
        views.PlatformNotificationTemplateDetailView.as_view(),
        name="platform-notification-template-detail",
    ),
    *router.urls,
]
