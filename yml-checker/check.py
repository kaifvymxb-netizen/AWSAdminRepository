#!/usr/bin/env python
# [LLM] Written by an AI assistant. Comment-authorship convention: ../CONVENTIONS.md
"""Run every yml-checker pass over one or more templates / directories.

    python yml-checker/check.py                      # scan the current directory
    python yml-checker/check.py root.yml templates/  # specific files or folders
    python yml-checker/check.py --region eu-west-1
    python yml-checker/check.py --no-schemas         # skip the download pass
    python yml-checker/check.py --strict             # warnings also fail

Exit code is 0 when no errors were found (no errors and no warnings with
--strict), otherwise 1.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cfnlib as c
import check_yaml
import check_nested
import check_schemas

PASSES = [
    ('syntax & structure', check_yaml.run),
    ('nested stack wiring', check_nested.run),
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Validate CloudFormation templates.')
    ap.add_argument('paths', nargs='*', help='template files or directories (default: .)')
    ap.add_argument('--region', default=check_schemas.DEFAULT_REGION,
                    help=f'region for resource schemas (default {check_schemas.DEFAULT_REGION})')
    ap.add_argument('--no-schemas', action='store_true', help='skip the resource schema pass')
    ap.add_argument('--offline', action='store_true', help='use only cached schemas')
    ap.add_argument('--strict', action='store_true', help='treat warnings as failures')
    ap.add_argument('-q', '--quiet', action='store_true', help='print findings only')
    args = ap.parse_args(argv)

    loaded = c.load_all(args.paths, 'syntax')
    findings: list[c.Finding] = list(loaded.findings)

    for label, runner in PASSES:
        results = runner(loaded.docs)
        findings += results
        if not args.quiet:
            print(f'  ran {label}: {len(results)} finding(s)')

    if not args.no_schemas:
        schema_findings, report = check_schemas.run(loaded.docs, args.region, args.offline)
        findings += schema_findings
        if not args.quiet:
            downloaded = sum(1 for s in report.values() if s == 'downloaded')
            print(f'  ran resource schemas ({args.region}): {len(schema_findings)} finding(s), '
                  f'{len(report)} type(s), {downloaded} downloaded')

    if not args.quiet:
        print()
        print(f'Templates scanned : {loaded.total}')
        print(f'CloudFormation    : {len(loaded.docs)}')
        print(f'Parse failures    : {loaded.unparsable}')
        print(f'Other files       : {len(loaded.skipped)} skipped (not CloudFormation)')
        nested = sum(len(c.nested_stack_resources(d)) for d in loaded.docs.values())
        if nested:
            parents = sum(1 for d in loaded.docs.values() if c.nested_stack_resources(d))
            print(f'Nested stacks     : {nested} across {parents} parent template(s)')
        print()

    # collapse identical findings reported by more than one pass
    unique: list[c.Finding] = []
    seen: set[tuple[str, str, str]] = set()
    for f in findings:
        key = (f.file, f.severity, f.message)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    findings = unique

    code = c.emit(findings, args.quiet)
    if args.strict and code == 0 and any(f.severity == 'warning' for f in findings):
        print('--strict: failing because warnings were found')
        return 1
    return code


if __name__ == '__main__':
    raise SystemExit(main())
