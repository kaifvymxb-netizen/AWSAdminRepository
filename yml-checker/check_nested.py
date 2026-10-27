#!/usr/bin/env python
# [LLM] Written by an AI assistant. Comment-authorship convention: ../CONVENTIONS.md
"""Check 2/3 - nested stack wiring.

For every template that declares AWS::CloudFormation::Stack resources, resolve
each child template (local path relative to the parent, or by file name when the
TemplateURL is already an S3/HTTPS URL) and verify the contract between them:

  * every parameter the parent passes exists on the child
  * every child parameter without a Default is passed by the parent
  * every !GetAtt <Child>.Outputs.<Name> exists in the child's Outputs
  * DependsOn targets exist, and sibling ordering is sane
  * child templates carry no leftover Export blocks / ImportValue calls
  * no dependency cycles between nested stacks

Templates without nested stacks are reported as such and otherwise ignored.

    python yml-checker/check_nested.py [files or directories ...]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cfnlib as c
from cfnlib import Finding

CHECK = 'nested'


def _resolve(url, parent: Path, by_path, by_name) -> tuple[Path | None, str]:
    return c.resolve_template_url(url, parent, by_path, by_name)


def check_template(path: Path, doc: dict, by_path: dict[Path, dict],
                   by_name: dict[str, list[Path]]) -> tuple[list[Finding], dict[str, Path]]:
    name = c.rel(path)
    out: list[Finding] = []
    resolved: dict[str, Path] = {}

    children = c.nested_stack_resources(doc)
    if not children:
        return out, resolved

    res = c.resources(doc)

    for child in children:
        logical = child['logical_id']

        target, reason = _resolve(child['template_url'], path, by_path, by_name)
        if target is None:
            url = child['template_url']
            # A well-formed remote URL is fine - the object just is not available
            # offline, so the child contract cannot be verified. Only a local path
            # that does not exist is genuinely broken.
            remote = isinstance(url, str) and bool(c.REMOTE_RE.match(url))
            severity = 'error' if isinstance(url, str) and not remote else 'info'
            note = '; child contract not verified' if remote else ''
            out.append(Finding(name, CHECK, severity,
                               f'{logical}: cannot resolve TemplateURL ({reason}){note}'))
        else:
            resolved[logical] = target
        if target is None:
            continue
        child_doc = by_path.get(target)
        if child_doc is None:
            try:
                child_doc = c.load_template(target)
            except c.TemplateError as exc:
                out.append(Finding(name, CHECK, 'error',
                                   f'{logical}: child template {c.rel(target)} failed to parse: {exc}'))
                continue
            if not c.is_cfn_template(child_doc):
                out.append(Finding(name, CHECK, 'error',
                                   f'{logical}: {c.rel(target)} is not a CloudFormation template'))
                continue
        child_name = c.rel(target)

        # --- parameters passed down -------------------------------------
        child_params = c.parameter_names(child_doc)
        passed = {k for k in child['parameters'] if isinstance(k, str)}
        for key in sorted(passed - child_params):
            out.append(Finding(name, CHECK, 'error',
                               f'{logical}: passes parameter {key!r} which '
                               f'{child_name} does not declare'))
        missing = sorted(c.required_parameters(child_doc) - passed)
        for key in missing:
            out.append(Finding(name, CHECK, 'error',
                               f'{logical}: does not pass required parameter {key!r} '
                               f'(no Default in {child_name})'))

        # --- values read back up ----------------------------------------
        child_outputs = c.output_names(child_doc)
        for rid, attr in sorted(c.getatt_refs(doc)):
            if rid != logical or not attr.startswith('Outputs.'):
                continue
            out_name = attr[len('Outputs.'):]
            if out_name not in child_outputs:
                available = ', '.join(sorted(child_outputs)) or 'none'
                out.append(Finding(name, CHECK, 'error',
                                   f'{logical}: reads Outputs.{out_name} but {child_name} '
                                   f'only outputs: {available}'))

        # --- exports / imports are not needed in a nested stack ---------
        if any(isinstance(body, dict) and 'Export' in body
               for body in c.outputs(child_doc).values()):
            out.append(Finding(name, CHECK, 'warning',
                               f'{c.rel(target)}: has an Output Export block; exports are '
                               f'not needed when the stack is nested (use !GetAtt instead)'))
        if any((c.intrinsic(node) or ('',))[0] == 'ImportValue' for node in c.walk(child_doc)):
            out.append(Finding(name, CHECK, 'warning',
                               f'{c.rel(target)}: uses !ImportValue; values should arrive '
                               f'as parameters from the parent stack'))

        # --- DependsOn sanity (existence is checked by check_yaml) -------
        for dep in child['depends_on']:
            if dep in res and dep not in {s['logical_id'] for s in children}:
                out.append(Finding(name, CHECK, 'warning',
                                   f'{logical}: DependsOn {dep!r} is not a nested stack'))

        # Ordering: a stack that reads another stack's outputs must come after.
        refs_in_params = c.getatt_refs_in(child['parameters'])
        referenced = {rid for rid, attr in refs_in_params if attr.startswith('Outputs.')}
        if referenced and not child['depends_on']:
            out.append(Finding(name, CHECK, 'info',
                               f'{logical}: reads outputs from {', '.join(sorted(referenced))} '
                               f'but has no DependsOn (the !GetAtt already orders creation)'))
        for dep in child['depends_on']:
            if dep in referenced:
                out.append(Finding(name, CHECK, 'info',
                                   f'{logical}: DependsOn {dep} is redundant with the !GetAtt '
                                   f'reference but makes the ordering explicit'))

        # --- unused outputs ---------------------------------------------
        read_by_parent = {attr[len('Outputs.'):] for rid, attr in c.getatt_refs(doc)
                          if rid == logical and attr.startswith('Outputs.')}
        unread = sorted(child_outputs - read_by_parent)
        if unread and read_by_parent:
            out.append(Finding(name, CHECK, 'info',
                               f'{child_name}: output(s) not read by {name}: {", ".join(unread)}'))

    return out, resolved


def find_cycles(edges: dict[Path, set[Path]]) -> list[list[Path]]:
    cycles: list[list[Path]] = []
    state: dict[Path, int] = {}
    stack: list[Path] = []

    def visit(node: Path) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in edges.get(node, ()):
            if state.get(nxt) == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif state.get(nxt, 0) == 0:
                visit(nxt)
        stack.pop()
        state[node] = 2

    for node in edges:
        if state.get(node, 0) == 0:
            visit(node)
    return cycles


def run(docs: dict[Path, dict]) -> list[Finding]:
    findings: list[Finding] = []
    by_path, by_name = c.index_templates(docs)
    edges: dict[Path, set[Path]] = {}

    for path, doc in docs.items():
        template_findings, resolved = check_template(path, doc, by_path, by_name)
        findings += template_findings
        if any(child == path for child in resolved.values()):
            findings.append(Finding(c.rel(path), CHECK, 'error',
                                    'template references itself as a nested stack'))
        # keep self-loops out of the graph so a self-reference is reported once
        chain = {child for child in resolved.values() if child != path}
        if chain:
            edges[path] = chain

    seen_cycles = set()
    for cycle in find_cycles(edges):
        key = frozenset(cycle)
        if key in seen_cycles:
            continue
        seen_cycles.add(key)
        findings.append(Finding(c.rel(cycle[0]), CHECK, 'error',
                                'nested stack dependency cycle: ' +
                                ' -> '.join(c.rel(p) for p in cycle)))

    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('paths', nargs='*', help='template files or directories (default: .)')
    ap.add_argument('-q', '--quiet', action='store_true', help='only print findings')
    args = ap.parse_args(argv)

    loaded = c.load_all(args.paths, 'syntax')
    findings = loaded.findings + run(loaded.docs)

    parents = sum(1 for doc in loaded.docs.values() if c.nested_stack_resources(doc))
    stacks = sum(len(c.nested_stack_resources(doc)) for doc in loaded.docs.values())
    print(f'{len(loaded.docs)} template(s), {parents} parent(s), {stacks} nested stack resource(s)\n')
    return c.emit(findings, args.quiet)


if __name__ == '__main__':
    raise SystemExit(main())
