#!/usr/bin/env bash
# Monthly update of Deep-Cuts/masters on the desktop (docs/design/masters.md section 4):
# read every system's catalogue and GitHub sources, plus new entries and one twelfth of
# the rest (slice month - 1), verify with press check-masters, and commit changed files
# in data/ as the local git user (never a bot).
#
#   scripts/masters-update.sh [--slice N] [--systems LIST] [--contact URL] [--report PATH] [--push] [MASTERS]
set -euo pipefail

masters="$HOME/Sites/masters"
contact="${LINER_NOTES_CONTACT:-https://github.com/Deep-Cuts}"
slice=""
systems=""
report_out=""
push=false

while [ $# -gt 0 ]; do
  case "$1" in
    --slice) slice="$2"; shift 2 ;;
    --systems) systems="$2"; shift 2 ;;
    --contact) contact="$2"; shift 2 ;;
    --report) report_out="$2"; shift 2 ;;
    --push) push=true; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    -*) echo "error: unknown option $1" >&2; exit 2 ;;
    *) masters="$1"; shift ;;
  esac
done

here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"

if [ ! -d "$masters/.git" ]; then
  echo "error: $masters is not a git checkout" >&2
  exit 1
fi
branch="$(git -C "$masters" branch --show-current)"
if [ "$branch" != "main" ]; then
  echo "error: $masters is on branch '${branch:-detached}', not main" >&2
  exit 1
fi
if [ -n "$(git -C "$masters" status --porcelain)" ]; then
  echo "error: $masters has uncommitted changes: commit or clean it first" >&2
  exit 1
fi

sync_origin() {
  git -C "$masters" fetch -q origin main
  local ahead behind
  behind="$(git -C "$masters" rev-list --count HEAD..origin/main)"
  ahead="$(git -C "$masters" rev-list --count origin/main..HEAD)"
  if [ "$behind" -eq 0 ]; then
    return 0
  fi
  if [ "$ahead" -eq 0 ]; then
    git -C "$masters" merge --ff-only -q origin/main
  elif ! git -C "$masters" rebase -q origin/main; then
    git -C "$masters" rebase --abort 2>/dev/null || true
    echo "error: rebase onto origin/main conflicted in $masters" >&2
    return 1
  fi
}

push_main() {
  git -C "$masters" fetch -q origin main
  local ahead behind
  behind="$(git -C "$masters" rev-list --count HEAD..origin/main)"
  if [ "$behind" -gt 0 ]; then
    if [ -n "$(git -C "$masters" status --porcelain)" ]; then
      echo "error: $masters has uncommitted changes outside data/; cannot rebase onto origin/main" >&2
      return 1
    fi
    if ! git -C "$masters" rebase -q origin/main; then
      git -C "$masters" rebase --abort 2>/dev/null || true
      echo "error: rebase onto origin/main conflicted in $masters" >&2
      return 1
    fi
    if ! python3 -m linernotes press check-masters "$masters"; then
      echo "error: press check-masters failed after rebase in $masters" >&2
      return 1
    fi
  fi
  ahead="$(git -C "$masters" rev-list --count origin/main..HEAD)"
  if [ "$ahead" -gt 0 ]; then
    git -C "$masters" push origin main
  fi
}

sync_origin

if [ -z "${GITHUB_TOKEN:-}" ]; then
  GITHUB_TOKEN="$(gh auth token 2>/dev/null || true)"
  if [ -z "$GITHUB_TOKEN" ]; then
    echo "error: no GITHUB_TOKEN (and gh auth token failed)" >&2
    exit 1
  fi
  export GITHUB_TOKEN
fi

tmp="$(mktemp -d /tmp/masters-update.XXXXXX)"
dirty_guard=false
committed=false
cleanup() {
  rm -rf "$tmp"
  if $dirty_guard && ! $committed; then
    git -C "$masters" restore --staged --worktree -- data 2>/dev/null || true
    git -C "$masters" clean -fd -- data 2>/dev/null || true
  fi
}
trap cleanup EXIT

cmd=(python3 -m linernotes press update "$masters" --contact "$contact" --report "$tmp/report.json")
[ -n "$slice" ] && cmd+=(--slice "$slice")
[ -n "$systems" ] && cmd+=(--systems "$systems")

dirty_guard=true
rc=0
"${cmd[@]}" || rc=$?

if [ -n "$report_out" ] && [ -f "$tmp/report.json" ]; then
  cp "$tmp/report.json" "$report_out"
fi

if [ "$rc" -ne 0 ] && [ "$rc" -ne 3 ]; then
  echo "error: press update stopped (exit $rc); reset data/ in $masters" >&2
  exit 1
fi

if ! python3 -m linernotes press check-masters "$masters"; then
  echo "error: press check-masters failed; reset data/ in $masters" >&2
  exit 1
fi

if [ -z "$(git -C "$masters" status --porcelain -- data)" ]; then
  committed=true
  echo "no changes in data/" >&2
else
  git -C "$masters" add -A -- data
  msg="$(python3 - "$tmp/report.json" <<'EOF'
import datetime, json, sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
sl = int(report.get("slice", 0)) + 1
reqs = report.get("requests") or {}
wiki = int(reqs.get("wikimedia") or 0)
gh = int(reqs.get("github") or 0)
gh_mb = float(reqs.get("github_bytes") or 0) / 1e6
secs = float(report.get("seconds") or 0)
mins = secs / 60
creds = report.get("credits") or {}
arts = report.get("articles") or {}
errs = report.get("errors") or []
print(f"chore(data): monthly update for {month} (slice {sl}/12)")
print()
print(f"Wikimedia requests: {wiki:,}; GitHub requests: {gh:,} ({gh_mb:.1f} MB); elapsed: {mins:.1f} min.")
print(f"Credits: {creds.get('new', 0)} new, {creds.get('checked', 0)} checked, {creds.get('moved', 0)} moved, {creds.get('failed', 0)} failed.")
print(f"Articles: {arts.get('new', 0)} new, {arts.get('checked', 0)} checked, {arts.get('changed', 0)} changed, {arts.get('failed', 0)} failed.")
if errs:
    print(f"Errors ({len(errs)}):")
    for e in errs[:5]:
        print(f"- {str(e).replace(chr(10), ' ')[:200]}")
    if len(errs) > 5:
        print(f"- and {len(errs) - 5} more (see report)")
EOF
  )"
  git -C "$masters" commit -m "$msg" -- data
  committed=true
fi

if $push; then
  push_main
fi

if [ "$rc" -eq 3 ]; then
  echo "error: press update finished with source errors (see report / commit)" >&2
  exit 1
fi
