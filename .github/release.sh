#!/usr/bin/env bash
# Called from a serialized main workflow with all tags fetched.
set -euo pipefail

manifest=custom_components/dococd_assistant/manifest.json
source_commit=$(git rev-parse HEAD)
tags=$(git tag --list 'v1.*' --sort=-version:refname)
latest_source=""
next_minor=0
tag=""

# Each release commit has the tested main commit as its only parent.
# Reuse its tag if publishing was interrupted after the push.
while read -r candidate; do
  [[ $candidate =~ ^v1\.(0|[1-9][0-9]*)$ ]] || continue
  minor=${BASH_REMATCH[1]}
  if (( minor >= next_minor )); then
    next_minor=$((minor + 1))
  fi
  parent=$(git show -s --format=%P "$candidate^{commit}")
  if [[ -z $latest_source ]]; then
    latest_source=$parent
  fi
  if [[ $parent == "$source_commit" ]]; then
    tag=$candidate
    break
  fi
done <<< "$tags"

# A previously failed run can be retried after a newer merge has shipped.
if [[ -n $latest_source ]] && ! git merge-base --is-ancestor "$latest_source" "$source_commit"; then
  echo "Skipping a superseded release."
  exit 0
fi

if [[ -z $tag ]]; then
  tag="v1.$next_minor"
  # Only the tagged snapshot needs the release version. A push to main here
  # would create a second workflow and could overwrite a newer merge.
  git switch --detach "$source_commit"
  jq --arg version "${tag#v}" '.version = $version' "$manifest" > "$manifest.tmp"
  mv "$manifest.tmp" "$manifest"
  git add "$manifest"
  git -c user.name='github-actions[bot]' \
      -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
      commit --allow-empty -m "Release $tag"
  git tag "$tag"
  git push origin "refs/tags/$tag"
fi

if gh release view "$tag" >/dev/null 2>&1; then
  echo "$tag already exists"
  exit 0
fi

gh release create "$tag" --verify-tag --title "$tag" --generate-notes
