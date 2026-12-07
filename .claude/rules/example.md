---
paths:
  - "src/**"
  - "tests/**"
---

# Example path-scoped rule file

Claude Code loads this file only when a Read, Write or Edit touches a path
that matches one of the globs above. A Bash command alone never loads it, so
the root CLAUDE.md's "Before you…, read" table must name this file for work
that is done through the shell (a deploy, a test run).

Put the detail for one area here (conventions, traps, the exact commands),
and keep only a one-line hazard and a pointer in the root CLAUDE.md.

Rename it, change the globs to your tree, and delete this text.
