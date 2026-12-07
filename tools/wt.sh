#!/usr/bin/env bash
# wt.sh — isolated git worktrees for parallel Claude Code sessions.
#
# Each branch gets its own checkout under $WT_ROOT (default ~/worktrees/),
# outside the repo, so parallel sessions never share a working tree and
# nothing lands inside the main checkout or its file watchers.
#
# Configuration (environment):
#   WT_ROOT   where worktrees live              (default: $HOME/worktrees)
#   WT_BASE   the ref "merged" is judged against (default: origin/main)
#   WT_GATE   the check printed after `new`     (default: a generic hint)
#
# DURABILITY: uncommitted work in a worktree exists in exactly one place; if
# WT_ROOT is a container volume, `docker volume rm`/`prune` destroys it. Checkpoint
# with `wt.sh save` — that, not the volume, is what gets work off this machine.
#
# Usage:
#   tools/wt.sh new <branch> [--from <base>]   create a worktree, print the cd command
#   tools/wt.sh save <branch> [-m <msg>] [--yes] [--no-push]
#                                              checkpoint: commit + push, KEEP the worktree
#   tools/wt.sh finish <branch> -m <msg> [--yes] [--no-push]
#                                              commit, push, remove the worktree
#   tools/wt.sh list                           show worktrees and their status
#   tools/wt.sh drop <branch> [--force]        remove a worktree without committing
#   tools/wt.sh prune [--execute] [--worktrees-only] [--keep-branches]
#                                              clean up everything merged into origin/main
#
# `prune` is the after-the-merge verb: you merge PRs on GitHub, then run it once
# here to reclaim the worktrees and local branch refs those PRs left behind.
# It is a DRY RUN by default — it prints exactly what it would remove and exits
# without touching anything. Re-run with --execute to perform it.
#
# `list` reports a state column against origin/main:
#   merged     safe to drop — all work is in origin/main (squash merges included)
#   unpushed:N N commits exist only locally; drop prompts before removing
#   pushed     on origin but not yet merged
# Squash merges are detected by content, not ancestry: `git branch --merged`
# reports every squash-merged PR as unmerged.
#
set -euo pipefail

WORKTREE_ROOT="${WT_ROOT:-$HOME/worktrees}"
BASE="${WT_BASE:-origin/main}"
PROTECTED_BRANCHES="main master"

die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# Ask a y/N question. Reads /dev/tty when one is attached (so the prompt still
# works with piped stdin), else falls back to stdin, else refuses rather than
# silently assuming "yes" in a non-interactive context.
confirm() {
  local prompt=$1 reply
  # `[ -c /dev/tty ]` passes even where opening it fails (no controlling
  # terminal — a container exec, CI, a subshell with stdio redirected), which
  # leaked two "No such device or address" errors over the real prompt. Probe
  # by actually opening it.
  if { : < /dev/tty; } 2>/dev/null; then
    printf '%s' "$prompt" > /dev/tty
    read -r reply < /dev/tty || return 1
  elif [ -t 0 ]; then
    printf '%s' "$prompt"
    read -r reply || return 1
  else
    # 'drop' takes --force, the commit verbs take --yes; name both rather than
    # sending a 'drop' caller to a flag it does not accept.
    die "no terminal available for confirmation; re-run with --yes (save/finish) or --force (drop)"
  fi
  case $reply in [yY]|[yY][eE][sS]) return 0 ;; *) return 1 ;; esac
}
warn() { printf '\033[33mwarn:\033[0m %s\n' "$*" >&2; }
info() { printf '\033[36m%s\033[0m\n' "$*"; }

# Resolve the main repo even when invoked from inside a worktree.
repo_root() {
  local common
  common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) \
    || die "not inside a git repository"
  dirname "$common"
}

# Branch names may contain '/', which is illegal in a directory name component.
slugify() { printf '%s' "$1" | tr '/' '-' | tr -cd '[:alnum:]._-'; }

