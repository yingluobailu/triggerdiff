"""Read workflow snapshots and changed paths without checking out a revision."""

from pathlib import Path, PurePosixPath
import os
import subprocess


class Repository:
    def __init__(self, cwd):
        self.root = cwd

    def git(self, *args):
        proc = subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=False)
        if proc.returncode:
            raise ValueError(proc.stderr.decode("utf-8", errors="replace").strip())
        return proc.stdout

    def commit(self, rev):
        return self.git("rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()

    def merge_base(self, left, right):
        try:
            bases = self.git("merge-base", "--all", left, right).decode().splitlines()
        except ValueError as error:
            if str(error):
                raise
            raise ValueError("no merge base in local Git history") from error
        if len(bases) != 1:
            raise ValueError("multiple merge bases; provide the changed paths directly")
        return bases[0]

    def changed(self, event, base, head):
        left, right = self.commit(base), self.commit(head)
        if event == "pull_request":
            left = self.merge_base(left, right)
        return self.changed_paths(left, right)

    def changed_paths(self, left, right):
        # Report both names of a rename as changed (one deletion and one addition).
        paths = self.git("diff", "--no-renames", "--name-only", "-z", left, right, "--").split(b"\0")
        return tuple(os.fsdecode(path) for path in paths if path)

    def workflows(self, source):
        if source.startswith("dir:"):
            return read_directory(self.root / source.removeprefix("dir:"))
        if source == "worktree":
            root = Path(os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\r\n")))
            return read_directory(root / ".github" / "workflows")
        revision = self.commit(source)
        entries = self.git("ls-tree", "-rz", "--full-tree", revision, "--", ".github/workflows/")
        result = {}
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            path = PurePosixPath(os.fsdecode(name))
            mode, kind, oid = meta.decode().split()
            if (len(path.parts) == 3 and path.suffix in (".yml", ".yaml")
                    and kind == "blob" and mode in ("100644", "100755")):
                result[path.name] = self.git("cat-file", "blob", oid)
        return result


def read_directory(root):
    if not root.exists():
        return {}
    return {path.name: path.read_bytes() for path in sorted(root.iterdir())
            if not path.is_symlink() and path.is_file() and path.suffix in (".yml", ".yaml")}
