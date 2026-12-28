"""用独立进程验证测试排队，不连接数据库，也不运行实际套件。"""

import os
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
WRAPPER = BACKEND / "tests/utils/with_mysql_lock.py"


@unittest.skipUnless(os.name == "posix", "本地测试锁使用 POSIX 文件锁")
class WorktreeMySQLLockTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lock = str(self.directory / "shared.lock")

    def start_command(self, script, lock):
        process = self.enterContext(
            subprocess.Popen(
                [sys.executable, str(WRAPPER), sys.executable, "-c", script],
                env=dict(os.environ, TEST_MYSQL_LOCK=lock),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )
        self.addCleanup(process.kill)
        return process

    def test_command_holds_lock_until_exit(self):
        first = self.start_command("print('ready', flush=True); input(); raise SystemExit(7)", self.lock)
        self.assertTrue(select.select([first.stdout], [], [], 5)[0])
        self.assertEqual(first.stdout.readline(), b"ready\n")

        second = self.start_command("print('done')", self.lock)
        self.assertTrue(select.select([second.stderr], [], [], 5)[0])
        self.assertIn(self.lock.encode(), second.stderr.readline())
        self.assertIsNone(second.poll())

        other = self.start_command("print('other')", str(self.directory / "other.lock"))
        self.assertEqual(other.communicate(timeout=5)[0], b"other\n")
        first.communicate(b"\n", timeout=5)
        self.assertEqual(first.returncode, 7)
        self.assertEqual(second.communicate(timeout=5)[0], b"done\n")
        self.assertEqual(second.returncode, 0)

    def test_make_preserves_pytest_arguments_with_and_without_lock(self):
        for lock in ("", self.lock):
            with self.subTest(lock=lock):
                result = subprocess.run(
                    ["make", "-s", "test-all", f"PYTHON={sys.executable}", "PYTEST=echo", "TEST_ARGS=--reuse-db"],
                    cwd=BACKEND,
                    # 模拟独立终端，避免 MAKEFLAGS 把外层 make 命令行指定的锁传给测试用的 make。
                    env={"PATH": os.environ["PATH"], "TEST_MYSQL_LOCK": lock},
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.stdout.splitlines(), ["-m not special --reuse-db", "-m special --reuse-db"])
        self.assertTrue(Path(self.lock).is_file())

    def test_relative_path_would_create_a_separate_lock_per_worktree(self):
        process = self.start_command("print('unexpected')", "relative.lock")
        stdout, stderr = process.communicate(timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(stdout, b"")
        self.assertIn(b"TEST_MYSQL_LOCK", stderr)
