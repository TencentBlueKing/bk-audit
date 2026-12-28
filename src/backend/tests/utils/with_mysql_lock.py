"""同机共享 MySQL 时，按实例串行运行需要建库或迁移的测试命令。"""

import fcntl
import os
import sys
from pathlib import Path


def main() -> None:
    # 旧 worktree 可以从外层包住 make，子命令不应再等待自己持有的锁。
    path = Path(os.environ.pop("TEST_MYSQL_LOCK"))
    if not path.is_absolute():
        sys.exit("TEST_MYSQL_LOCK 请使用各 worktree 共用的绝对路径")

    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"正在等待共享 MySQL 测试锁 {path}", file=sys.stderr, flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)

        # 由原命令继承锁和信号，进程退出即释放。删除锁文件会让后来的任务锁住不同的 inode。
        os.set_inheritable(lock.fileno(), True)
        os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
