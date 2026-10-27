# Comment authorship convention

Every comment in this repo says who wrote it.

## The rule

| Marker | Meaning |
|---|---|
| `[LLM]` | Written by an AI assistant |
| *(no marker)* | Written by me |
| `[ME]` | Written by me, stated explicitly where it might be confused for AI text |

One marker per **comment block**, on the first line that contains actual text.
Continuation lines of the same block are left unmarked so the marker does not
repeat down the page.

```yaml
# ---------------------------------------------------------------------------
# [LLM] NESTED STACKS
# ---------------------------------------------------------------------------
# The only resources in this template are AWS::CloudFormation::Stack objects
# ("child" or "nested" stacks). CloudFormation creates the parent stack and,
# in turn, creates and manages the child stacks as part of the same deployment.
```

```yaml
  # VPC                                   <- mine, unmarked
  # [LLM] Application Load Balancer - public subnets
```

A decorative rule (`# ----`) is not "text", so the marker goes on the next line.

## Why this order

Marking the assistant's comments rather than mine means unmarked text is the
default, so writing my own comments needs no ceremony. The `[ME]` token exists
for the cases where a comment sits next to AI-written code and the distinction
is worth stating outright.

If the balance ever flips — mostly my comments, rarely AI ones — swap the
tokens so the smaller set carries the marker.

## Finding them

```bash
# everything an assistant wrote
grep -rn '\[LLM\]' --include='*.yml' --include='*.yaml' --include='*.json' --include='*.py' .

# comments I flagged explicitly
grep -rn '\[ME\]' --include='*.yml' --include='*.yaml' --include='*.json' --include='*.py' .

# review only human-written comments in a file
grep -n '^[[:space:]]*#' root.yml | grep -v '\[LLM\]'
```

## Never break the template

The marker is a comment, never a value. It must never be added inside a string,
a CloudFormation property, an `!Sub` template or a heredoc — anything that would
change what CloudFormation sees. `yml-checker` will catch accidental damage to a
template:

```bash
python yml-checker/check.py
```

## Scope

* `CFTemplateNetwork.yml`, `CFTemplateCompute.yml` — section headings are mine;
  the `[LLM]` blocks are the nested-stack notes and the parameter/instance
  groupings added during the refactor.
* `root.yml` — written by an assistant in full, so every block is marked.
* `yml-checker/` — the whole folder is assistant-written; each file carries a
  file-level `[LLM]` line, so individual comments inside it are not marked.
