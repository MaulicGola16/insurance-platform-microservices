#!/usr/bin/env bash
# PostToolUse hook (Write|Edit|MultiEdit).
# Lints the edited file with the linter of its service. Fast feedback only —
# full test suites run via the test commands in CLAUDE.md and in CI.
# Exit 2 = lint errors; stderr is fed back to Claude so it can fix them.
# Missing tools (no node_modules, no ruff) are skipped silently.

file=$(node -e '
let raw=""; process.stdin.on("data",c=>raw+=c).on("end",()=>{
  try { const i=JSON.parse(raw); process.stdout.write((i.tool_input||{}).file_path||""); } catch {}
});')
[ -z "$file" ] && exit 0
file=${file//\\//}
[ -f "$file" ] || exit 0

# Walk up to the nearest service root.
find_root() {
  local dir; dir=$(dirname "$file")
  while [ "$dir" != "/" ] && [ "$dir" != "." ] && [ -n "$dir" ]; do
    for marker in "$@"; do [ -f "$dir/$marker" ] && { echo "$dir"; return; }; done
    [ "$dir" = "$CLAUDE_PROJECT_DIR" ] && return
    dir=$(dirname "$dir")
  done
}

case "$file" in
  *.js|*.jsx|*.ts|*.tsx|*.mjs|*.cjs)
    root=$(find_root package.json)
    [ -n "$root" ] && [ -x "$root/node_modules/.bin/eslint" ] || exit 0
    out=$(cd "$root" && ./node_modules/.bin/eslint --no-warn-ignored "$file" 2>&1) || {
      echo "ESLint errors in $file:" >&2; echo "$out" >&2; exit 2; }
    ;;
  *.py)
    command -v ruff >/dev/null 2>&1 || exit 0
    root=$(find_root pyproject.toml requirements.txt)
    out=$(cd "${root:-.}" && ruff check "$file" 2>&1) || {
      echo "Ruff errors in $file:" >&2; echo "$out" >&2; exit 2; }
    ;;
  *.java)
    # Checkstyle/SpotBugs are too slow per edit; they run in `./mvnw verify` and CI.
    exit 0
    ;;
esac
exit 0
