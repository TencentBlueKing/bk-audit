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

import io
import zipfile
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import openpyxl
import pytest
from bk_resource import resource
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.urls import resolve, reverse
from openpyxl.worksheet._reader import WorkSheetParser
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.meta.models import DataMap
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.service import PermissionService
from core.exceptions import PermissionException
from services.web.query.utils.formatter import HitsFormatter
from services.web.strategy_v2.utils.field_value import FieldValueHandler

DATA_FIELD = "snapshot_user_info__department"
HEADER = ("data_field", "data_key", "data_alias")
NEW_ROWS = [(DATA_FIELD, "demo", "Updated"), (DATA_FIELD, "added", "Added")]


def make_workbook(rows, *, trailing_row_height=None):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(HEADER)
    for row in rows:
        sheet.append(row)
    if trailing_row_height is not None:
        sheet.row_dimensions[sheet.max_row + 1].height = trailing_row_height
    with io.BytesIO() as output:
        workbook.save(output)
        return output.getvalue()


@pytest.fixture
def original_rows(db):
    rows = [(DATA_FIELD, "demo", "Original"), (DATA_FIELD, "other", "Old alias"), ("unrelated", "keep", "Keep")]
    DataMap.objects.bulk_create(
        [DataMap(data_field=field, data_key=key, data_alias=alias) for field, key, alias in rows]
    )
    return rows


def stored_rows():
    return list(DataMap.objects.values_list("data_field", "data_key", "data_alias"))


@pytest.fixture
def upload():
    path = reverse("data_map-upload-file")
    route = resolve(path)

    def post(content, name="dictionary.xlsx", authenticated=True):
        request = APIRequestFactory().post(path, {"file": SimpleUploadedFile(name, content)}, format="multipart")
        if authenticated:
            force_authenticate(request, user=SimpleNamespace(is_authenticated=True, username="datamap-test"))
        return route.func(request, *route.args, **route.kwargs)

    return post


@pytest.fixture
def platform_upload(upload):
    with mock.patch.object(PermissionService, "is_allowed", return_value=True) as is_allowed:
        yield upload
        is_allowed.assert_called_with(action=ActionEnum.MANAGE_PLATFORM, resources=[], raise_exception=True)


@pytest.mark.parametrize(
    "authenticated, granted_actions",
    [(False, ()), (True, ()), (True, (ActionEnum.MANAGE_SCENE,))],
    ids=["anonymous", "signed-in", "scene-manager"],
)
def test_upload_requires_platform_permission_before_opening_workbook(
    upload, original_rows, authenticated, granted_actions
):
    def check_action(*, action, resources, raise_exception):
        assert raise_exception
        if action not in granted_actions:
            raise PermissionException(action_name=action.name, permission=[])
        return True

    content = make_workbook(NEW_ROWS)
    with (
        mock.patch.object(PermissionService, "is_allowed", side_effect=check_action) as is_allowed,
        mock.patch.object(openpyxl, "load_workbook") as load_workbook,
    ):
        response = upload(content, authenticated=authenticated)

    assert response.status_code == 403
    load_workbook.assert_not_called()
    if authenticated:
        is_allowed.assert_called_once_with(action=ActionEnum.MANAGE_PLATFORM, resources=[], raise_exception=True)
    else:
        is_allowed.assert_not_called()
    assert stored_rows() == original_rows


def test_platform_upload_replaces_only_uploaded_fields(platform_upload, original_rows):
    response = platform_upload(make_workbook(NEW_ROWS), name="dictionary.XLSX")

    assert response.status_code == 200
    assert list(response.data) == [
        {"data_field": field, "data_key": key, "data_alias": alias} for field, key, alias in sorted(NEW_ROWS)
    ]
    assert stored_rows() == sorted([*NEW_ROWS, original_rows[-1]])

    with mock.patch("services.web.query.utils.formatter.asymmetric_cipher.encrypt", side_effect=lambda value: value):
        result = HitsFormatter({"snapshot_user_info": {"department": "demo"}}, []).value
    assert result["snapshot_user_info"]["department"] == "Updated"
    assert FieldValueHandler("snapshot_user_info.department", namespace="example").values == [
        {"value": "added", "label": "Added"},
        {"value": "demo", "label": "Updated"},
    ]


@pytest.mark.parametrize("name, use_workbook", [("dictionary.xls", True), ("dictionary.xlsx", False)])
def test_invalid_upload_is_rejected_before_opening_workbook(platform_upload, original_rows, name, use_workbook):
    content = make_workbook(NEW_ROWS) if use_workbook else b"Not an Excel file"
    with mock.patch.object(openpyxl, "load_workbook") as load_workbook:
        response = platform_upload(content, name=name)

    assert response.status_code == 400
    load_workbook.assert_not_called()
    assert stored_rows() == original_rows


def test_zip_without_workbook_returns_bad_request(platform_upload, original_rows):
    with io.BytesIO() as output:
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("example.txt", "This is a ZIP, but it is not an Excel workbook")
        response = platform_upload(output.getvalue())

    assert response.status_code == 400
    assert stored_rows() == original_rows