# Classify a branch's work against origin/main. Echoes one of:
#   merged     every commit is in origin/main (ordinary OR squash merge)
#   unpushed:N N commits exist only locally
#   pushed     on origin, not yet in origin/main
#   unknown    no origin/main to compare against
#
# Why this is not `git branch --merged` alone: PRs may land either way. A
# squash creates a NEW commit with a different sha, so a squashed branch is
# never an ancestor of main and `--merged` reports it "unmerged". Combined with
# the remote branch being auto-deleted on merge (which makes
# `rev-list origin/$b..$b` fail with no upstream), a fully-merged branch looks
# exactly like unpushed work about to be destroyed.
#
# So there are two tests, and a branch is merged if EITHER passes:
#
#   1. Ancestry — the branch tip is already in origin/main. Covers a merge
#      commit and a fast-forward. Safe by construction: every
#      commit reachable from the tip is upstream, so nothing can be lost.
#   2. Content — synthesize a commit carrying the branch's tree on top of the
#      merge-base, then ask `git cherry` whether an equivalent patch is already
#      upstream (the patch-id equivalence `git cherry` uses for rebases). This
#      is what makes a squash detectable; ancestry alone never can.
#
# Test 2 cannot stand in for test 1. When the branch was merged with a merge
# commit or fast-forwarded, the merge-base IS the tip, the synthesized diff is
# empty, and `git cherry` reports an empty patch as NOT upstream ('+'). A
# branch whose commits net to no change (commit + revert) is not an ancestor
# and reads `pushed` — the conservative answer, since it is never auto-deleted.
branch_state() {
  local b=$1 root=$2 base tree tmp n
  git -C "$root" rev-parse --verify --quiet "$BASE" >/dev/null || { echo unknown; return; }

  # Test 1, ancestry: merge commit or fast-forward. See above.
  if git -C "$root" merge-base --is-ancestor "$b" "$BASE" 2>/dev/null; then
    echo merged; return
  fi

  # Test 2, content: squash.
  base=$(git -C "$root" merge-base "$BASE" "$b" 2>/dev/null) || { echo unknown; return; }
  tree=$(git -C "$root" rev-parse --verify --quiet "$b^{tree}") || { echo unknown; return; }
  # commit-tree needs an author/committer identity (git config user.*).
  tmp=$(git -C "$root" commit-tree "$tree" -p "$base" -m _ 2>/dev/null) || tmp=""
  if [ -n "$tmp" ] && git -C "$root" cherry "$BASE" "$tmp" 2>/dev/null | grep -q '^-'; then
    echo merged; return
  fi

  # Not merged. Distinguish "safe on origin" from "exists only here" — the
  # latter is the only state where dropping destroys work.
  if git -C "$root" rev-parse --verify --quiet "origin/$b" >/dev/null; then
    n=$(git -C "$root" rev-list --count "origin/$b..$b" 2>/dev/null || echo 0)
    [ "$n" -gt 0 ] && echo "unpushed:$n" || echo pushed
  else
    n=$(git -C "$root" rev-list --count "$base..$b" 2>/dev/null || echo 0)
    [ "$n" -gt 0 ] && echo "unpushed:$n" || echo pushed
  fi
}

is_protected() {
  local b=$1 p
  for p in $PROTECTED_BRANCHES; do [ "$b" = "$p" ] && return 0; done
  return 1
}

require_clean_index() {
  # A worktree add does not touch the main tree's index, but a dirty main tree
  # with staged-but-uncommitted work is a sign of a half-finished operation.
  git -C "$1" diff-index --quiet HEAD -- 2>/dev/null || \
    warn "main worktree has uncommitted changes; they are NOT carried into the new worktree"
}

