# [LLM] Written by an AI assistant. Comment-authorship convention: ../CONVENTIONS.md
"""Shared helpers for inspecting AWS CloudFormation templates.

Supports YAML (.yml/.yaml/.template) and JSON templates. CloudFormation
intrinsic functions (!Ref, !Sub, !GetAtt, ...) are kept as plain data so
templates never have to be executed to be inspected.

Nothing in here is specific to a single template or project.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator, NamedTuple

try:
    import yaml
except ImportError:  # pragma: no cover - dependency guard
    raise SystemExit('PyYAML is required:  python -m pip install pyyaml')

TEMPLATE_SUFFIXES = {'.yml', '.yaml', '.json', '.template'}

# Directories never worth walking into.
SKIP_DIRS = {
    '.git', '.hg', '.svn', 'node_modules', '__pycache__', '.venv', 'venv',
    'env', '.tox', '.mypy_cache', '.pytest_cache', '.schema-cache',
    'dist', 'build', '.terraform', '.aws-sam', '.serverless', 'cdk.out',
}

KNOWN_SECTIONS = {
    'AWSTemplateFormatVersion', 'Description', 'Metadata', 'Parameters',
    'Rules', 'Mappings', 'Conditions', 'Transform', 'Resources', 'Outputs',
    'Hooks',
}

PSEUDO_PARAMETERS = {
    'AWS::AccountId', 'AWS::NotificationARNs', 'AWS::NoValue', 'AWS::Partition',
    'AWS::Region', 'AWS::StackId', 'AWS::StackName', 'AWS::URLSuffix',
}

TYPE_NAME_RE = re.compile(r'^[A-Za-z0-9]+::[A-Za-z0-9]+::[A-Za-z0-9]+$')
LOGICAL_ID_RE = re.compile(r'^[A-Za-z][A-Za-z0-9]*$')
SUB_VAR_RE = re.compile(r'\$\{([^}]*)\}')
REMOTE_RE = re.compile(r'^(https?|s3|s3a)://', re.I)
SEVERITIES = ('error', 'warning', 'info')


class TemplateError(Exception):
    """A template could not be read or parsed."""


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

class Finding(NamedTuple):
    file: str
    check: str
    severity: str
    message: str

    def render(self) -> str:
        return f'{self.severity.upper():7} [{self.check}] {self.file}: {self.message}'


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (SEVERITIES.index(f.severity), f.file, f.check, f.message))


def emit(findings: list[Finding], quiet: bool = False) -> int:
    """Print findings and return a process exit code (1 when any error)."""
    for f in sort_findings(findings):
        print(f.render())
    counts = {s: sum(1 for f in findings if f.severity == s) for s in SEVERITIES}
    if not quiet or counts['error']:
        print(f"\n{counts['error']} error(s), {counts['warning']} warning(s), "
              f"{counts['info']} info  ->  "
              f"{'FAIL' if counts['error'] else 'PASS'}")
    return 1 if counts['error'] else 0


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

class CfnLoader(yaml.SafeLoader):
    """SafeLoader that stores unknown tags (CFN intrinsics) instead of failing."""


def _construct_tagged(loader: CfnLoader, tag_suffix: str, node: yaml.Node) -> Any:
    key = '!' + tag_suffix
    if isinstance(node, yaml.ScalarNode):
        return {key: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {key: loader.construct_sequence(node, deep=True)}
    return {key: loader.construct_mapping(node, deep=True)}


def _construct_mapping_strict(loader: CfnLoader, node: yaml.Node, deep: bool = False) -> dict:
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            mark = key_node.start_mark
            raise yaml.constructor.ConstructorError(
                None, None,
                f'duplicate key {key!r} (line {mark.line + 1})', mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


CfnLoader.add_multi_constructor('!', _construct_tagged)
CfnLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping_strict)


def _json_pairs(pairs: list[tuple[str, Any]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise TemplateError(f'duplicate key {key!r}')
        out[key] = value
    return out


def _format_yaml_error(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, 'problem_mark', None)
    problem = getattr(exc, 'problem', None) or str(exc)
    if mark is not None:
        return f'line {mark.line + 1}, column {mark.column + 1}: {problem}'
    return str(exc).splitlines()[0]


def load_template(path: Path) -> Any:
    """Parse a template. Raises TemplateError with a readable message."""
    try:
        text = path.read_text(encoding='utf-8-sig')
    except OSError as exc:
        raise TemplateError(f'cannot read file: {exc.strerror or exc}') from exc

    if path.suffix.lower() == '.json':
        try:
            return json.loads(text, object_pairs_hook=_json_pairs)
        except json.JSONDecodeError as exc:
            raise TemplateError(f'JSON line {exc.lineno}, column {exc.colno}: {exc.msg}') from exc
        except TemplateError as exc:
            raise TemplateError(f'JSON: {exc}') from exc

    try:
        return yaml.load(text, Loader=CfnLoader)
    except yaml.YAMLError as exc:
        raise TemplateError(_format_yaml_error(exc)) from exc


def find_templates(paths: list[str] | list[Path]) -> list[Path]:
    """Expand files/directories into a de-duplicated list of candidate templates."""
    if not paths:
        paths = ['.']
    found: list[Path] = []
    for raw in paths:
        p = Path(raw).expanduser()
        if p.is_dir():
            for f in sorted(p.rglob('*')):
                if not f.is_file() or f.suffix.lower() not in TEMPLATE_SUFFIXES:
                    continue
                if any(part in SKIP_DIRS for part in f.parts):
                    continue
                found.append(f.resolve())
        elif p.is_file():
            found.append(p.resolve())
        else:
            raise SystemExit(f'no such file or directory: {raw}')

    seen: set[Path] = set()
    unique = []
    for f in found:
        if f not in seen:
            seen.add(f)
            unique.append(f)
    return unique


def is_cfn_template(doc: Any) -> bool:
    return isinstance(doc, dict) and isinstance(doc.get('Resources'), dict)


class LoadResult(NamedTuple):
    docs: dict[Path, dict]
    findings: list[Finding]
    skipped: list[Path]
    total: int = 0

    @property
    def unparsable(self) -> int:
        return self.total - len(self.docs) - len(self.skipped)


def load_all(paths: list[str] | list[Path], check_name: str = 'syntax') -> LoadResult:
    """Load every candidate template, reporting parse failures as findings.

    Files that are valid YAML/JSON but are not CloudFormation templates (CI
    workflows, docker-compose, package.json, ...) are collected in `skipped`.
    """
    docs: dict[Path, dict] = {}
    findings: list[Finding] = []
    skipped: list[Path] = []
    candidates = find_templates(paths)
    for p in candidates:
        try:
            doc = load_template(p)
        except TemplateError as exc:
            findings.append(Finding(rel(p), check_name, 'error', str(exc)))
            continue
        if is_cfn_template(doc):
            docs[p] = doc
        else:
            skipped.append(p)
    return LoadResult(docs, findings, skipped, len(candidates))


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------

def rel(path: Path | str) -> str:
    """Path relative to the current directory when possible, for short output."""
    path = Path(path)
    try:
        return str(path.resolve().relative_to(Path.cwd()))
    except (ValueError, OSError):
        return str(path)


def walk(node: Any) -> Iterator[Any]:
    """Yield every node of a parsed template, depth first."""
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def intrinsic(value: Any) -> tuple[str, Any] | None:
    """Return (function_name, argument) if value is an intrinsic call.

    Handles both short YAML tags (!Ref, !Sub, ...) and long JSON form
    ({"Ref": ...}, {"Fn::GetAtt": ...}).
    """
    if not isinstance(value, dict) or len(value) != 1:
        return None
    key, arg = next(iter(value.items()))
    if not isinstance(key, str):
        return None
    if key.startswith('!'):
        return key[1:], arg
    if key in ('Ref', 'Condition'):
        return key, arg
    if key.startswith('Fn::'):
        return key.split('::', 1)[1], arg
    return None


def resources(doc: dict) -> dict:
    res = doc.get('Resources')
    return res if isinstance(res, dict) else {}


def resource_type(body: Any) -> str | None:
    return body.get('Type') if isinstance(body, dict) else None


def resource_properties(body: Any) -> dict:
    props = body.get('Properties') if isinstance(body, dict) else None
    return props if isinstance(props, dict) else {}


def parameters(doc: dict) -> dict:
    params = doc.get('Parameters')
    return params if isinstance(params, dict) else {}


def outputs(doc: dict) -> dict:
    outs = doc.get('Outputs')
    return outs if isinstance(outs, dict) else {}


def depends_on(body: Any) -> list[str]:
    if not isinstance(body, dict):
        return []
    dep = body.get('DependsOn')
    if dep is None:
        return []
    if isinstance(dep, str):
        return [dep]
    if isinstance(dep, list):
        return [d for d in dep if isinstance(d, str)]
    return []


def parameter_names(doc: dict) -> set[str]:
    return set(parameters(doc))


def required_parameters(doc: dict) -> set[str]:
    """Parameters with no Default value (must be supplied by whoever deploys)."""
    return {name for name, body in parameters(doc).items()
            if not (isinstance(body, dict) and 'Default' in body)}


def output_names(doc: dict) -> set[str]:
    return set(outputs(doc))


def getatt_refs_in(node: Any) -> set[tuple[str, str]]:
    """Every !GetAtt reference inside a subtree, as (logical_id, attribute_path)."""
    found: set[tuple[str, str]] = set()
    for item in walk(node):
        call = intrinsic(item)
        if not call or call[0] != 'GetAtt':
            continue
        arg = call[1]
        if isinstance(arg, str) and '.' in arg:
            rid, _, attr = arg.partition('.')
            found.add((rid, attr))
        elif list_of_str(arg, 2):
            found.add((arg[0], arg[1]))
    return found


def getatt_refs(doc: dict) -> set[tuple[str, str]]:
    """Every !GetAtt reference in the whole template."""
    return getatt_refs_in(doc)


def ref_targets(doc: dict, *sections: str) -> set[str]:
    """Every !Ref target (string form only) inside the given sections."""
    found: set[str] = set()
    for name in sections or ('Resources', 'Outputs'):
        for node in walk(doc.get(name) or {}):
            call = intrinsic(node)
            if call and call[0] == 'Ref' and isinstance(call[1], str):
                found.add(call[1])
    return found


def sub_refs(doc: dict, *sections: str) -> tuple[set[str], set[str]]:
    """Variables used by Fn::Sub, and variables defined in its local map."""
    used: set[str] = set()
    defined: set[str] = set()
    for name in sections or ('Resources', 'Outputs'):
        for node in walk(doc.get(name) or {}):
            call = intrinsic(node)
            if not call or call[0] != 'Sub':
                continue
            arg = call[1]
            template_text = None
            if isinstance(arg, str):
                template_text = arg
            elif isinstance(arg, list) and arg:
                if isinstance(arg[0], str):
                    template_text = arg[0]
                if len(arg) > 1 and isinstance(arg[1], dict):
                    defined.update(k for k in arg[1] if isinstance(k, str))
            if template_text:
                for match in SUB_VAR_RE.finditer(template_text):
                    raw = match.group(1).strip()
                    if not raw or raw.startswith('!'):
                        continue
                    used.add(raw.split('.')[0])
    return used, defined


def list_of_str(value: Any, length: int | None = None) -> bool:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return False
    return length is None or len(value) == length


def nested_stack_resources(doc: dict) -> list[dict]:
    """Describe every AWS::CloudFormation::Stack resource in a template."""
    found = []
    for logical_id, body in resources(doc).items():
        if resource_type(body) != 'AWS::CloudFormation::Stack':
            continue
        props = resource_properties(body)
        params = props.get('Parameters')
        found.append({
            'logical_id': logical_id,
            'template_url': props.get('TemplateURL'),
            'parameters': params if isinstance(params, dict) else {},
            'depends_on': depends_on(body),
        })
    return found


# ---------------------------------------------------------------------------
# Child template resolution
# ---------------------------------------------------------------------------

def resolve_template_url(url: Any, parent_path: Path,
                         by_path: dict[Path, dict], by_name: dict[str, list[Path]]) -> tuple[Path | None, str]:
    """Resolve a nested stack's TemplateURL to a local template file.

    Returns (path, reason). path is None when the URL cannot be resolved to a
    file that was part of this run (an S3 URL whose object is not nearby, or an
    intrinsic such as !Sub that only exists at deploy time).
    """
    if url is None:
        return None, 'no TemplateURL'
    if not isinstance(url, str):
        return None, 'TemplateURL is an intrinsic function (resolved at deploy time)'

    if REMOTE_RE.match(url):
        name = url.split('?', 1)[0].rstrip('/').split('/')[-1]
        candidates = by_name.get(name, [])
        if len(candidates) == 1:
            return candidates[0], 'matched by file name'
        if candidates:
            return candidates[0], f'matched by file name ({len(candidates)} candidates)'
        return None, 'remote URL and no local file with that name'

    candidate = (parent_path.parent / url).resolve()
    if candidate in by_path:
        return candidate, 'local path'
    if candidate.exists():
        return candidate, 'local path (participating via this URL)'
    return None, f'local path not found: {url}'


def index_templates(docs: dict[Path, dict]) -> tuple[dict[Path, dict], dict[str, list[Path]]]:
    by_name: dict[str, list[Path]] = {}
    for path in docs:
        by_name.setdefault(path.name, []).append(path)
    return docs, by_name
