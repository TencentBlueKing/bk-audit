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
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident
from typing import Callable, Dict, List, Optional
from unittest import mock

from django.db import close_old_connections, connection, transaction
from treebeard.exceptions import InvalidPosition

from apps.meta.constants import IAM_MANAGER_ROLE, SystemSourceTypeEnum
from apps.meta.handlers.system_sync import (
    IamSystemSyncer,
    IAMV3SystemSyncer,
    IAMV4SystemSyncer,
)
from apps.meta.models import (
    Namespace,
    ResourceType,
    ResourceTypeActionRelation,
    ResourceTypeMissingAncestor,
    ResourceTypeTreeLock,
    ResourceTypeTreeNode,
    System,
    SystemRole,
)
from apps.meta.resources import UpdateResourceType
from tests.base import FastTransactionTestCase


class ResourceTypeTreeTest(FastTransactionTestCase):
    """
    使用实际数据库事务验证资源类型和树结构的一致性
    """

    system_id = "tree-test"

    def create_resource(self, resource_type_id: str, parent: str = "", system_id: str = "") -> ResourceType:
        return ResourceType.objects.create(
            system_id=system_id or self.system_id,
            resource_type_id=resource_type_id,
            name=resource_type_id,
            ancestor=[parent] if parent else [],
        )

    def create_iam_system(self, syncer: IamSystemSyncer, instance_id: str) -> System:
        return System.objects.create(
            system_id=System.build_system_id(syncer.source_type, instance_id),
            instance_id=instance_id,
            source_type=syncer.source_type,
            namespace=syncer.default_ns,
            name=instance_id,
            name_en=instance_id,
        )

    def move_resource(self, resource: ResourceType, parent: str = ""):
        rt = ResourceType.objects.get(pk=resource.pk)
        rt.ancestor = [parent] if parent else []
        rt.save(update_fields=["ancestor"])

    def assert_parent(self, resource: ResourceType, parent: str = ""):
        rt = ResourceType.objects.get(pk=resource.pk)
        self.assertEqual(rt.ancestor, [parent] if parent else [])
        actual_parent = rt.tree_node.get_parent()
        self.assertEqual(actual_parent.related.resource_type_id if actual_parent else "", parent)

    def assert_consistent_tree(self):
        """
        核对一一对应、根节点、连续区间、深度和实际祖先链
        """
        resources = {rt.pk: rt for rt in ResourceType.objects.all()}
        nodes = list(ResourceTypeTreeNode.objects.order_by("tree_id", "lft"))
        self.assertCountEqual([node.related_id for node in nodes], resources)
        trees: Dict[int, List[ResourceTypeTreeNode]] = defaultdict(list)
        for node in nodes:
            trees[node.tree_id].append(node)

        for tree_nodes in trees.values():
            boundaries = [boundary for node in tree_nodes for boundary in (node.lft, node.rgt)]
            self.assertEqual(sorted(boundaries), list(range(1, len(tree_nodes) * 2 + 1)))
            self.assertEqual(sum(node.depth == 1 for node in tree_nodes), 1)
            stack: List[ResourceTypeTreeNode] = []
            for node in tree_nodes:
                self.assertLess(node.lft, node.rgt)
                while stack and stack[-1].rgt < node.lft:
                    stack.pop()
                rt = resources[node.related_id]
                self.assertEqual(node.depth, len(stack) + 1)
                if stack:
                    parent = stack[-1]
                    self.assertLess(node.rgt, parent.rgt)
                    parent_rt = resources[parent.related_id]
                    self.assertEqual(rt.system_id, parent_rt.system_id)
                    self.assertEqual(rt.ancestor, [parent_rt.resource_type_id])
                else:
                    self.assertEqual(node.lft, 1)
                    self.assertEqual(node.rgt, len(tree_nodes) * 2)
                    self.assertEqual(rt.ancestor, [])
                self.assertEqual(
                    rt.ancestors, [resources[item.related_id].resource_type_id for item in reversed(stack)]
                )
                stack.append(node)

    def run_concurrent_writes(
        self,
        first: Callable[[], None],
        second: Callable[[], None],
        before_first_commit: Optional[Callable[[], None]] = None,
    ):
        """
        让 T1 写完后停在提交前，T2 竞争同一行锁，再允许 T1 提交
        """
        first_written = Event()
        second_attempting = Event()
        second_acquired = Event()
        allow_first_commit = Event()
        original_acquire = ResourceTypeTreeLock.acquire
        second_thread_id: Optional[int] = None
        thread_connections: Dict[str, int] = {}

        def acquire():
            if get_ident() == second_thread_id:
                second_attempting.set()
                original_acquire()
                second_acquired.set()
            else:
                original_acquire()

        def run(label: str, action: Callable[[], None]):
            nonlocal second_thread_id
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT CONNECTION_ID()")
                    thread_connections[label] = cursor.fetchone()[0]
                if label == "T2":
                    second_thread_id = get_ident()
                with transaction.atomic():
                    action()
                    if label == "T1":
                        first_written.set()
                        if not allow_first_commit.wait(timeout=10):
                            raise TimeoutError("T1 等待提交同步点超时")
                        if before_first_commit is not None:
                            before_first_commit()
            finally:
                connection.close()

        with mock.patch.object(ResourceTypeTreeLock, "acquire", side_effect=acquire):
            with ThreadPoolExecutor(max_workers=2) as executor:
                first_future = executor.submit(run, "T1", first)
                try:
                    self.assertTrue(first_written.wait(timeout=10), "T1 未完成事务内写入")
                    second_future = executor.submit(run, "T2", second)
                    self.assertTrue(second_attempting.wait(timeout=10), "T2 未尝试获取树写入锁")
                    self.assertFalse(second_acquired.wait(timeout=0.2), "T1 提交前 T2 已获得树写入锁")
                finally:
                    allow_first_commit.set()
                first_future.result(timeout=10)
                second_future.result(timeout=10)

        self.assertTrue(second_acquired.is_set())
        self.assertNotEqual(thread_connections["T1"], thread_connections["T2"])

    def run_sync_during_remote_request(
        self,
        sync: Callable[[], None],
        concurrent_write: Callable[[], None],
        remote_started: Event,
        release_remote: Event,
    ):
        """
        使用生产环境隔离级别，在 IAM 请求等待期间提交另一个独立事务
        """

        def run(action: Callable[[], None]):
            close_old_connections()
            with connection.cursor() as cursor:
                cursor.execute("SELECT @@SESSION.transaction_isolation")
                original_isolation = cursor.fetchone()[0]
                cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cursor.execute("SELECT @@SESSION.transaction_isolation")
                self.assertEqual(cursor.fetchone()[0], "REPEATABLE-READ")
            try:
                action()
            finally:
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("SET SESSION transaction_isolation = %s", [original_isolation])
                finally:
                    connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            sync_future = executor.submit(run, sync)
            try:
                self.assertTrue(remote_started.wait(timeout=10), "同步事务未到达 IAM 请求同步点")
                # 远程请求返回之前，另一事务必须能够完成树写入并提交
                executor.submit(run, concurrent_write).result(timeout=5)
            finally:
                release_remote.set()
            sync_future.result(timeout=10)

    def test_concurrent_create_first_roots(self):
        self.assertFalse(ResourceTypeTreeNode.objects.exists())
        self.run_concurrent_writes(
            lambda: self.create_resource("root-a"),
            lambda: self.create_resource("root-b", system_id="other-tree-test"),
        )
        self.assertEqual(ResourceTypeTreeNode.get_root_nodes().count(), 2)
        self.assert_consistent_tree()

    def test_concurrent_create_roots_when_lock_record_is_missing(self):
        # 原生 TransactionTestCase flush 后可能清除迁移创建的固定锁记录
        ResourceTypeTreeLock.objects.filter(pk=1).delete()
        self.run_concurrent_writes(
            lambda: self.create_resource("root-a"),
            lambda: self.create_resource("root-b"),
        )
        self.assertEqual(list(ResourceTypeTreeLock.objects.values_list("pk", flat=True)), [1])
        self.assert_consistent_tree()

    def test_concurrent_create_roots_in_existing_forest(self):
        self.create_resource("existing")
        self.run_concurrent_writes(
            lambda: self.create_resource("root-a"),
            lambda: self.create_resource("root-b"),
        )
        self.assertEqual(ResourceTypeTreeNode.get_root_nodes().count(), 3)
        self.assert_consistent_tree()

    def test_concurrent_moves_to_same_parent(self):
        self.create_resource("source")
        self.create_resource("target")
        first = self.create_resource("first", "source")
        second = self.create_resource("second", "source")
        descendant = self.create_resource("descendant", "first")
        self.run_concurrent_writes(
            lambda: self.move_resource(first, "target"),
            lambda: self.move_resource(second, "target"),
        )
        self.assert_parent(first, "target")
        self.assert_parent(second, "target")
        self.assert_parent(descendant, "first")
        self.assert_consistent_tree()

    def test_update_resource_name_does_not_overwrite_concurrent_move(self):
        self.create_resource("old-parent")
        self.create_resource("new-parent")
        moved = self.create_resource("moved", "old-parent")

        def update_name():
            result = UpdateResourceType().request(
                {
                    "unique_id": moved.unique_id,
                    "system_id": moved.system_id,
                    "resource_type_id": moved.resource_type_id,
                    "name": "renamed",
                }
            )
            self.assertEqual(result["name"], "renamed")
            self.assertEqual(result["ancestor"], ["new-parent"])

        self.run_concurrent_writes(lambda: self.move_resource(moved, "new-parent"), update_name)
        self.assertEqual(ResourceType.objects.get(pk=moved.pk).name, "renamed")
        self.assert_parent(moved, "new-parent")
        self.assert_consistent_tree()

    def test_sync_systems_locks_tree_before_system_row_updates(self):
        syncer = IAMV4SystemSyncer()
        Namespace.objects.get_or_create(namespace=syncer.default_ns, defaults={"name": syncer.default_ns})
        source_type = SystemSourceTypeEnum.IAM_V4.value
        retained, obsolete = [
            System.objects.create(
                system_id=System.build_system_id(source_type, instance_id),
                instance_id=instance_id,
                source_type=source_type,
                namespace=syncer.default_ns,
                name=instance_id,
                name_en=instance_id,
            )
            for instance_id in ("retained", "obsolete")
        ]
        retained_pk = retained.pk
        obsolete_pk = obsolete.pk
        self.create_resource("retained-resource", system_id=retained.system_id)
        self.create_resource("obsolete-resource", system_id=obsolete.system_id)

        def sync_systems():
            syncer.sync_systems()

        def delete_system():
            retained.delete()

        # T1 先持有树写入锁，T2 同时需要更新 retained 并删除 obsolete
        # T2 必须在锁定 retained 的系统行之前等待树写入锁，T1 才能完成删除
        with mock.patch.object(
            syncer, "get_iam_systems", return_value={"retained": [{"id": "retained", "name": "updated"}]}
        ):
            self.run_concurrent_writes(ResourceTypeTreeLock.acquire, sync_systems, before_first_commit=delete_system)

        self.assertFalse(System.objects.filter(pk__in=[retained_pk, obsolete_pk]).exists())
        self.assert_consistent_tree()

    def test_sync_resources_actions_uses_fresh_snapshot(self):
        syncer = IAMV4SystemSyncer()
        system = self.create_iam_system(syncer, "sync-root")
        self.create_resource("initial-root")
        remote_started = Event()
        release_remote = Event()

        def get_resources_actions(instance_ids: List[str]):
            self.assertIn(system.instance_id, instance_ids)
            remote_started.set()
            self.assertTrue(release_remote.wait(timeout=10))
            return {
                system.instance_id: {
                    "resource_types": [{"id": "iam-root", "name": "iam-root", "name_en": "iam-root", "ancestors": []}],
                    "actions": [],
                }
            }

        with mock.patch.object(syncer, "get_resources_actions", side_effect=get_resources_actions):
            self.run_sync_during_remote_request(
                syncer.sync_resources_actions,
                lambda: self.create_resource("concurrent-root"),
                remote_started,
                release_remote,
            )

        self.assertEqual(ResourceTypeTreeNode.get_root_nodes().count(), 3)
        self.assertTrue(ResourceType.objects.filter(system_id=system.system_id, resource_type_id="iam-root").exists())
        self.assert_consistent_tree()

    def test_sync_resources_actions_skips_system_deleted_during_iam_request(self):
        syncer = IAMV4SystemSyncer()
        system = self.create_iam_system(syncer, "obsolete")
        system_id = system.system_id
        remote_started = Event()
        release_remote = Event()

        def get_resources_actions(instance_ids: List[str]):
            self.assertIn(system.instance_id, instance_ids)
            remote_started.set()
            self.assertTrue(release_remote.wait(timeout=10))
            return {
                system.instance_id: {
                    "resource_types": [{"id": "iam-root", "name": "iam-root", "name_en": "iam-root", "ancestors": []}],
                    "actions": [],
                }
            }

        with mock.patch.object(syncer, "get_resources_actions", side_effect=get_resources_actions):
            self.run_sync_during_remote_request(
                syncer.sync_resources_actions, system.delete, remote_started, release_remote
            )

        self.assertFalse(System.objects.filter(system_id=system_id).exists())
        self.assertFalse(ResourceType.objects.filter(system_id=system_id).exists())
        self.assert_consistent_tree()

    def test_sync_systems_deletes_resources_created_during_iam_request(self):
        syncer = IAMV4SystemSyncer()
        system = self.create_iam_system(syncer, "obsolete")
        remote_started = Event()
        release_remote = Event()

        def get_iam_systems():
            remote_started.set()
            self.assertTrue(release_remote.wait(timeout=10))
            return {}

        with mock.patch.object(syncer, "get_iam_systems", side_effect=get_iam_systems):
            self.run_sync_during_remote_request(
                syncer.sync_systems,
                lambda: self.create_resource("concurrent-root", system_id=system.system_id),
                remote_started,
                release_remote,
            )

        self.assertFalse(System.objects.filter(pk=system.pk).exists())
        self.assertFalse(ResourceType.objects.filter(system_id=system.system_id).exists())
        self.assert_consistent_tree()

    def test_sync_iam_v3_roles_does_not_hold_tree_lock_during_request(self):
        syncer = IAMV3SystemSyncer()
        retained = self.create_iam_system(syncer, "retained")
        obsolete = self.create_iam_system(syncer, "obsolete")
        self.create_resource("obsolete-resource", system_id=obsolete.system_id)
        remote_started = Event()
        release_remote = Event()
        remote_transactions = []

        def get_system_roles(iam_requests):
            self.assertEqual(iam_requests, [{"system_id": retained.instance_id}])
            remote_transactions.append(connection.in_atomic_block)
            remote_started.set()
            self.assertTrue(release_remote.wait(timeout=10))
            return [{"id": retained.instance_id, IAM_MANAGER_ROLE: ["admin"]}]

        with (
            mock.patch.object(
                syncer, "get_iam_systems", return_value={"retained": [{"id": "retained", "name": "updated"}]}
            ),
            mock.patch(
                "apps.meta.handlers.system_sync.api.bk_iam.get_system_roles.bulk_request", side_effect=get_system_roles
            ),
        ):
            self.run_sync_during_remote_request(
                syncer.sync_systems,
                lambda: self.create_resource("concurrent-root"),
                remote_started,
                release_remote,
            )

        self.assertEqual(remote_transactions, [False])
        retained.refresh_from_db()
        self.assertEqual(retained.name_en, "updated")
        self.assertTrue(SystemRole.objects.filter(system_id=retained.system_id, username="admin").exists())
        self.assertFalse(System.objects.filter(pk=obsolete.pk).exists())
        self.assertFalse(ResourceType.objects.filter(system_id=obsolete.system_id).exists())
        self.assert_consistent_tree()

    def test_sync_iam_v3_role_write_failure_rolls_back_system_changes(self):
        syncer = IAMV3SystemSyncer()
        retained = self.create_iam_system(syncer, "retained")
        obsolete = self.create_iam_system(syncer, "obsolete")
        resource = self.create_resource("obsolete-resource", system_id=obsolete.system_id)

        with (
            mock.patch.object(
                syncer, "get_iam_systems", return_value={"retained": [{"id": "retained", "name": "updated"}]}
            ),
            mock.patch(
                "apps.meta.handlers.system_sync.api.bk_iam.get_system_roles.bulk_request",
                return_value=[{"id": "retained", IAM_MANAGER_ROLE: ["admin"]}],
            ),
            mock.patch.object(SystemRole.objects, "bulk_create", side_effect=RuntimeError("role write failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "role write failed"):
                syncer.sync_systems()

        retained.refresh_from_db()
        self.assertEqual(retained.name_en, "retained")
        self.assertTrue(System.objects.filter(pk=obsolete.pk).exists())
        self.assertTrue(ResourceType.objects.filter(pk=resource.pk).exists())
        self.assertFalse(SystemRole.objects.filter(system_id=retained.system_id, username="admin").exists())
        self.assert_consistent_tree()

    def test_move_into_parent_before_concurrent_delete(self):
        parent = self.create_resource("parent")
        child = self.create_resource("child", "parent")
        moved = self.create_resource("moved")
        descendant = self.create_resource("descendant", "moved")
        parent_pk = parent.pk

        def delete_parent():
            # 在获取树写入锁前读取并缓存旧节点，删除必须按锁后的最新树结构执行
            rt = ResourceType.objects.get(pk=parent_pk)
            self.assertEqual(rt.tree_node.get_children().count(), 1)
            rt.delete()

        self.run_concurrent_writes(lambda: self.move_resource(moved, "parent"), delete_parent)
        self.assertFalse(ResourceType.objects.filter(pk=parent_pk).exists())
        self.assert_parent(child)
        self.assert_parent(moved)
        self.assert_parent(descendant, "moved")
        self.assert_consistent_tree()

    def test_delete_parent_before_concurrent_move(self):
        parent = self.create_resource("parent")
        moved = self.create_resource("moved", "parent")
        sibling = self.create_resource("sibling", "parent")
        descendant = self.create_resource("descendant", "moved")
        self.create_resource("target")
        parent_pk = parent.pk
        self.run_concurrent_writes(parent.delete, lambda: self.move_resource(moved, "target"))
        self.assertFalse(ResourceType.objects.filter(pk=parent_pk).exists())
        self.assert_parent(moved, "target")
        self.assert_parent(sibling)
        self.assert_parent(descendant, "moved")
        self.assert_consistent_tree()

    def test_move_out_before_concurrent_delete(self):
        parent = self.create_resource("parent")
        moved = self.create_resource("moved", "parent")
        sibling = self.create_resource("sibling", "parent")
        self.create_resource("target")
        parent_pk = parent.pk
        self.run_concurrent_writes(lambda: self.move_resource(moved, "target"), parent.delete)
        self.assertFalse(ResourceType.objects.filter(pk=parent_pk).exists())
        self.assert_parent(moved, "target")
        self.assert_parent(sibling)
        self.assert_consistent_tree()

    def test_move_to_deleted_parent_rolls_back(self):
        parent = self.create_resource("parent")
        moved = self.create_resource("moved")
        parent_pk = parent.pk

        def move_to_parent():
            with self.assertRaisesRegex(ResourceTypeMissingAncestor, "父节点 parent 不存在"):
                self.move_resource(moved, "parent")

        self.run_concurrent_writes(parent.delete, move_to_parent)
        self.assertFalse(ResourceType.objects.filter(pk=parent_pk).exists())
        self.assert_parent(moved)
        self.assert_consistent_tree()

    def test_save_move_and_delete(self):
        parent = self.create_resource("parent")
        first = self.create_resource("first", "parent")
        second = self.create_resource("second", "parent")
        descendant = self.create_resource("descendant", "first")
        ResourceTypeActionRelation.objects.create(system_id=self.system_id, resource_type_id="parent", action_id="view")
        self.assert_consistent_tree()

        first.name = "renamed"
        first.save(update_fields=["name"])
        self.assertEqual(ResourceType.objects.get(pk=first.pk).name, "renamed")
        self.move_resource(first)
        self.assert_parent(first)
        self.move_resource(first, "parent")
        self.assert_consistent_tree()

        parent_pk = parent.pk
        parent.delete()
        self.assertFalse(ResourceType.objects.filter(pk=parent_pk).exists())
        self.assertFalse(ResourceTypeActionRelation.objects.filter(resource_type_id="parent").exists())
        self.assert_parent(first)
        self.assert_parent(second)
        self.assert_parent(descendant, "first")
        self.assert_consistent_tree()

    def test_invalid_parent_and_cycle_roll_back(self):
        parent = self.create_resource("parent")
        child = self.create_resource("child", "parent")
        with self.assertRaisesRegex(ResourceTypeMissingAncestor, "父节点 missing 不存在"):
            self.create_resource("invalid", "missing")
        self.assertFalse(ResourceType.objects.filter(resource_type_id="invalid").exists())
        with self.assertRaisesRegex(ValueError, "循环依赖"):
            self.move_resource(parent, "child")
        self.assert_parent(parent)
        self.assert_parent(child, "parent")
        self.assert_consistent_tree()

    def test_delete_rolls_back_partial_child_migration(self):
        parent = self.create_resource("parent")
        first = self.create_resource("first", "parent")
        second = self.create_resource("second", "parent")
        original_move = ResourceTypeTreeNode.move

        def move(node: ResourceTypeTreeNode, target: ResourceTypeTreeNode, pos: Optional[str] = None):
            if node.related_id == second.pk:
                raise InvalidPosition("test failure after first child migration")
            original_move(node, target, pos=pos)

        with mock.patch.object(ResourceTypeTreeNode, "move", move):
            with self.assertRaises(InvalidPosition):
                parent.delete()
        self.assert_parent(first, "parent")
        self.assert_parent(second, "parent")
        self.assert_consistent_tree()
