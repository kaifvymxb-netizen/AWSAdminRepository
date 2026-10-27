#!/usr/bin/env python
# [LLM] Written by an AI assistant. Comment-authorship convention: ../CONVENTIONS.md
"""Check 1/3 - syntax and structure.

Parses each template (YAML or JSON), rejects duplicate keys and tabs, validates
the shape of the template sections, and verifies that every intrinsic
reference points at something that exists in the same template.

    python yml-checker/check_yaml.py [files or directories ...]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cfnlib as c
from cfnlib import Finding

CHECK = 'syntax'
VALID_TYPE_VERSION = '2010-09-09'


def check_structure(path: Path, doc: dict) -> list[Finding]:
    name = c.rel(path)
    out: list[Finding] = []

    def err(msg: str) -> None:
        out.append(Finding(name, CHECK, 'error', msg))

    def warn(msg: str) -> None:
        out.append(Finding(name, CHECK, 'warning', msg))

    version = doc.get('AWSTemplateFormatVersion')
    if version is None:
        warn('AWSTemplateFormatVersion is missing (expected "2010-09-09")')
    elif str(version) != VALID_TYPE_VERSION:
        err(f'AWSTemplateFormatVersion is {version!r}, expected "2010-09-09"')

    for key in doc:
        if key not in c.KNOWN_SECTIONS:
            warn(f'unknown top-level section {key!r}')

    res = doc.get('Resources')
    if not isinstance(res, dict):
        err('Resources is missing or is not a mapping')
        return out
    if not res:
        err('Resources is empty')

    for logical_id, body in res.items():
        if not isinstance(logical_id, str) or not c.LOGICAL_ID_RE.match(logical_id):
            err(f'resource logical id {logical_id!r} must be alphanumeric and start with a letter')
        if not isinstance(body, dict):
            err(f'{logical_id}: resource definition is not a mapping')
            continue
        rtype = body.get('Type')
        if rtype is None:
            err(f'{logical_id}: missing Type')
        elif not isinstance(rtype, str) or not c.TYPE_NAME_RE.match(rtype):
            err(f'{logical_id}: Type {rtype!r} is not of the form Namespace::Service::Resource')
        elif rtype == 'Custom::Resource' or rtype.startswith('Custom::'):
            if 'ServiceToken' not in c.resource_properties(body):
                warn(f'{logical_id}: Custom:: resource without ServiceToken')
        props = body.get('Properties')
        if props is not None and not isinstance(props, dict):
            err(f'{logical_id}: Properties is not a mapping')
        for dep in c.depends_on(body):
            if dep not in res:
                err(f'{logical_id}: DependsOn target {dep!r} is not a resource in this template')

    for section in ('Parameters', 'Mappings', 'Conditions', 'Outputs', 'Metadata'):
        value = doc.get(section)
        if value is not None and not isinstance(value, dict):
            err(f'{section} is not a mapping')

    for pname, pbody in c.parameters(doc).items():
        if not isinstance(pbody, dict):
            err(f'Parameters.{pname} is not a mapping')
            continue
        if 'Type' not in pbody:
            err(f'Parameters.{pname} is missing Type')
        if 'AllowedValues' in pbody and not isinstance(pbody['AllowedValues'], list):
            err(f'Parameters.{pname}.AllowedValues is not a list')

    for oname, obody in c.outputs(doc).items():
        if not isinstance(obody, dict):
            err(f'Outputs.{oname} is not a mapping')
        elif 'Value' not in obody:
            err(f'Outputs.{oname} is missing Value')

    return out


def check_references(path: Path, doc: dict) -> list[Finding]:
    name = c.rel(path)
    out: list[Finding] = []

    def err(msg: str) -> None:
        out.append(Finding(name, 'references', 'error', msg))

    def warn(msg: str) -> None:
        out.append(Finding(name, 'references', 'warning', msg))

    res = c.resources(doc)
    params = c.parameter_names(doc)
    known = set(res) | params | c.PSEUDO_PARAMETERS

    for target in sorted(c.ref_targets(doc)):
        if target not in known:
            err(f'!Ref {target!r} does not match any resource, parameter '
                f'or pseudo parameter')

    for rid, attr in sorted(c.getatt_refs(doc)):
        if rid not in res:
            err(f'!GetAtt {rid}.{attr}: {rid!r} is not a resource in this template')
        elif c.resource_type(res[rid]) == 'AWS::CloudFormation::Stack':
            if not attr.startswith('Outputs.'):
                err(f'!GetAtt {rid}.{attr}: a nested stack only exposes "Outputs.<Name>"')

    used, defined = c.sub_refs(doc)
    allowed = known | defined
    for var in sorted(used - allowed):
        err(f'!Sub references ${{{var}}} which is not a resource, parameter, '
            f'pseudo parameter or Sub variable')

    return out


def run(docs: dict[Path, dict]) -> list[Finding]:
    findings: list[Finding] = []
    for path, doc in docs.items():
        text = path.read_text(encoding='utf-8-sig')
        if '\t' in text:
            findings.append(Finding(c.rel(path), CHECK, 'error',
                                    'contains tab characters (YAML requires spaces)'))
        findings += check_structure(path, doc)
        findings += check_references(path, doc)
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('paths', nargs='*', help='template files or directories (default: .)')
    ap.add_argument('-q', '--quiet', action='store_true', help='only print findings')
    args = ap.parse_args(argv)

    loaded = c.load_all(args.paths, CHECK)
    findings = loaded.findings + run(loaded.docs)
    print(f'{len(loaded.docs)} CloudFormation template(s), {len(loaded.skipped)} other file(s) skipped\n')
    return c.emit(findings, args.quiet)


if __name__ == '__main__':
    raise SystemExit(main())
