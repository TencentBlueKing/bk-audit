# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing, software distributed under
the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from copy import deepcopy

from django.test import SimpleTestCase, override_settings

from services.web.databus.storage.serializers import (
    StorageCreateRequestSerializer,
    StorageListResponseSerializer,
    StorageUpdateRequestSerializer,
)
from tests.test_databus.storage.constants import STORAGE_DATA


@override_settings(BKBASE_API_VERSION="v4", BKPAAS_MULTI_TENANT_MODE=True)
class StorageDescriptionSerializerTest(SimpleTestCase):
    @staticmethod
    def _storage_response(**custom_option_overrides):
        response = deepcopy(STORAGE_DATA)
        response["cluster_config"]["custom_option"].update(custom_option_overrides)
        return response

    def test_storage_list_response_accepts_empty_description(self):
        serializer = StorageListResponseSerializer(data=self._storage_response(description=""))

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_storage_list_response_still_rejects_blank_required_field(self):
        serializer = StorageListResponseSerializer(data=self._storage_response(source_type=""))

        self.assertFalse(serializer.is_valid())
        self.assertIn("source_type", serializer.errors["cluster_config"]["custom_option"])

    def test_storage_create_and_update_requests_still_reject_empty_description(self):
        for serializer_class in (StorageCreateRequestSerializer, StorageUpdateRequestSerializer):
            with self.subTest(serializer=serializer_class.__name__):
                serializer = serializer_class(data={"description": ""})

                self.assertFalse(serializer.is_valid())
                self.assertIn("description", serializer.errors)