# Print pending changes and warn about artifact-shaped paths.
# Takes only $status: the caller already knows the directory, and an unused
# parameter here trips shellcheck SC2034.
show_pending_changes() {
  local status=$1 suspicious
  printf '\n%s\n' "$(info "changes to be committed ($(printf '%s\n' "$status" | wc -l | tr -d ' ') paths):")"
  printf '%s\n' "$status"
  suspicious=$(printf '%s\n' "$status" | awk '{ $1=""; sub(/^ /,""); print }' \
    | grep -Ei '(^|/)(\.venv|venv|node_modules|build|dist|target|__pycache__)(/|$)|\.(png|jpg|gif|zip|tar|gz|bin)$' || true)
  if [ -n "$suspicious" ]; then
    warn "these look like build artifacts or large binaries:"
    printf '%s\n' "$suspicious" | sed 's/^/    /' >&2
  fi
}

cmd_new() {
  local branch="" base=""
  while [ $# -gt 0 ]; do
    case $1 in
      --from) base=${2:-}; [ -n "$base" ] || die "--from needs a value"; shift 2 ;;
      -*)     die "unknown flag for 'new': $1" ;;
      *)      [ -z "$branch" ] || die "unexpected argument: $1"; branch=$1; shift ;;
    esac
  done
  [ -n "$branch" ] || die "usage: wt.sh new <branch> [--from <base>]"
  is_protected "$branch" && die "refusing to create a worktree for protected branch '$branch'"

  local root dir
  root=$(repo_root)
  dir="$WORKTREE_ROOT/$(slugify "$branch")"

  if [ -e "$dir" ]; then
    if git -C "$root" worktree list --porcelain | grep -qxF "worktree $dir"; then
      info "worktree already exists — reusing it"
      print_enter "$dir" "$branch"; return 0
    fi
    die "path '$dir' exists but is not a registered worktree; remove it or set WT_ROOT"
  fi

  mkdir -p "$WORKTREE_ROOT"
  require_clean_index "$root"

  # Clear admin entries whose checkout is gone (e.g. a manually deleted worktree).
  git -C "$root" worktree prune

  # Three cases: branch exists locally / exists only on origin / is new.
  local -a add_args=(worktree add "$dir")
  if git -C "$root" show-ref --verify --quiet "refs/heads/$branch"; then
    if git -C "$root" worktree list --porcelain | grep -qxF "branch refs/heads/$branch"; then
      die "branch '$branch' is already checked out in another worktree (see: wt.sh list)"
    fi
    info "branch '$branch' exists locally — checking it out"
    add_args+=("$branch")
  elif git -C "$root" ls-remote --exit-code --heads origin "$branch" >/dev/null 2>&1; then
    info "branch '$branch' exists on origin — tracking it"
    git -C "$root" fetch --quiet origin "$branch" \
      || die "fetch of origin/$branch failed"
    add_args+=(-b "$branch" --track "origin/$branch")
  else
    local start=${base:-HEAD}
    git -C "$root" rev-parse --verify --quiet "$start^{commit}" >/dev/null \
      || die "base '$start' is not a valid commit"
    info "creating new branch '$branch' from '$start'"
    add_args+=(-b "$branch" "$start")
  fi

  git -C "$root" "${add_args[@]}" || die "git worktree add failed"
  print_enter "$dir" "$branch"
}

print_enter() {
  local dir=$1 branch=$2
  cat <<EOF

$(info "worktree ready")

  cd $dir

Branch: $branch
Gate before committing (from inside the worktree):

  ${WT_GATE:-run the targeted tests and linters for this change (set WT_GATE to print yours)}

Checkpoint as you go (commits + pushes, keeps the worktree):

  tools/wt.sh save $branch

When done:

  tools/wt.sh finish $branch -m "your commit message"

EOF
}

