# yml-checker

Offline-friendly static checks for AWS CloudFormation templates (`.yml`, `.yaml`,
`.json`, `.template`). Nothing is hard-coded to one project: point it at any file
or directory.

No AWS credentials are needed. Everything is static analysis, except the optional
resource-schema pass, which downloads public JSON schemas.

## Quick start

```bash
python -m pip install pyyaml          # only dependency

python yml-checker/check.py                       # scan the current directory
python yml-checker/check.py root.yml              # one file
python yml-checker/check.py templates/            # a directory tree
python yml-checker/check.py a.yml b/ c.json       # a mix
```

Exit code is `0` on success, `1` when any error was found. CI-friendly.

## Options

| Flag | Effect |
|---|---|
| `--region <r>` | Region used to look up resource schemas (default `us-east-1`). Schemas are per-Region. |
| `--no-schemas` | Skip the schema pass entirely (fastest, fully offline). |
| `--offline` | Use only schemas already in `.schema-cache/`, never download. |
| `--strict` | Warnings also fail the run. |
| `-q`, `--quiet` | Print findings only, no summary. |

Individual passes can also be run on their own, with the same arguments:

```bash
python yml-checker/check_yaml.py .
python yml-checker/check_nested.py .
python yml-checker/check_schemas.py --region eu-west-1 .
```

## What the three passes do

### 1. `check_yaml.py` — syntax, structure, references

* Parses YAML/JSON; **duplicate keys** are an error (CloudFormation silently keeps
  the last one, which is a classic templating bug), as are tab characters.
* Validates the template skeleton: `AWSTemplateFormatVersion`, known top-level
  sections, `Resources` is a non-empty mapping, every resource has a valid
  `Type` of the form `Namespace::Service::Resource`, `Parameters.*.Type`,
  `Outputs.*.Value`.
* Validates references: every `!Ref` resolves to a resource, parameter or
  pseudo parameter; every `!GetAtt` targets an existing resource (and, for a
  nested stack, only `Outputs.<Name>`); every `${Var}` inside `!Sub` is defined
  by the template, a parameter, a pseudo parameter or the `!Sub` variable map.
* `DependsOn` targets must exist.

This pass catches most typos before CloudFormation ever sees the template.

### 2. `check_nested.py` — nested stack wiring

For every template containing `AWS::CloudFormation::Stack`, resolve each
`TemplateURL` — a relative local path, or a file name match when the URL is
already an `s3://`/`https://` URL produced by `aws cloudformation package` — and
check the contract between parent and child:

* parameters passed down exist on the child;
* child parameters with **no `Default`** are passed by the parent;
* every `!GetAtt <Child>.Outputs.<Name>` actually exists in the child's
  `Outputs` (the message lists the outputs that do exist);
* `Export` blocks and `!ImportValue` in a child are flagged as warnings — inside
  a nested stack values travel via parameters and `!GetAtt`;
* self-references and dependency **cycles** between templates;
* reports child outputs nobody reads (informational).

### 3. `check_schemas.py` — official resource schemas

Downloads the published provider schema for each resource type used, from
`https://schema.cloudformation.<region>.amazonaws.com/<type>.json`, and reports:

* property names that do not exist (with a case-insensitive "did you mean");
* missing required properties;
* coarse type mismatches (e.g. a string where an array is expected);
* `enum` violations;
* for `AWS::CloudFormation::Stack`, a missing `TemplateURL`, or a local path
  that does not exist.

Schemas are cached in `yml-checker/.schema-cache/`. Types without a published
schema (`Custom::*`, `AWS::Serverless::*`) are skipped.

## Reading the output

```
ERROR   [nested] root.yml: ComputeStack: reads Outputs.NotAnOutput but child.yml only outputs: SomeOutput
WARNING [nested] root.yml: child.yml: uses !ImportValue; values should arrive as parameters from the parent stack
INFO    [schemas] root.yml: NetworkStack: TemplateURL is a local path; `aws cloudformation package` uploads it to S3 and rewrites it
```

`ERROR` = will fail or is certainly wrong. `WARNING` = almost certainly wrong,
but legal. `INFO` = context only. Only `ERROR` affects the exit code unless
`--strict` is given.

## Known limitations

* A `TemplateURL` that is an intrinsic function (`!Sub`, `!Ref`, …) cannot be
  resolved statically; the child is reported as `info` and its contract is not
  checked. Run against the templates as files in one directory instead.
* `!GetAtt` attribute names are only validated for nested stacks. For other
  resource types the attribute is checked against the schema's property list
  only in passing, so `!GetAtt MyVpc.SomeMadeUpAttribute` is not reported.
* Only YAML and JSON are parsed. Templates that need `aws cloudformation package`
  first (e.g. `AWS::Serverless::*`) are not transformed before checking.
* Conditions, `Mappings` and `Fn::If` branches are not evaluated; a reference
  inside a branch is validated as if it were always used.

## Layout

```
yml-checker/
  cfnlib.py         shared loader, intrinsics, discovery, findings
  check_yaml.py     pass 1 - syntax, structure, references
  check_nested.py   pass 2 - nested stack contracts
  check_schemas.py  pass 3 - resource schema validation
  check.py          runs all passes, aggregates, sets the exit code
  .schema-cache/    downloaded schemas (git-ignored)
```
