import hashlib
import re
from pathlib import Path
from typing import Any, cast, get_args

import yaml

from veto.policy.errors import PolicyError
from veto.policy.models import Effect, OnError, Policy, PolicySet

_ID_RE = re.compile(r"^[a-z0-9_-]+$")
_KEYS = frozenset({"id", "description", "tools", "effect", "violation", "message", "on_error"})
_EFFECTS: tuple[str, ...] = get_args(Effect)
_ON_ERRORS: tuple[str, ...] = get_args(OnError)


def load_policies(path: str | Path) -> PolicySet:
    """Load policies from a YAML file, or from every YAML file in a directory."""
    p = Path(path)
    if not p.exists():
        raise PolicyError(str(path), None, "not found")
    if p.is_dir():
        files = sorted(
            (f for f in p.iterdir() if f.suffix in (".yaml", ".yml") and f.is_file()),
            key=lambda f: f.name,
        )
        if not files:
            raise PolicyError(str(path), None, "no .yaml or .yml files")
    else:
        files = [p]

    policies: list[Policy] = []
    seen: dict[str, str] = {}
    digest = hashlib.sha256()
    for f in files:
        name = str(f)
        raw = _read(f)
        digest.update(f.name.encode() + b"\0" + raw + b"\0")
        for policy in _load_file(f, raw):
            first = seen.get(policy.id)
            if first is not None:
                raise PolicyError(
                    name,
                    policy.id,
                    f"duplicate id, first defined in {first}",
                )
            seen[policy.id] = name
            policies.append(policy)
    return PolicySet(policies=tuple(policies), version="sha256:" + digest.hexdigest()[:12])


def _read(f: Path) -> bytes:
    try:
        return f.read_bytes()
    except OSError as e:
        raise PolicyError(str(f), None, f"cannot read file: {e.strerror or e}") from e


def _load_file(f: Path, raw: bytes) -> list[Policy]:
    name = str(f)
    try:
        doc: Any = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        first_line = (str(e).strip().splitlines() or [""])[0]
        raise PolicyError(name, None, f"invalid YAML: {first_line}") from e

    if not isinstance(doc, dict):
        raise PolicyError(name, None, "top level must be a mapping")
    if type(doc.get("version")) is not int or doc["version"] != 1:
        raise PolicyError(name, None, "'version' must be 1")
    entries = doc.get("policies")
    if not isinstance(entries, list):
        raise PolicyError(name, None, "'policies' must be a list")

    out: list[Policy] = []
    for i, entry in enumerate(entries):
        out.append(_parse_policy(name, i, entry))
    return out


def _is_str_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) > 0
        and all(isinstance(t, str) and t != "" for t in value)
    )


def _parse_policy(name: str, index: int, entry: Any) -> Policy:
    if not isinstance(entry, dict):
        raise PolicyError(name, None, f"policy #{index + 1} must be a mapping")

    raw_id = entry.get("id")
    if not isinstance(raw_id, str) or not _ID_RE.match(raw_id):
        raise PolicyError(name, None, f"policy #{index + 1}: 'id' must match ^[a-z0-9_-]+$")
    pid = raw_id

    for key in entry:
        if key not in _KEYS:
            raise PolicyError(name, pid, f"unknown key '{key}'")

    tools = entry.get("tools")
    if not _is_str_list(tools):
        raise PolicyError(name, pid, "'tools' must be a non-empty list of strings")
    effect = entry.get("effect")
    if effect not in _EFFECTS:
        raise PolicyError(name, pid, f"'effect' must be one of {', '.join(_EFFECTS)}")
    for field in ("violation", "message"):
        value = entry.get(field)
        if not isinstance(value, str) or value.strip() == "":
            raise PolicyError(name, pid, f"'{field}' must be a non-empty string")
    description = entry.get("description", "")
    if not isinstance(description, str):
        raise PolicyError(name, pid, "'description' must be a string")
    on_error = entry.get("on_error", "violate")
    if on_error not in _ON_ERRORS:
        raise PolicyError(name, pid, f"'on_error' must be one of {', '.join(_ON_ERRORS)}")

    return Policy(
        id=pid,
        description=description,
        tools=tuple(cast("list[str]", tools)),
        effect=cast(Effect, effect),
        violation=entry["violation"],
        message=entry["message"],
        on_error=cast(OnError, on_error),
        source=name,
    )