cmd_finish() {
  local branch="" msg="" assume_yes=0 do_push=1
  while [ $# -gt 0 ]; do
    case $1 in
      -m|--message) msg=${2:-}; [ -n "$msg" ] || die "-m needs a value"; shift 2 ;;
      -y|--yes)     assume_yes=1; shift ;;
      --no-push)    do_push=0; shift ;;
      -*)           die "unknown flag for 'finish': $1" ;;
      *)            [ -z "$branch" ] || die "unexpected argument: $1"; branch=$1; shift ;;
    esac
  done
  [ -n "$branch" ] || die "usage: wt.sh finish <branch> -m <message> [--yes] [--no-push]"
  [ -n "$msg" ]    || die "a commit message is required (-m)"
  is_protected "$branch" && die "refusing to commit directly to protected branch '$branch'"

  local root dir; root=$(repo_root); dir="$WORKTREE_ROOT/$(slugify "$branch")"
  [ -d "$dir" ] || die "no worktree at '$dir' (see: wt.sh list)"

  local actual; actual=$(git -C "$dir" rev-parse --abbrev-ref HEAD)
  [ "$actual" = "$branch" ] || die "worktree at '$dir' is on '$actual', not '$branch'"

  # --- what would be committed -------------------------------------------------
  local status; status=$(git -C "$dir" status --porcelain)
  if [ -z "$status" ]; then
    info "no changes to commit"
  else
    # Surfaces anything large or suspicious that 'add -A' would sweep in.
    show_pending_changes "$status"

    if [ "$assume_yes" -eq 0 ]; then
      confirm "$(printf '\nCommit all of the above to %s? [y/N] ' "$branch")" \
        || die "aborted; worktree left intact at $dir"
    fi

    git -C "$dir" add -A || die "git add failed"
    git -C "$dir" commit -m "$msg" || die "git commit failed"
    info "committed"
  fi

  # --- push --------------------------------------------------------------------
  if [ "$do_push" -eq 1 ]; then
    if ! git -C "$dir" rev-parse --verify --quiet "$branch" >/dev/null; then
      die "branch '$branch' has no commits to push"
    fi
    info "pushing to origin/$branch"
    if ! git -C "$dir" push --set-upstream origin "$branch"; then
      warn "push failed — worktree left intact at $dir"
      warn "fix the cause (auth, non-fast-forward, protected branch) and retry:"
      warn "    git -C $dir push --set-upstream origin $branch"
      warn "then: tools/wt.sh drop $branch"
      exit 1
    fi
  else
    info "skipping push (--no-push)"
  fi

  # --- remove ------------------------------------------------------------------
  # Only safe now: everything is committed and (unless --no-push) on origin.
  local unpushed=0
  if [ "$do_push" -eq 0 ]; then unpushed=1; fi
  if [ "$unpushed" -eq 1 ] && [ "$assume_yes" -eq 0 ]; then
    confirm 'Branch was not pushed. Remove the worktree anyway? [y/N] ' \
      || { info "worktree kept at $dir"; exit 0; }
  fi

  git -C "$root" worktree remove "$dir" \
    || die "worktree remove failed; inspect $dir, then: git worktree remove --force $dir"
  git -C "$root" worktree prune
  if [ "$do_push" -eq 1 ]; then
    info "worktree removed; branch '$branch' still exists locally and on origin"
  else
    info "worktree removed; branch '$branch' still exists locally (NOT pushed)"
  fi
}

