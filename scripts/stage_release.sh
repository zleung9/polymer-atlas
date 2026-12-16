#!/usr/bin/env bash
# Build an isolated release candidate on CPU75. Never touch the public application.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
if [[ -n "$(git status --porcelain --untracked-files=normal)" ]]; then
  printf 'Commit the release changes before staging.\n' >&2
  exit 1
fi
release=$(git rev-parse --short HEAD)
[[ $release =~ ^[a-f0-9]{7,40}$ ]]
host=${ATLAS_DEPLOY_HOST:-cpu75}
ssh_options=(-o BatchMode=yes -o UpdateHostKeys=no -o ServerAliveInterval=25)
npm --prefix frontend run format:check
npm --prefix frontend run build
backend/.venv/bin/python -m pytest -q tests --tb=short
# A new build context prevents old browser bundles and unrelated files from entering the image.
tar_flags=()
if [[ $(uname) == Darwin ]]; then export COPYFILE_DISABLE=1; tar_flags+=(--no-xattrs); fi
tar "${tar_flags[@]}" -czf - backend/*.py scripts/index_entities.py deploy/*-index.json deploy/Dockerfile.upgrade \
    sdk/polymer_atlas/*.py -C frontend dist | ssh "${ssh_options[@]}" "$host" "
  set -eu
  cd ~/polymer-atlas-v2
  context=build-$release
  mkdir -p \"\$context\"
  test ! -L \"\$context\"
  cp -n pyarrow-25.0.1-cp312-cp312-manylinux_2_28_aarch64.whl \"\$context/\"
  cd \"\$context\"
  printf '%s  %s\\n' 4340f0ba6c1d2e13f21658de1d7c662ca2545018568d0030a1e9afca159d87e3 pyarrow-25.0.1-cp312-cp312-manylinux_2_28_aarch64.whl | sha256sum -c -
  tar -xzf -
  test \"\$(docker image inspect polymer-atlas:1.0 --format '{{.Id}}')\" = sha256:af721f3ab1a7de310f109255b9b71d84d72fbf4a6a17a82ff85c05a611a0e702
  docker build -q -t polymer-atlas:$release -f deploy/Dockerfile.upgrade .
  cd ../stage
  PORT=18805 BIND_ADDRESS=127.0.0.1 ATLAS_IMAGE=polymer-atlas:$release docker compose -p atlas-stage up -d --wait app
  curl -fsS --max-time 10 http://127.0.0.1:18805/api/health
"
ssh "${ssh_options[@]}" "$host" 'docker exec -i atlas-stage-app-1 python -' < scripts/verify_v2_stage.py
printf '\nValidated staging image polymer-atlas:%s\n' "$release"
