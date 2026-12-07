#!/usr/bin/env bash
# Copy this blueprint into a project: ./install.sh /path/to/project
#
# Never overwrites: a file that already exists in the project is skipped and
# listed, so you can merge it by hand (settings.json above all).
set -eu

src=$(cd "$(dirname "$0")" && pwd)
dst=${1:?usage: install.sh /path/to/project}
[ -d "$dst" ] || { echo "install: $dst is not a directory" >&2; exit 2; }

skipped=()
copy() {  # copy <rel-src> <rel-dst>
  if [ -e "$dst/$2" ]; then
    skipped+=("$2")
  else
    mkdir -p "$(dirname "$dst/$2")"
    cp -p "$src/$1" "$dst/$2"
    echo "  + $2"
  fi
}

echo "Installing into $dst"
while IFS= read -r f; do copy "$f" "$f"; done < <(cd "$src" && find .claude -type f ! -name '*.pyc' | sort)
for t in "$src"/tests/test_*.py; do
  rel="tests/claude_setup/$(basename "$t")"
  if [ ! -e "$dst/$rel" ]; then
    copy "tests/$(basename "$t")" "$rel"
    # One directory deeper than in the blueprint: the project root is parents[2].
    sed -i.bak 's/parents\[1\]/parents[2]/' "$dst/$rel" && rm -f "$dst/$rel.bak"
  else
    skipped+=("$rel")
  fi
done
copy templates/CLAUDE.md CLAUDE.md
copy tools/wt.sh tools/wt.sh

if [ ${#skipped[@]} -gt 0 ]; then
  echo
  echo "Skipped (already present; merge by hand):"
  printf '  = %s\n' "${skipped[@]}"
fi
echo
echo "Next: rewrite CLAUDE.md for the project, then run: python3 -m pytest tests/claude_setup -q"