# Checkpoint verb. Identical to 'finish' except it KEEPS the worktree, so it is
# safe to run mid-task. This is the verb that gets uncommitted work off this
# machine.
cmd_save() {
  local branch="" msg="" assume_yes=0 do_push=1
  while [ $# -gt 0 ]; do
    case $1 in
      -m|--message) msg=${2:-}; [ -n "$msg" ] || die "-m needs a value"; shift 2 ;;
      -y|--yes)     assume_yes=1; shift ;;
      --no-push)    do_push=0; shift ;;
      -*)           die "unknown flag for 'save': $1" ;;
      *)            [ -z "$branch" ] || die "unexpected argument: $1"; branch=$1; shift ;;
    esac
  done
  [ -n "$branch" ] || die "usage: wt.sh save <branch> [-m <msg>] [--yes] [--no-push]"
  is_protected "$branch" && die "refusing to commit directly to protected branch '$branch'"

  local root dir; root=$(repo_root); dir="$WORKTREE_ROOT/$(slugify "$branch")"
  [ -d "$dir" ] || die "no worktree at '$dir' (see: wt.sh list)"

  # A detached HEAD reports 'HEAD', which never equals $branch, so this refuses.
  # That is intended — do not relax it into accepting 'HEAD'.
  local actual; actual=$(git -C "$dir" rev-parse --abbrev-ref HEAD)
  [ "$actual" = "$branch" ] || die "worktree at '$dir' is on '$actual', not '$branch'"

  [ -n "$msg" ] || msg="WIP: $branch $(date -u +%Y-%m-%dT%H:%M:%SZ)"

  local status; status=$(git -C "$dir" status --porcelain)
  if [ -z "$status" ]; then
    info "no local changes"
  else
    show_pending_changes "$status"
    if [ "$assume_yes" -eq 0 ]; then
      confirm "$(printf '\nCommit all of the above to %s? [y/N] ' "$branch")" \
        || die "aborted; worktree left intact at $dir"
    fi
    git -C "$dir" add -A           || die "git add failed"
    git -C "$dir" commit -m "$msg" || die "git commit failed"
    info "committed"
  fi

  # Runs even with a clean tree: rescues already-committed but unpushed work.
  if [ "$do_push" -eq 1 ]; then
    info "pushing to origin/$branch"
    git -C "$dir" push --set-upstream origin "$branch" \
      || die "push failed; commits and worktree left intact at $dir"
  else
    warn "not pushed — these commits exist only on this machine"
  fi

  info "worktree kept at $dir"
}

cmd_drop() {
  local branch="" force=0
  while [ $# -gt 0 ]; do
    case $1 in
      -f|--force) force=1; shift ;;
      -*)         die "unknown flag for 'drop': $1" ;;
      *)          [ -z "$branch" ] || die "unexpected argument: $1"; branch=$1; shift ;;
    esac
  done
  [ -n "$branch" ] || die "usage: wt.sh drop <branch> [--force]"

  local root dir; root=$(repo_root); dir="$WORKTREE_ROOT/$(slugify "$branch")"
  [ -d "$dir" ] || { git -C "$root" worktree prune; die "no worktree at '$dir'"; }

  if [ -n "$(git -C "$dir" status --porcelain)" ] && [ "$force" -eq 0 ]; then
    git -C "$dir" status --short
    die "worktree has uncommitted changes; use 'finish' to keep them, or 'drop --force' to discard"
  fi

  # A CLEAN tree can still hold commits that exist nowhere else — and a clean
  # merged worktree looks identical to one holding unpushed work, so the
  # uncommitted-changes guard above does not cover this case at all. Removing
  # the worktree does not delete the branch, but it does hide the work from
  # `wt.sh list`, which is how it gets forgotten and eventually pruned.
  local state; state=$(branch_state "$branch" "$root")
  case $state in
    unpushed:*)
      warn "branch '$branch' has ${state#unpushed:} commit(s) that are NOT on origin"
      git -C "$root" --no-pager log --oneline "$BASE..$branch" 2>/dev/null | head -10 >&2 || true
      if [ "$force" -eq 0 ]; then
        confirm 'Remove anyway? These commits exist only locally. [y/N] ' \
          || die "aborted; worktree kept at $dir. Push first with: tools/wt.sh save $branch"
      fi
      ;;
    merged) info "branch '$branch' is fully merged into $BASE" ;;
  esac

  local remove=(worktree remove "$dir")
  [ "$force" -eq 1 ] && remove=(worktree remove --force "$dir")
  git -C "$root" "${remove[@]}" || die "worktree remove failed"
  git -C "$root" worktree prune
  info "removed $dir"
}