@pytest.mark.parametrize(
    "limit_name",
    ["max_upload_size", "max_archive_entries", "max_uncompressed_size", "max_data_rows"],
)
@pytest.mark.parametrize("over_limit", [False, True], ids=["at-limit", "over-limit"])
def test_upload_budget_boundaries(platform_upload, original_rows, limit_name, over_limit):
    content = make_workbook(NEW_ROWS)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        sizes = {
            "max_upload_size": len(content),
            "max_archive_entries": len(archive.infolist()),
            "max_uncompressed_size": sum(member.file_size for member in archive.infolist()),
            "max_data_rows": len(NEW_ROWS),
        }

    with (
        mock.patch.object(type(resource.meta.upload_data_map_file), limit_name, sizes[limit_name] - over_limit),
        mock.patch.object(openpyxl, "load_workbook", wraps=openpyxl.load_workbook) as load_workbook,
    ):
        response = platform_upload(content)

    if over_limit:
        assert response.status_code == 400
        assert stored_rows() == original_rows
        if limit_name != "max_data_rows":
            load_workbook.assert_not_called()
    else:
        assert response.status_code == 200
        assert stored_rows() == sorted([*NEW_ROWS, original_rows[-1]])
        assert load_workbook.call_args.kwargs["read_only"] is True


def test_archive_read_stops_at_actual_byte_budget(platform_upload, original_rows):
    content = make_workbook(NEW_ROWS)
    with (
        mock.patch.object(type(resource.meta.upload_data_map_file), "max_uncompressed_size", 4),
        mock.patch("apps.meta.resources.zipfile.ZipFile") as zip_file,
        mock.patch.object(openpyxl, "load_workbook") as load_workbook,
    ):
        archive = zip_file.return_value.__enter__.return_value
        archive.infolist.return_value = [SimpleNamespace(file_size=3, compress_type=zipfile.ZIP_STORED, flag_bits=0)]
        stream = mock.Mock(wraps=io.BytesIO(b"123456"))
        archive.open.return_value.__enter__.return_value = stream
        response = platform_upload(content)

    assert response.status_code == 400
    stream.read.assert_called_once_with(5)
    load_workbook.assert_not_called()
    assert stored_rows() == original_rows


@pytest.mark.parametrize("invalid_row", [(DATA_FIELD, "demo"), (DATA_FIELD, "demo", "New alias", "Extra")])
def test_bad_columns_after_valid_row_preserve_existing_maps(platform_upload, original_rows, invalid_row):
    response = platform_upload(make_workbook([NEW_ROWS[0], invalid_row]))

    assert response.status_code == 400
    assert stored_rows() == original_rows


@pytest.mark.parametrize("field_name", HEADER)
@pytest.mark.parametrize("length, expected_status", [(255, 200), (256, 400)])
def test_cell_length_limit(platform_upload, original_rows, field_name, length, expected_status):
    row = dict(zip(HEADER, NEW_ROWS[1]))
    row[field_name] = "字" * length
    response = platform_upload(make_workbook([NEW_ROWS[0], tuple(row.values())]))

    assert response.status_code == expected_status
    if expected_status == 200:
        assert row in response.data
        assert DataMap.objects.filter(**row).exists()
    else:
        assert "255" in str(response.data)
        assert stored_rows() == original_rows


def test_bulk_insert_failure_rolls_back_deleted_rows(original_rows):
    rows = [NEW_ROWS[0], NEW_ROWS[0]]
    file = SimpleUploadedFile("dictionary.xlsx", make_workbook(rows))

    with pytest.raises(IntegrityError):
        resource.meta.upload_data_map_file.request(file=file)

    assert stored_rows() == original_rows


def test_duration_key_keeps_legacy_value(platform_upload, original_rows):
    key = timedelta(hours=25)
    DataMap.objects.create(data_field=DATA_FIELD, data_key=str(key), data_alias="Previous duration alias")

    response = platform_upload(make_workbook([(DATA_FIELD, key, "Updated duration alias")]))

    assert response.status_code == 200
    assert stored_rows() == [(DATA_FIELD, "1 day, 1:00:00", "Updated duration alias"), original_rows[-1]]
    assert DataMap.get_alias(DATA_FIELD, "1 day, 1:00:00") == "Updated duration alias"


def test_trailing_row_height_does_not_reject_upload(platform_upload, original_rows):
    with_gap = make_workbook([NEW_ROWS[0], (), NEW_ROWS[1]], trailing_row_height=24)
    assert platform_upload(with_gap).status_code == 400
    assert stored_rows() == original_rows

    response = platform_upload(make_workbook(NEW_ROWS, trailing_row_height=24))

    assert response.status_code == 200
    assert stored_rows() == sorted([*NEW_ROWS, original_rows[-1]])


def test_extra_column_is_rejected_regardless_of_cell_order(platform_upload, original_rows):
    content = make_workbook([NEW_ROWS[0], (*NEW_ROWS[1], "Extra")])
    parse = WorkSheetParser.parse

    def parse_out_of_order(parser):
        for row_number, cells in parse(parser):
            if row_number == 3:
                cells = [cells[-1], *cells[:-1]]
            yield row_number, cells

    with mock.patch.object(WorkSheetParser, "parse", parse_out_of_order):
        response = platform_upload(content)

    assert response.status_code == 400
    assert stored_rows() == original_rows


def test_unsupported_zip_entry_returns_bad_request(platform_upload, original_rows):
    content = make_workbook(NEW_ROWS)
    with (
        mock.patch.object(zipfile.ZipFile, "open", side_effect=NotImplementedError),
        mock.patch.object(openpyxl, "load_workbook") as load_workbook,
    ):
        response = platform_upload(content)

    assert response.status_code == 400
    load_workbook.assert_not_called()
    assert stored_rows() == original_rows
