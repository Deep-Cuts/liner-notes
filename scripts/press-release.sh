#!/usr/bin/env bash
# Press a pressing from masters and attach it to a release of Deep-Cuts/pressings
# (docs/design/masters.md section 5). Run on the desktop from a liner-notes checkout:
#
#   scripts/press-release.sh [--tag YYYY-MM[.N]] [--publish] [--keep-frames] [MASTERS]
#
# MASTERS is the masters checkout (default ~/Sites/masters); it must be clean and at origin/main,
# so a pressing is always made from a pushed commit. The pressing is packed with `press pack`
# (which refuses a tree `press check-masters` finds anything wrong in), read back with
# `press check`, and attached to a draft release: nothing is public until --publish.
#
# --publish makes the release public and the latest, tags the released masters commit as
# pressing/<tag> and pushes that tag to origin, then deletes the frames tars of every older
# release, so a frame taken down is gone from GitHub once the next release is out (--keep-frames
# skips that). If a draft is published later with `gh release edit`, tag and push masters by hand:
#   git -C "$masters" tag -a "pressing/$tag" -m "Pressing $tag published on $REPO" <commit>
#   git -C "$masters" push origin "refs/tags/pressing/$tag"
# The release, and the tag GitHub makes for it, are the owner's: gh runs as whoever
# is signed in here, never a bot.
set -euo pipefail

REPO=Deep-Cuts/pressings
masters="$HOME/Sites/masters"
tag=""
publish=false
prune=true
while [ $# -gt 0 ]; do
  case "$1" in
    --tag) tag="$2"; shift 2 ;;
    --publish) publish=true; shift ;;
    --keep-frames) prune=false; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    -*) echo "error: unknown option $1" >&2; exit 2 ;;
    *) masters="$1"; shift ;;
  esac
done

here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"

git -C "$masters" fetch -q origin main --tags
if [ -n "$(git -C "$masters" status --porcelain)" ] || \
   [ "$(git -C "$masters" rev-parse HEAD)" != "$(git -C "$masters" rev-parse origin/main)" ]; then
  echo "error: $masters is not clean at origin/main: commit and push it first" >&2
  exit 1
fi
commit="$(git -C "$masters" rev-parse --short HEAD)"

taken="$(gh release list --repo "$REPO" --limit 1000 --json tagName --jq '.[].tagName')"
if [ -n "$tag" ]; then
  if ! [[ "$tag" =~ ^[0-9]{4}-[0-9]{2}(\.[0-9]+)?$ ]]; then
    echo "error: a pressing's tag is YYYY-MM or YYYY-MM.N, not $tag" >&2
    exit 2
  fi
  if grep -qxF "$tag" <<<"$taken"; then
    echo "error: $REPO has a release (or a draft) tagged $tag already" >&2
    exit 1
  fi
else
  tag="$(date -u +%Y-%m)"
  n=0
  while grep -qxF "$tag" <<<"$taken"; do
    n=$((n + 1))
    tag="$(date -u +%Y-%m).$n"
  done
fi

if $publish && git -C "$masters" rev-parse -q --verify "refs/tags/pressing/$tag" >/dev/null; then
  echo "error: $masters already has tag pressing/$tag" >&2
  exit 1
fi

out="$(mktemp -d "/tmp/pressing-$tag.XXXXXX")"
trap 'rm -rf "$out"' EXIT
python3 -m linernotes press pack "$masters" "$out/pressing" --tag "$tag"
if [ -n "$(git -C "$masters" status --porcelain)" ] || [ "$(git -C "$masters" rev-parse --short HEAD)" != "$commit" ]; then
  echo "error: $masters moved while it was packed: run this again" >&2
  exit 1
fi
python3 -m linernotes press check "$out/pressing" >"$out/check.txt"
python3 - "$out/pressing/index.json" "$out/notes.md" "$commit" <<'EOF'
import json, sys
index = json.load(open(sys.argv[1]))
files = index["files"]
if not any(f.get("system") for f in files):
    sys.exit("error: the pressing carries no system: nothing to release")
rows = {}
for f in files:
    for t, n in (f.get("rows") or {}).items():
        rows[t] = rows.get(t, 0) + n
lines = [f"Pressing {index['tag']}, packed from masters {sys.argv[3]}.", "",
         f"{len(files)} files, {sum(f['bytes'] for f in files) / 1e6:.1f} MB: "
         + ", ".join(f"{n:,} {t}" for t, n in sorted(rows.items())) + ".", ""]
if index.get("withdrawn"):
    lines += [f"{len(index['withdrawn'])} rows are left out on request; index.json lists them.", ""]
lines += ["CREDITS.md names every source and its licence; TAKEDOWN.md says how to have something taken out."]
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
EOF

gh release create "$tag" "$out"/pressing/* --repo "$REPO" --draft --title "Pressing $tag" --notes-file "$out/notes.md"
echo "drafted $tag on $REPO from masters $commit" >&2

if $publish; then
  gh release edit "$tag" --repo "$REPO" --draft=false --latest
  echo "published $tag" >&2
  mtag="pressing/$tag"
  git -C "$masters" tag -a "$mtag" -m "Pressing $tag published on $REPO" "$commit"
  git -C "$masters" push origin "refs/tags/$mtag"
  echo "tagged $masters $mtag ($commit)" >&2
  if $prune; then
    for old in $(gh release list --repo "$REPO" --limit 1000 --json tagName,isDraft --jq '.[] | select(.isDraft | not) | .tagName'); do
      [ "$old" = "$tag" ] && continue
      for asset in $(gh release view "$old" --repo "$REPO" --json assets --jq '.assets[].name' | grep '\.frames\.tar$' || true); do
        gh release delete-asset "$old" "$asset" --repo "$REPO" --yes
        echo "deleted $old/$asset" >&2
      done
    done
  fi
fi
