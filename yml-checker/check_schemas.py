#!/usr/bin/env python
# [LLM] Written by an AI assistant. Comment-authorship convention: ../CONVENTIONS.md
"""Check 3/3 - resource properties against the official provider schemas.

Downloads the published CloudFormation resource schemas for the resource types
used by each template and reports unknown property names, missing required
properties, coarse type mismatches and enum violations. No AWS credentials are
needed - the schemas are public JSON in an S3 bucket.

Intrinsic functions (!Ref, !Sub, ...) are treated as opaque, so they never
produce findings.

    python yml-checker/check_schemas.py [files or directories ...]
    python yml-checker/check_schemas.py --region eu-west-1 --offline
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cfnlib as c
from cfnlib import Finding

CHECK = 'schemas'
CACHE = Path(__file__).resolve().parent / '.schema-cache'
URL = 'https://schema.cloudformation.{region}.amazonaws.com/{name}.json'
DEFAULT_REGION = 'us-east-1'


def _cache_path(type_name: str) -> Path:
    return CACHE / (type_name.lower().replace('::', '-') + '.json')


def fetch_schema(type_name: str, region: str, offline: bool) -> tuple[dict | None, str]:
    cached = _cache_path(type_name)
    if cached.exists():
        try:
            return json.loads(cached.read_text(encoding='utf-8')), 'cache'
        except json.JSONDecodeError:
            cached.unlink(missing_ok=True)
    if offline:
        return None, 'not cached (--offline)'

    url = URL.format(region=region, name=type_name.lower().replace('::', '-'))
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            body = resp.read().decode('utf-8')
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, f'no published schema in {region}'
        return None, f'HTTP {exc.code}'
    except (urllib.error.URLError, TimeoutError) as exc:
        return None, f'network error: {getattr(exc, "reason", exc)}'

    try:
        schema = json.loads(body)
    except json.JSONDecodeError:
        return None, 'schema was not valid JSON'
    CACHE.mkdir(exist_ok=True)
    cached.write_text(body, encoding='utf-8')
    return schema, 'downloaded'


def base_type(value) -> str:
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return 'unknown'


def declared_types(prop: dict) -> set[str] | None:
    declared = prop.get('type')
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list):
        return {t for t in declared if isinstance(t, str)}
    return None


def validate_resource(path: Path, logical: str, rtype: str, body: dict,
                      schema: dict) -> list[Finding]:
    name = c.rel(path)
    out: list[Finding] = []
    props = schema.get('properties') or {}
    required = set(schema.get('required') or []) - {'__typeName'}
    given = c.resource_properties(body)

    for key in given:
        if isinstance(key, str) and key not in props:
            near = [p for p in props if p.lower() == key.lower()]
            hint = f' (did you mean {near[0]}?)' if near else ''
            out.append(Finding(name, CHECK, 'error',
                               f'{logical}: {rtype} has no property {key!r}{hint}'))
    for key in sorted(required - set(given)):
        out.append(Finding(name, CHECK, 'error',
                           f'{logical}: {rtype} missing required property {key!r}'))

    for key, value in given.items():
        if key not in props or c.intrinsic(value):
            continue
        prop = props[key]
        want = declared_types(prop)
        got = base_type(value)
        if want and got not in want and not ('number' in want and got == 'integer'):
            out.append(Finding(name, CHECK, 'error',
                               f'{logical}: {rtype}.{key} expects {"/".join(sorted(want))}, got {got}'))
            continue
        if got == 'array' and isinstance(prop.get('items'), dict):
            item_types = declared_types(prop['items'])
            for i, item in enumerate(value):
                if c.intrinsic(item) or not item_types:
                    continue
                item_type = base_type(item)
                if item_type not in item_types and not ('number' in item_types and item_type == 'integer'):
                    out.append(Finding(name, CHECK, 'error',
                                       f'{logical}: {rtype}.{key}[{i}] expects '
                                       f'{"/".join(sorted(item_types))}, got {item_type}'))
        allowed = prop.get('enum')
        if isinstance(allowed, list) and isinstance(value, str) and value not in allowed:
            out.append(Finding(name, CHECK, 'error',
                               f'{logical}: {rtype}.{key} = {value!r} is not one of '
                               f'{", ".join(map(repr, allowed))}'))
    return out


def check_nested_stack_url(path: Path, logical: str, body: dict,
                           by_path: dict[Path, dict], by_name: dict[str, list[Path]]) -> list[Finding]:
    """TemplateURL must be reachable at deploy time."""
    name = c.rel(path)
    url = c.resource_properties(body).get('TemplateURL')
    if url is None:
        return [Finding(name, CHECK, 'error', f'{logical}: AWS::CloudFormation::Stack needs TemplateURL')]
    if not isinstance(url, str):
        return []
    target, reason = c.resolve_template_url(url, path, by_path, by_name)
    if target is None:
        if c.REMOTE_RE.match(url):
            # packaged templates point at hashed S3 objects; nothing to check offline
            return [Finding(name, CHECK, 'info',
                            f'{logical}: remote TemplateURL cannot be verified offline')]
        return [Finding(name, CHECK, 'error', f'{logical}: TemplateURL {url!r} ({reason})')]
    if not c.REMOTE_RE.match(url):
        return [Finding(name, CHECK, 'info',
                        f'{logical}: TemplateURL is a local path; '
                        f'`aws cloudformation package` uploads it to S3 and rewrites it')]
    return []


def run(docs: dict[Path, dict], region: str = DEFAULT_REGION,
        offline: bool = False) -> tuple[list[Finding], dict[str, str]]:
    findings: list[Finding] = []
    by_path, by_name = c.index_templates(docs)

    types: dict[str, list[tuple[Path, str, dict]]] = {}
    for path, doc in docs.items():
        for logical, body in c.resources(doc).items():
            rtype = c.resource_type(body)
            if not isinstance(rtype, str):
                continue
            if rtype.startswith('Custom::') or rtype.startswith('AWS::Serverless::'):
                continue  # not in the provider registry
            types.setdefault(rtype, []).append((path, logical, body))

    cache_report: dict[str, str] = {}
    for rtype, uses in sorted(types.items()):
        if rtype == 'AWS::CloudFormation::Stack':
            for path, logical, body in uses:
                findings += check_nested_stack_url(path, logical, body, by_path, by_name)
            continue
        schema, source = fetch_schema(rtype, region, offline)
        cache_report[rtype] = source
        if schema is None:
            findings.append(Finding('(schemas)', CHECK, 'info',
                                    f'{rtype}: skipped - {source}'))
            continue
        for path, logical, body in uses:
            findings += validate_resource(path, logical, rtype, body, schema)

    return findings, cache_report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('paths', nargs='*', help='template files or directories (default: .)')
    ap.add_argument('--region', default=DEFAULT_REGION, help=f'schema region (default {DEFAULT_REGION})')
    ap.add_argument('--offline', action='store_true', help='use only cached schemas')
    ap.add_argument('-q', '--quiet', action='store_true', help='only print findings')
    args = ap.parse_args(argv)

    loaded = c.load_all(args.paths, 'syntax')
    findings, report = run(loaded.docs, args.region, args.offline)
    print(f'{len(report)} resource type(s) checked against {args.region} schemas\n')
    return c.emit(loaded.findings + findings, args.quiet)


if __name__ == '__main__':
    raise SystemExit(main())
