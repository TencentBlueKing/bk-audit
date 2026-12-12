#!/usr/bin/env python3
"""Opt-in, repository-local worktree material bootstrap (Python 3.9+)."""
import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

STATE = "worktree-bootstrap"
MARKER = "# bk-audit-worktree-bootstrap-v1"
SKILL_LOCATIONS = (".agents/skills", "src/backend/.agents/skills", "src/frontend/.agents/skills")
CACHE_DIR_NAMES = {".cache", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def git(root, *args, allow_missing=False):
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        env.pop(name, None)
    result = subprocess.run(["git", "-C", str(root), *args], env=env, text=True, capture_output=True)
    if result.returncode and not (allow_missing and result.returncode == 1):
        raise ValueError(result.stderr.strip() or "Git command failed")
    return result.stdout.removesuffix("\n")


def identity(path):
    root = Path(git(path, "rev-parse", "--show-toplevel")).resolve()
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    return root, common


def share_path(value):
    if not isinstance(value, str) or "\\" in value or "\x00" in value:
        raise ValueError("Invalid share path")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Control characters are not allowed in share paths")
    parts = value.split("/")
    if parts[:3] != ["src", "backend", "debug"] or len(parts) < 4:
        raise ValueError("Only explicit topics below src/backend/debug/ may be shared")
    if any(not part or part.startswith(".") for part in parts):
        raise ValueError("Absolute, hidden and traversal paths are not allowed")
    return PurePosixPath(value)


def no_link_parents(root, rel):
    current = root
    for part in rel.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError("Symlink ancestor: " + str(current))
        if current.exists() and not current.is_dir():
            raise ValueError("Non-directory ancestor: " + str(current))


def state_dir(common):
    state = common / STATE
    if state.is_symlink():
        raise ValueError("State directory must not be a symlink")
    return state


def atomic_write(path, content, mode=0o600):
    if path.is_symlink():
        raise ValueError("Refusing to replace symlink: " + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
            name = out.name
            out.write(content)
            os.fchmod(out.fileno(), mode)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def validate_config(data, common):
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unsupported configuration")
    source_value = data.get("source_root")
    if not isinstance(source_value, str) or not Path(source_value).is_absolute():
        raise ValueError("source_root must be an absolute worktree root")
    source, source_common = identity(source_value)
    if source != Path(source_value).resolve() or source_common != common:
        raise ValueError("Source must be a worktree root in this same repository")
    shares = data.get("shares")
    if not isinstance(shares, list) or not shares:
        raise ValueError("At least one explicitly approved share is required")
    paths = [share_path(value) for value in shares]
    for i, path in enumerate(paths):
        for other in paths[:i]:
            if path == other or path in other.parents or other in path.parents:
                raise ValueError("Duplicate or overlapping shares")
    return source, paths


def load_config(common):
    path = state_dir(common) / "config.json"
    if path.is_symlink():
        raise ValueError("Configuration must not be a symlink")
    with path.open(encoding="utf-8") as stream:
        return validate_config(json.load(stream), common)


def skill_package_entries(package_root):
    """Read a local skill package without following any symlinks."""
    if package_root.is_symlink() or not package_root.is_dir():
        raise OSError("skill package is not a regular directory")
    entries = {}

    def visit(directory):
        for path in directory.iterdir():
            if path.name == ".git" or path.name in CACHE_DIR_NAMES:
                continue
            relative = path.relative_to(package_root).as_posix()
            if path.is_symlink():
                raise OSError("skill package contains a symlink")
            if path.is_dir():
                entries[relative] = ("directory", None)
                visit(path)
            elif path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(65536), b""):
                        digest.update(chunk)
                entries[relative] = ("file", digest.digest())
            else:
                raise OSError("skill package contains an unsupported entry")

    visit(package_root)
    return entries


def ensure_no_symlink_path(root, path):
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            raise OSError("skill package path contains a symlink")


def find_skill_files(root, location):
    skills_root = root / location
    try:
        ensure_no_symlink_path(root, skills_root)
        if not skills_root.is_dir():
            return False, False
        uncertain = False
        for package_root in skills_root.iterdir():
            if package_root.is_symlink():
                uncertain = True
                continue
            if not package_root.is_dir():
                continue
            skill_file = package_root / "SKILL.md"
            if skill_file.is_symlink():
                uncertain = True
            elif skill_file.is_file() and os.access(skill_file, os.R_OK):
                return True, uncertain
        return False, uncertain
    except OSError:
        return False, True


def compare_known_skill(root, source_value):
    """Compare one explicit local skill package with same-named installed copies."""
    try:
        source = Path(source_value)
        if not source.is_absolute():
            source = root / source
        # Inspect the original components before a lookup or resolve() can follow an alias.
        ensure_no_symlink_path(Path(source.anchor), source)
        if source.is_dir():
            source_root = source
        elif source.name == "SKILL.md":
            source_root = source.parent
        else:
            raise OSError("source must be a skill directory or SKILL.md")
        if (source_root / "SKILL.md").is_symlink() or not (source_root / "SKILL.md").is_file():
            raise OSError("source SKILL.md is missing or unreadable")
        source_entries = skill_package_entries(source_root)
        # Resolve trailing ".." only after checking the original package for symlinks.
        skill_name = source_root.resolve(strict=True).name
    except (OSError, RuntimeError, ValueError):
        print("INFO skill comparison: UNDETERMINABLE (known package is missing, unreadable or contains a symlink)")
        return 1

    found = False
    failures = 0
    for location in SKILL_LOCATIONS:
        relative = location + "/" + skill_name
        package_root = root / relative
        try:
            ensure_no_symlink_path(root, package_root)
            if not os.path.lexists(package_root):
                continue
            found = True
            if not package_root.is_dir():
                raise OSError("installed skill package is not a regular directory")
            skill_file = package_root / "SKILL.md"
            if skill_file.is_symlink() or not skill_file.is_file():
                print("INFO skill comparison: MISSING", relative + "/SKILL.md")
                failures += 1
                continue
            installed_entries = skill_package_entries(package_root)
        except (OSError, RuntimeError):
            print(
                "INFO skill comparison: UNDETERMINABLE",
                relative,
                "(installed package is unreadable or contains a symlink)",
            )
            failures += 1
            continue
        differences = sorted(
            path
            for path in source_entries.keys() | installed_entries.keys()
            if source_entries.get(path) != installed_entries.get(path)
        )
        if not differences:
            print("INFO skill comparison: MATCH", relative, "(package)")
        else:
            print("INFO skill comparison: DIFFERENT", relative, "(package paths:", ", ".join(differences) + ")")
            failures += 1
    if not found and not failures:
        print("INFO skill comparison: MISSING", skill_name, "in project skill locations")
        return 1
    return 1 if failures else 0


def check_or_apply(root, common, apply, skill_source=None):
    policy = state_dir(common) / "config.json"
    if not apply and not os.path.lexists(policy):
        source, shares = None, []
        print("INFO no material sharing policy; skipping shared topic checks")
    else:
        source, shares = load_config(common)
    failures = 0
    tracked = set(git(root, "ls-files", "-z").split("\x00"))
    for rel in ("AGENTS.md", "src/backend/AGENTS.md"):
        p = root / rel
        if p.is_file() and not p.is_symlink() and git(root, "ls-files", "--", rel):
            print("OK checkout instructions:", rel)
        else:
            print("MISSING/UNTRACKED checkout instructions:", rel, "(not copied from source)")
            failures += 1
    for rel in shares:
        try:
            no_link_parents(source, rel)
            no_link_parents(root, rel)
            src, dst = source / rel, root / rel
            if src.is_symlink() or not src.is_dir():
                raise ValueError("Source topic missing or symlink: " + str(src))
            ancestors = {str(parent) for parent in rel.parents}
            if any(
                name == str(rel) or name.startswith(str(rel) + "/") or name in ancestors for name in tracked if name
            ):
                raise ValueError("Target or ancestor contains tracked files: " + str(rel))
            if not git(root, "check-ignore", "--", str(rel), allow_missing=True):
                raise ValueError("Target must be Git-ignored: " + str(rel))
            if root == source:
                print("OK source topic:", rel)
                continue
            if dst.is_symlink() and dst.resolve() == src:
                print("OK shared topic:", rel)
            elif os.path.lexists(dst):
                raise ValueError("Existing target preserved: " + str(dst))
            elif apply:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(src, target_is_directory=True)
                print("LINKED topic:", rel)
            else:
                raise ValueError("Share not prepared: " + str(rel))
        except (ValueError, OSError, RuntimeError) as error:
            print("CONFLICT:", error)
            failures += 1
    found_skills = False
    uninspected_skills = False
    for location in SKILL_LOCATIONS:
        found, uncertain = find_skill_files(root, location)
        if found:
            print("INFO skill files found:", location)
            found_skills = True
        if uncertain:
            print("INFO skill files not inspected:", location, "(path contains a symlink or is unreadable)")
            uninspected_skills = True
    if not found_skills and not uninspected_skills:
        print("INFO no project skill files found in root, backend or frontend .agents/skills")
    elif not found_skills:
        print("INFO no readable project skill files confirmed")
    print("INFO client discovery and versions were not checked")
    if skill_source is not None:
        failures += compare_known_skill(root, skill_source)
    for location in ("src/backend/.env", "src/backend/config/local_settings.py", "src/backend/.venv"):
        path = root / location
        status = "missing"
        if path.is_symlink():
            status = "symlink" if path.exists() else "broken symlink"
        elif path.exists():
            status = "present"
        print(f"INFO backend path: {location} ({status})")
    return 1 if failures else 0


def install_hook(common):
    # A repository with per-worktree hooksPath needs an explicit integration decision.
    for entry in git(common, "--git-dir=" + str(common), "worktree", "list", "--porcelain", "-z").split("\x00"):
        if entry.startswith("worktree "):
            worktree = entry[len("worktree ") :]
            if Path(worktree).exists() and git(
                worktree, "config", "--null", "--get-all", "core.hooksPath", allow_missing=True
            ):
                raise ValueError("core.hooksPath configured; integrate explicitly, not replaced")
    hook = common / "hooks/post-checkout"
    if hook.parent.is_symlink() or hook.is_symlink():
        raise ValueError("Hook or hooks directory is a symlink")
    body = "\n".join(
        [
            "#!/bin/sh",
            MARKER,
            '[ "$3" = "1" ] || exit 0',
            'common=$(git rev-parse --path-format=absolute --git-common-dir) || exit 0',
            'if ! ' + shlex.quote(sys.executable) + ' "$common/' + STATE + '/bootstrap.py" apply; then',
            '  echo "WARNING: worktree created/checked out, but materials need attention; run bootstrap check." >&2',
            "fi",
            "exit 0",
            "",
        ]
    )
    if hook.exists() and hook.read_text(encoding="utf-8") != body:
        raise ValueError("Existing post-checkout preserved; explicit integration required")
    state = state_dir(common)
    # Pin the reviewed implementation, never execute a script from an arbitrary new branch.
    atomic_write(state / "bootstrap.py", Path(__file__).read_text(encoding="utf-8"))
    atomic_write(hook, body, mode=0o755)
    print("INSTALLED repository-local hook and reviewed runner snapshot; no global config changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", default=".", help="worktree or directory within it")
    subs = parser.add_subparsers(dest="command", required=True)
    config = subs.add_parser("configure", help="explicitly save local sharing policy")
    config.add_argument("--source-root", required=True)
    config.add_argument("--share", action="append", required=True, help="approved debug topic; repeatable")
    config.add_argument("--replace", action="store_true", help="replace existing local policy")
    check = subs.add_parser("check", help="read-only readiness check")
    check.add_argument(
        "--skill-source",
        help="optional local skill directory or SKILL.md to compare with same-named project copies",
    )
    subs.add_parser("apply", help="create missing links without replacing existing paths")
    subs.add_parser("install-hook", help="opt-in hook installation/update with stable runner snapshot")
    args = parser.parse_args()
    try:
        root, common = identity(args.worktree)
        if args.command == "configure":
            data = {"version": 1, "source_root": str(Path(args.source_root).absolute()), "shares": args.share}
            validate_config(data, common)
            path = state_dir(common) / "config.json"
            if os.path.lexists(path) and not args.replace:
                raise ValueError("Configuration exists; review it and use --replace explicitly")
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            print("SAVED local policy (does not apply links or install hook)")
            return 0
        if args.command == "install-hook":
            load_config(common)
            install_hook(common)
            return 0
        return check_or_apply(root, common, args.command == "apply", getattr(args, "skill_source", None))
    except (ValueError, OSError, RuntimeError) as error:
        print("ERROR:", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
