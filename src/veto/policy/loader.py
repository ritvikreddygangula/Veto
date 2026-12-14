import hashlib
import re
from pathlib import Path
from typing import Any, cast, get_args

import yaml

from veto.policy.errors import PolicyError
from veto.policy.models import Effect, Fix, OnError, Policy, PolicySet

_ID_RE = re.compile(r"[a-z0-9_-]+")
_FIX_TOOL_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
MAX_HINT_CHARS = 300
_KEYS = frozenset(
    {"id", "description", "tools", "effect", "violation", "message", "on_error", "locked", "fix"}
)
_EFFECTS: tuple[str, ...] = get_args(Effect)
_ON_ERRORS: tuple[str, ...] = get_args(OnError)


class _DuplicateKeyError(Exception):
    def __init__(self, key: object) -> None:
        super().__init__(key)
        self.key = key


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects repeated keys instead of silently keeping the last one.

    A repeated key such as two `effect:` lines would otherwise let a copy-paste
    quietly turn a block policy into a warn policy.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[object] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in seen:
                    raise _DuplicateKeyError(key)
                seen.add(key)
            except TypeError:
                continue  # unhashable key: SafeLoader reports it below
        return super().construct_mapping(node, deep)


def load_policies(path: str | Path) -> PolicySet:
    """Load policies from a YAML file, or from every YAML file in a directory."""
    p = Path(path)
    try:
        files = _policy_files(p)
    except OSError as e:
        raise PolicyError(str(path), None, f"cannot read: {e.strerror or e}") from e

    policies: list[Policy] = []
    seen: dict[str, str] = {}
    digest = hashlib.sha256()
    for f in files:
        name = str(f)
        raw = _read(f)
        digest.update(f.name.encode() + b"\0" + raw + b"\0")
        for policy in _load_file(name, raw):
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


MAX_TEXT_BYTES = 1024 * 1024


def parse_policies(text: str, name: str = "published") -> PolicySet:
    """Parse rules from YAML text with the same checks as a file.

    The version is computed as `load_policies` does for a file with this name and these bytes.
    """
    raw = text.encode("utf-8", "surrogatepass")
    if len(raw) > MAX_TEXT_BYTES:
        raise PolicyError(name, None, f"too large (over {MAX_TEXT_BYTES} bytes)")
    digest = hashlib.sha256(name.encode() + b"\0" + raw + b"\0")
    policies: list[Policy] = []
    seen: set[str] = set()
    for policy in _load_file(name, raw):
        if policy.id in seen:
            raise PolicyError(name, policy.id, "duplicate id")
        seen.add(policy.id)
        policies.append(policy)
    return PolicySet(policies=tuple(policies), version="sha256:" + digest.hexdigest()[:12])


def _policy_files(p: Path) -> list[Path]:
    if not p.exists():
        raise PolicyError(str(p), None, "not found")
    if not p.is_dir():
        return [p]
    files = sorted(
        (f for f in p.iterdir() if f.suffix in (".yaml", ".yml") and f.is_file()),
        key=lambda f: f.name,
    )
    if not files:
        raise PolicyError(str(p), None, "no .yaml or .yml files")
    return files


def _read(f: Path) -> bytes:
    try:
        return f.read_bytes()
    except OSError as e:
        raise PolicyError(str(f), None, f"cannot read file: {e.strerror or e}") from e


def _load_file(name: str, raw: bytes) -> list[Policy]:
    try:
        doc: Any = yaml.load(raw, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except _DuplicateKeyError as e:
        raise PolicyError(name, None, f"duplicate key '{e.key}'") from e
    except RecursionError as e:
        raise PolicyError(name, None, "invalid YAML: nested too deeply") from e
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
    if not isinstance(raw_id, str) or not _ID_RE.fullmatch(raw_id):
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

    locked = entry.get("locked", False)
    if type(locked) is not bool:
        raise PolicyError(name, pid, "'locked' must be true or false")

    fix = _parse_fix(name, pid, entry["fix"]) if "fix" in entry else None

    return Policy(
        id=pid,
        description=description,
        tools=tuple(cast("list[str]", tools)),
        effect=cast(Effect, effect),
        violation=entry["violation"],
        message=entry["message"],
        on_error=cast(OnError, on_error),
        source=name,
        locked=locked,
        fix=fix,
    )


def _parse_fix(name: str, pid: str, raw: Any) -> Fix:
    if not isinstance(raw, dict):
        raise PolicyError(name, pid, "'fix' must be a mapping with 'tool' and/or 'hint'")
    for key in raw:
        if key not in ("tool", "hint"):
            raise PolicyError(name, pid, f"'fix': unknown key '{key}'")
    tool, hint = raw.get("tool", ""), raw.get("hint", "")
    if "tool" in raw and (not isinstance(tool, str) or not _FIX_TOOL_RE.fullmatch(tool)):
        raise PolicyError(name, pid, "'fix.tool' must be a tool name ([A-Za-z0-9_.:-], 1-128)")
    if "hint" in raw:
        if not isinstance(hint, str) or hint.strip() == "":
            raise PolicyError(name, pid, "'fix.hint' must be a non-empty string")
        if any(ord(ch) < 32 for ch in hint) or "\u2028" in hint or "\u2029" in hint:
            raise PolicyError(name, pid, "'fix.hint' must be one line")
        if len(hint) > MAX_HINT_CHARS:
            raise PolicyError(name, pid, f"'fix.hint' is over {MAX_HINT_CHARS} characters")
    if not tool and not hint:
        raise PolicyError(name, pid, "'fix' needs at least one of 'tool' or 'hint'")
    return Fix(tool=tool, hint=hint)
