"""
The real working tree, and the safety net that makes editing it survivable.

An agent that writes into a temp directory which is then deleted is a demo. To
be a tool it has to edit the files you actually care about — which is only
reasonable if every turn is revertible.

Three guarantees:

* **Containment.** Nothing is written outside the repo root, whatever the model
  or the caller asks for.
* **Read-before-write.** A file must be read this session, and be unchanged
  since that read, before it can be edited. Otherwise an edit silently discards
  whatever you changed in your editor while the agent was thinking.
* **Checkpoints.** Before each turn the working tree is committed to a scratch
  ref, using a throwaway index so your real index and HEAD are never touched.

The gitignore walk and the checkpoint both delegate to git plumbing. Writing a
gitignore matcher or an undo stack by hand would be more code and less correct.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

#: Directories never worth showing an agent, even if git would list them.
ALWAYS_SKIP = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
}

#: Where codepilot keeps its own session logs. Never restored, never deleted:
#: the record of what happened must outlive an undo of what happened.
STATE_DIR = ".codepilot"


class WorkspaceError(RuntimeError):
    """A refused operation. Always safe to hand back to the model as a tool error."""


@dataclass
class Checkpoint:
    ref: str
    commit: str
    label: str


@dataclass
class Workspace:
    root: Path
    session_id: str = "session"
    #: path -> sha256 of the content when the agent last read it.
    _read_ledger: dict[str, str] = field(default_factory=dict)
    #: Files the agent has been shown in full, and the hash it saw. A whole
    #: overwrite requires an entry here; a targeted edit does not (D50).
    _seen_whole: dict[str, str] = field(default_factory=dict)
    _checkpoints: list[Checkpoint] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        if not self.root.is_dir():
            raise WorkspaceError(f"Not a directory: {self.root}")

    # ------------------------------------------------------------------
    # Git
    # ------------------------------------------------------------------

    def _git(self, *args: str, env: dict[str, str] | None = None) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            env={**os.environ, **(env or {})},
        )
        if result.returncode != 0:
            raise WorkspaceError(
                f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
            )
        return result.stdout

    @property
    def is_git_repo(self) -> bool:
        try:
            return self._git("rev-parse", "--is-inside-work-tree").strip() == "true"
        except WorkspaceError:
            return False

    def checkpoint(self, label: str) -> Checkpoint:
        """Snapshot the working tree to a scratch ref.

        Uses a temporary GIT_INDEX_FILE so staging anything here cannot disturb
        what the user has staged, and commit-tree rather than commit so HEAD
        does not move.
        """
        if not self.is_git_repo:
            raise WorkspaceError(
                f"{self.root} is not a git repository, so edits cannot be checkpointed. "
                "Run `git init`, or pass --no-checkpoint to accept that undo is unavailable."
            )
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            self._git("add", "-A", env=env)
            tree = self._git("write-tree", env=env).strip()

        parent = self._checkpoints[-1].commit if self._checkpoints else None
        args = ["commit-tree", tree, "-m", f"codepilot checkpoint: {label}"]
        if parent:
            args += ["-p", parent]
        commit = self._git(*args).strip()

        ref = f"refs/codepilot/{self.session_id}/{len(self._checkpoints)}"
        self._git("update-ref", ref, commit)
        cp = Checkpoint(ref=ref, commit=commit, label=label)
        self._checkpoints.append(cp)
        return cp

    def load_checkpoints(self) -> list[Checkpoint]:
        """Recover this session's checkpoints from git refs.

        `codepilot undo` runs in a fresh process, so the in-memory list is
        empty. Reading the refs back means undo has one implementation rather
        than a second, less careful one in the CLI.
        """
        if not self.is_git_repo:
            return []
        out = self._git(
            "for-each-ref", "--format=%(refname) %(objectname)",
            f"refs/codepilot/{self.session_id}",
        )
        found: list[tuple[int, Checkpoint]] = []
        for line in out.splitlines():
            if not line.strip():
                continue
            ref, commit = line.split()
            try:
                index = int(ref.rsplit("/", 1)[-1])
            except ValueError:
                continue
            found.append((index, Checkpoint(ref=ref, commit=commit, label=ref)))
        self._checkpoints = [cp for _, cp in sorted(found)]
        return self._checkpoints

    def undo(self) -> Checkpoint | None:
        """Restore the most recent checkpoint's tree.

        Restores tracked content and removes files created since — a restore
        that leaves the agent's new files behind is not an undo.
        """
        if not self._checkpoints:
            return None
        cp = self._checkpoints.pop()
        in_tree = {
            line.strip()
            for line in self._git("ls-tree", "-r", "--name-only", cp.commit).splitlines()
            if line.strip()
        }
        for rel in self.list_files():
            # Never delete our own session log. It survived until now only
            # because it happened to predate the checkpoint; a session file
            # created after one would otherwise be erased by its own undo.
            if rel.startswith(f"{STATE_DIR}/"):
                continue
            if rel not in in_tree:
                (self.root / rel).unlink(missing_ok=True)
        self._prune_empty_dirs()
        # `restore --worktree` and not `checkout <commit> -- .`: the latter
        # writes the restored paths into the index too, which would stage work
        # the user never staged — the exact thing checkpoint() avoids.
        #
        # Excluding STATE_DIR matters as much as not deleting it. The checkpoint
        # is taken at the start of a turn, when the session log holds only its
        # first line, so restoring it truncates the record of the very turn
        # being undone.
        self._git(
            "restore", "--source", cp.commit, "--worktree",
            "--", ".", f":(exclude){STATE_DIR}",
        )
        self._read_ledger.clear()
        return cp

    def _prune_empty_dirs(self) -> None:
        """Remove directories the undo emptied.

        A directory holding nothing but build artifacts counts as empty: an
        agent that created `tests/` leaves `tests/__pycache__` behind after
        running the suite, and a `tests/` that survives an undo reads as a
        failed undo even though the test file itself is gone.
        """
        import shutil

        for path in sorted(self.root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if not path.is_dir() or ".git" in path.parts or STATE_DIR in path.parts:
                continue
            remaining = list(path.iterdir())
            if not remaining:
                path.rmdir()
            elif all(child.name in ALWAYS_SKIP for child in remaining):
                for child in remaining:
                    shutil.rmtree(child, ignore_errors=True)
                path.rmdir()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    def resolve(self, path: str) -> Path:
        """Resolve inside the root, or refuse.

        Rejects absolute paths and any `..` that escapes, including via a
        symlink — `resolve()` follows links before the containment check.
        """
        candidate = (self.root / path).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise WorkspaceError(
                f"Refusing to touch {path!r}: it resolves outside the workspace root."
            )
        return candidate

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def list_files(self) -> list[str]:
        """Every file the agent should be able to see, honouring .gitignore."""
        if self.is_git_repo:
            out = self._git("ls-files", "--cached", "--others", "--exclude-standard")
            names = [line.strip() for line in out.splitlines() if line.strip()]
        else:
            names = [
                (p.relative_to(self.root)).as_posix()
                for p in self.root.rglob("*")
                if p.is_file()
            ]
        return sorted(
            n for n in names if not any(part in ALWAYS_SKIP for part in Path(n).parts)
        )

    # ------------------------------------------------------------------
    # Reading and writing
    # ------------------------------------------------------------------

    @staticmethod
    def _hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def read(self, path: str, whole: bool = True) -> str:
        """The file's text, universal-newline.

        `whole` says whether the caller is putting all of this in front of the
        model. A ranged or truncated read still returns everything (edits match
        exact strings, not line numbers) but must not earn the right to
        overwrite the file wholesale -- see `_assert_fresh` (D50).
        """
        target = self.resolve(path)
        if not target.is_file():
            raise WorkspaceError(f"No such file: {path}")
        content = target.read_text(encoding="utf-8", errors="replace")
        rel, digest = self.relative(target), self._hash(content)
        self._read_ledger[rel] = digest
        if whole:
            self._seen_whole[rel] = digest
        return content

    def note_whole_read(self, path: str) -> None:
        """Record that the model was shown this file in full, as it stands.

        Read tools hand the model less than they load -- a line range, or a
        truncated middle -- so only the caller knows whether the whole file got
        through. It says so here, and `write` requires it (D50).
        """
        target = self.resolve(path)
        rel = self.relative(target)
        seen = self._read_ledger.get(rel)
        if seen is not None:
            self._seen_whole[rel] = seen

    def _assert_fresh(self, path: str, target: Path, require_whole: bool = False) -> None:
        """Refuse to write over a file the agent has not seen the current state of.

        `require_whole` is for a write that replaces the file entirely: seeing
        five lines of a thousand-line file is not seeing it, and the gate's own
        promise is that writing blind cannot discard what is there (D50).
        """
        rel = self.relative(target)
        if not target.exists():
            return  # creating a new file needs no prior read
        seen = self._read_ledger.get(rel)
        if seen is None:
            raise WorkspaceError(
                f"{rel} exists but has not been read in this session. Read it first — "
                "writing blind would discard whatever is currently in it."
            )
        current = self._hash(target.read_text(encoding="utf-8", errors="replace"))
        if current != seen:
            raise WorkspaceError(
                f"{rel} changed on disk since it was read. Read it again before editing; "
                "the version in context is stale."
            )
        if require_whole and self._seen_whole.get(rel) != current:
            raise WorkspaceError(
                f"{rel} has only been read in part this session. Read it in full before "
                "replacing it, or use edit_file to change just the part you have seen — "
                "writing it whole would discard the lines you have not."
            )

    def write(self, path: str, content: str) -> str:
        target = self.resolve(path)
        self._assert_fresh(path, target, require_whole=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        content = _normalise_newlines(content)
        target.write_text(content, encoding="utf-8", newline=_newline_of(target))
        rel, digest = self.relative(target), self._hash(content)
        self._read_ledger[rel] = digest
        self._seen_whole[rel] = digest
        verb = "Updated" if existed else "Created"
        return f"{verb} {self.relative(target)} ({content.count(chr(10)) + 1} lines)"

    def edit(self, path: str, old: str, new: str, replace_all: bool = False) -> str:
        """Replace an exact string.

        The default edit primitive, in preference to rewriting whole files: a
        whole-file rewrite costs tokens proportional to the file rather than the
        change, and silently drops anything the model forgot to reproduce.
        """
        target = self.resolve(path)
        if not target.is_file():
            raise WorkspaceError(f"No such file: {path}")
        self._assert_fresh(path, target)
        content = target.read_text(encoding="utf-8", errors="replace")

        count = content.count(old)
        if count == 0:
            raise WorkspaceError(
                f"That exact text does not appear in {self.relative(target)}. "
                "Read the file again and match it byte for byte, whitespace included."
            )
        if count > 1 and not replace_all:
            raise WorkspaceError(
                f"That text appears {count} times in {self.relative(target)}. "
                "Include more surrounding context to make it unique, or pass "
                "replace_all=true if every occurrence should change."
            )

        updated = content.replace(old, new) if replace_all else content.replace(old, new, 1)
        updated = _normalise_newlines(updated)
        target.write_text(updated, encoding="utf-8", newline=_newline_of(target))
        rel, digest = self.relative(target), self._hash(updated)
        self._read_ledger[rel] = digest
        self._seen_whole[rel] = digest
        where = f"{count} occurrences" if replace_all and count > 1 else "1 occurrence"
        return f"Edited {self.relative(target)} ({where})"

    def mark_read(self, path: str, content: str) -> None:
        """Record a read the workspace did not perform itself (replay, tests)."""
        self._read_ledger[self.relative(self.resolve(path))] = self._hash(content)


def _normalise_newlines(text: str) -> str:
    r"""Collapse any line ending to "\n".

    `write_text(..., newline=...)` translates every "\n" it is given. Content
    that already carries "\r\n" -- a snippet the model copied out of command
    output on Windows, say -- therefore became "\r\r\n", a blank line between
    every line, and the next write was refused as "changed on disk" because the
    stored hash no longer matched what the file read back as (D50).
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _newline_of(path: Path) -> str:
    r"""The line ending to write `path` back with.

    Reads hand the model universal-newline text ("\n" only), which is what its
    exact-string edits are written against. Writing that back with a plain
    `write_text` translates every "\n" to the platform's line ending, so on
    Windows one edit to an LF file rewrote every line of it. Keep whatever the
    file already uses; a new file gets "\n".
    """
    try:
        with path.open("rb") as fh:
            head = fh.read(65536)
    except OSError:
        return "\n"
    return "\r\n" if b"\r\n" in head else "\n"
