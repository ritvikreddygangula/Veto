"""Add an accepted rule to a policy file without touching anything else in it."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

from veto.policy import Policy, PolicyError, PolicySet, load_policies, policy_to_yaml


class WriteError(Exception):
    """The rule was not written, and the file is as it was."""


def _check_shape(path: Path, text: str) -> None:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise WriteError(f"{path} is not valid YAML, so nothing was added") from exc
    if not isinstance(data, dict) or not isinstance(data.get("policies"), list):
        raise WriteError(f"{path} has no policies list, so nothing was added")
    if list(data)[-1] != "policies":
        raise WriteError(
            f"{path} has other keys after the policies list; the rule can only be added "
            "at the end of the list. Move `policies:` to the end of the file, or add it by hand"
        )


def append_rule(path: Path, policy: Policy) -> None:
    """Append `policy` to the end of the `policies:` list, as text.

    Comments and layout are kept because nothing already in the file is rewritten. The new
    text is written to a temp file next to the original and moved over it, so on any failure
    the original is as it was. The result is loaded again before it replaces the file.
    """
    if not path.is_file():
        raise WriteError(f"{path} is not a file")
    path = path.resolve()  # a symlink stays a symlink: the file it points to gets the rule
    try:
        original = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WriteError(f"cannot read {path}: {exc}") from exc
    _check_shape(path, original)
    if any(p.id == policy.id for p in _load(path).policies):
        raise WriteError(f"a rule with id {policy.id!r} already exists in {path}")
    separator = "" if original.endswith("\n") else "\n"
    updated = original + separator + "\n" + policy_to_yaml(policy)

    mode = path.stat().st_mode & 0o777
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(updated.encode("utf-8"))
        os.chmod(temp, mode)
        reloaded = _load(temp)
        if [p.id for p in reloaded.policies][-1:] != [policy.id]:
            raise WriteError("the file would not hold the new rule as its last one")
        os.replace(temp, path)
    except WriteError:
        temp.unlink(missing_ok=True)
        raise
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise WriteError(f"cannot write {path}: {exc}") from exc


def _load(path: Path) -> PolicySet:
    try:
        return load_policies(path)
    except PolicyError as exc:
        raise WriteError(f"{path} would not load: {exc}") from exc