# Reclaim everything already merged into origin/main: the worktrees, and the
# local branch refs those worktrees leave behind. This is the counterpart to
# doing the merge on GitHub — nothing on the remote side tells this clone
# that a branch is done, so the refs accumulate silently.
#
# DRY RUN BY DEFAULT. Deleting work is not something to discover after the
# fact, so the default invocation only reports; --execute performs it.
#
# Safety comes entirely from branch_state(): only the 'merged' state is ever
# acted on, and that state is decided by CONTENT (patch-id equivalence against
# origin/main), so squash merges count and unpushed work never does. A branch
# in any other state — pushed, unpushed:N, unknown — is left completely alone.
cmd_prune() {
  local execute=0 worktrees_only=0 keep_branches=0 no_fetch=0
  while [ $# -gt 0 ]; do
    case $1 in
      --execute|--yes|-y) execute=1; shift ;;
      --dry-run)          execute=0; shift ;;
      --worktrees-only)   worktrees_only=1; shift ;;
      --keep-branches)    keep_branches=1; shift ;;
      --no-fetch)         no_fetch=1; shift ;;
      -*)                 die "unknown flag for 'prune': $1" ;;
      *)                  die "unexpected argument: $1 (prune takes no branch name)" ;;
    esac
  done

  local root; root=$(repo_root)

  # Everything downstream is judged against origin/main, so a stale origin/main
  # is not a wrong answer but a DANGEROUS one: a branch merged upstream five
  # minutes ago still reads as 'pushed' and silently survives the prune, while
  # the reverse never happens. Fetch first unless explicitly told not to.
  if [ "$no_fetch" -eq 0 ]; then
    info "fetching origin"
    git -C "$root" fetch --quiet --prune origin || warn "fetch failed; judging against a possibly stale $BASE"
  fi
  git -C "$root" rev-parse --verify --quiet "$BASE" >/dev/null \
    || die "no $BASE to compare against; cannot decide what is merged"

  git -C "$root" worktree prune

  # --- classify worktrees ------------------------------------------------------
  local -a wt_remove=() wt_dirty=() wt_keep=()
  local path branch state
  while read -r path; do
    [ -n "$path" ] || continue
    [ "$path" = "$root" ] && continue          # never the main checkout
    branch=$(git -C "$path" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')
    is_protected "$branch" && continue
    state=$(branch_state "$branch" "$root")
    if [ "$state" != merged ]; then
      wt_keep+=("$branch|$path|$state")
    elif [ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]; then
      # Merged, but the checkout holds uncommitted edits. Those exist in exactly
      # one place on earth (see the DURABILITY note at the top), and 'merged'
      # says nothing about them — it describes committed content only.
      wt_dirty+=("$branch|$path")
    else
      wt_remove+=("$branch|$path")
    fi
  done < <(git -C "$root" worktree list --porcelain | awk '/^worktree /{print $2}')

  # --- classify branches -------------------------------------------------------
  # A branch checked out in a worktree cannot be deleted while that worktree
  # exists, so the ones we are about to remove are eligible too — order matters,
  # and the execute phase below removes worktrees first for exactly this reason.
  local -a br_delete=()
  local b
  if [ "$worktrees_only" -eq 0 ] && [ "$keep_branches" -eq 0 ]; then
    local -a blocked=()
    local entry
    # ${a[@]+"${a[@]}"}, not "${a[@]}": macOS ships bash 3.2, where expanding an empty
    # array under `set -u` is an "unbound variable" error that aborts the prune.
    for entry in ${wt_dirty[@]+"${wt_dirty[@]}"} ${wt_keep[@]+"${wt_keep[@]}"}; do blocked+=("${entry%%|*}"); done
    while read -r b; do
      [ -n "$b" ] || continue
      is_protected "$b" && continue
      local skip=0 x
      for x in "${blocked[@]:-}"; do [ "$b" = "$x" ] && { skip=1; break; }; done
      [ "$skip" -eq 1 ] && continue
      [ "$(branch_state "$b" "$root")" = merged ] && br_delete+=("$b")
    done < <(git -C "$root" branch --format='%(refname:short)')
  fi

  # --- report ------------------------------------------------------------------
  local total=$(( ${#wt_remove[@]} + ${#br_delete[@]} ))
  local e
  if [ ${#wt_remove[@]} -gt 0 ]; then
    printf '\n%s\n' "$(info "worktrees to remove (${#wt_remove[@]}):")"
    for e in "${wt_remove[@]}"; do printf '    %-44s %s\n' "${e%%|*}" "${e#*|}"; done
  fi
  if [ ${#br_delete[@]} -gt 0 ]; then
    printf '\n%s\n' "$(info "merged branches to delete (${#br_delete[@]}):")"
    for e in "${br_delete[@]}"; do printf '    %s\n' "$e"; done
  fi
  if [ ${#wt_dirty[@]} -gt 0 ]; then
    printf '\n%s\n' "$(info "skipped — merged but the worktree has uncommitted changes:")"
    for e in "${wt_dirty[@]}"; do
      printf '    %-44s %s\n' "${e%%|*}" "${e#*|}"
      printf '      discard with: tools/wt.sh drop %s --force\n' "${e%%|*}"
    done
  fi
  if [ ${#wt_keep[@]} -gt 0 ]; then
    printf '\n%s\n' "$(info "kept — not merged into $BASE:")"
    for e in "${wt_keep[@]}"; do
      branch=${e%%|*}; path=${e#*|}; state=${path#*|}; path=${path%%|*}
      printf '    %-44s %s\n' "$branch" "$state"
    done
  fi

  if [ "$total" -eq 0 ]; then
    printf '\n'; info "nothing to prune"; return 0
  fi

  if [ "$execute" -eq 0 ]; then
    cat <<EOF

$(info "dry run — nothing was removed")

  tools/wt.sh prune --execute

EOF
    return 0
  fi

  # --- execute -----------------------------------------------------------------
  printf '\n'
  local failed=0
  for e in ${wt_remove[@]+"${wt_remove[@]}"}; do
    branch=${e%%|*}; path=${e#*|}
    if git -C "$root" worktree remove "$path"; then
      info "removed worktree $path"
    else
      warn "worktree remove failed for $path; leaving branch '$branch' in place"
      failed=1
      # Drop it from the delete list: the ref is still checked out there.
      local -a kept=(); for x in "${br_delete[@]:-}"; do [ "$x" = "$branch" ] || kept+=("$x"); done
      br_delete=("${kept[@]:-}")
    fi
  done
  git -C "$root" worktree prune

  for b in "${br_delete[@]:-}"; do
    [ -n "$b" ] || continue
    # -D, not -d: a squash-merged branch is not an ancestor of main, so -d
    # refuses every branch this command exists to delete. The authority to use
    # -D comes from branch_state having already proved the content is upstream.
    if git -C "$root" branch -D "$b" >/dev/null 2>&1; then
      info "deleted branch $b"
    else
      warn "could not delete branch $b"; failed=1
    fi
  done

  printf '\n'
  info "pruned ${#wt_remove[@]} worktree(s), ${#br_delete[@]} branch(es)"
  [ "$failed" -eq 0 ] || warn "some removals failed (see above)"
}

cmd_list() {
  local root; root=$(repo_root)
  git -C "$root" worktree prune
  local path branch dirty state
  git -C "$root" worktree list --porcelain | awk '/^worktree /{print $2}' | while read -r path; do
    branch=$(git -C "$path" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')
    if [ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]; then dirty="dirty"; else dirty="clean"; fi
    if is_protected "$branch"; then state="-"; else state=$(branch_state "$branch" "$root"); fi
    printf '%-10s %-12s %-28s %s\n' "$dirty" "$state" "$branch" "$path"
  done
}

main() {
  [ $# -gt 0 ] || { grep -E '^#( |$)' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
  local sub=$1; shift
  case $sub in
    new)            cmd_new "$@" ;;
    save)           cmd_save "$@" ;;
    finish)         cmd_finish "$@" ;;
    drop)           cmd_drop "$@" ;;
    prune)          cmd_prune "$@" ;;
    list|ls)        cmd_list "$@" ;;
    -h|--help|help) grep -E '^#( |$)' "$0" | sed 's/^# \{0,1\}//' ;;
    *)              die "unknown subcommand '$sub' (try: new, save, finish, drop, list, prune)" ;;
  esac
}

main "$@"
