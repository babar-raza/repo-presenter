#!/usr/bin/env bash
# Local GitHub -> GitLab mirror, for when GitLab is reachable only over this PC's VPN.
# Same semantics as .github/workflows/gitlab-mirror.yml: fetch a fresh GitHub snapshot into a
# scratch bare repo, push it atomically (--prune) to GitLab, verify exact ref equality.
# Default is a DRY RUN (nothing on GitLab changes). Pass --push to replace GitLab's managed refs.
# Never uses the working tree: untracked/local-only work is excluded by construction.
set -euo pipefail

mode=dry
[[ "${1:-}" == "--push" ]] && mode=push

GITHUB_URL=https://github.com/babar-raza/repo-presenter.git
GITLAB_URL=https://gitlab.recruitize.ai/sialkot/cantt-smallize/repository-presenter.git
REFSPECS=('+refs/heads/*:refs/heads/*' '+refs/tags/*:refs/tags/*' '+refs/repository-presenter-state/*:refs/repository-presenter-state/*')

if [[ -z "${GITLAB_TOKEN:-}" ]]; then
  echo "GITLAB_TOKEN is not set (needs write_repository)." >&2
  exit 1
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
export GIT_TERMINAL_PROMPT=0

# GitLab credentials come from the token via askpass; GitHub keeps using the local credential manager.
cat > "$scratch/askpass" <<'ASKPASS'
#!/usr/bin/env bash
case "$1" in
  *Username*gitlab.recruitize.ai*) printf '%s\n' oauth2 ;;
  *Password*gitlab.recruitize.ai*) printf '%s\n' "$GITLAB_TOKEN" ;;
  *) exit 1 ;;
esac
ASKPASS
chmod 700 "$scratch/askpass"

git init -q --bare "$scratch/repo.git"
cd "$scratch/repo.git"
git remote add github "$GITHUB_URL"
git remote add gitlab "$GITLAB_URL"

echo "== fetching GitHub snapshot"
git fetch -q --no-tags github "${REFSPECS[@]}"
git show-ref --verify --quiet refs/heads/main
git for-each-ref --format='%(objectname)%09%(refname)' refs/heads/ refs/tags/ refs/repository-presenter-state/ \
  | LC_ALL=C sort > "$scratch/expected"
echo "GitHub refs: $(wc -l < "$scratch/expected")"

gitlab() { GIT_ASKPASS="$scratch/askpass" git -c credential.helper= "$@"; }

echo "== GitLab refs before"
gitlab ls-remote --refs gitlab 'refs/heads/*' 'refs/tags/*' 'refs/repository-presenter-state/*' \
  | awk '{print $1"\t"$2}' | LC_ALL=C sort > "$scratch/before"
echo "GitLab refs: $(wc -l < "$scratch/before")"
echo "-- ref differences (< GitLab now, > GitHub snapshot):"
diff "$scratch/before" "$scratch/expected" | grep -E '^[<>]' | sed 's/\t/  /' | head -60 || true
echo "-- $(LC_ALL=C comm -13 "$scratch/before" "$scratch/expected" | wc -l) refs to create/update, $(LC_ALL=C comm -23 <(cut -f2 "$scratch/before" | LC_ALL=C sort) <(cut -f2 "$scratch/expected" | LC_ALL=C sort) | wc -l) to delete"

if [[ "$mode" == dry ]]; then
  echo "== DRY RUN push (no change)"
  gitlab push --dry-run --atomic --prune gitlab "${REFSPECS[@]}"
  echo "Dry run complete. Re-run with --push to apply."
  exit 0
fi

echo "== PUSH"
gitlab push --atomic --prune gitlab "${REFSPECS[@]}"
gitlab ls-remote --refs gitlab 'refs/heads/*' 'refs/tags/*' 'refs/repository-presenter-state/*' \
  | awk '{print $1"\t"$2}' | LC_ALL=C sort > "$scratch/actual"
diff -u "$scratch/expected" "$scratch/actual"
echo "Verified $(wc -l < "$scratch/expected") mirrored refs against the GitHub snapshot."
