#!/usr/bin/env bash
set -euo pipefail

# Build the checked-out commit after synchronizing the locked dev environment.
workspace=$PWD
mkdir -p "$1"
dist_dir=$(cd "$1" && pwd)
scratch=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/viewer-distributions.XXXXXX")
trap 'rm -rf "$scratch"' EXIT

mkdir "$scratch/source"
git archive HEAD | tar -xf - -C "$scratch/source"
uv build --out-dir "$dist_dir" "$scratch/source"
uv run --no-sync python .github/verify_distributions.py "$dist_dir"

constraints="$scratch/constraints.txt"
uv export --locked --group dev --no-emit-project --no-hashes --output-file "$constraints" > /dev/null
cd "$scratch"

for artifact in "$dist_dir"/*.whl "$dist_dir"/*.tar.gz; do
  echo "Checking $(basename "$artifact")"
  env_dir="$scratch/install-$(basename "$artifact")"
  uv venv --python "$workspace/.venv/bin/python" "$env_dir"
  python="$env_dir/bin/python"

  # Verify discovery before installing the Viewer graphics dependencies.
  uv pip install --python "$python" --constraint "$constraints" compas
  uv pip install --python "$python" --no-deps --no-cache "$artifact"
  "$python" "$workspace/.github/verify_plugin_discovery.py"

  uv pip install --python "$python" --constraint "$constraints" "$artifact" pyright
  uv pip check --python "$python"
  "$python" -c "from compas_viewer import ANIMATION_PRESETS, AnimationPreset, CommandRegistry, Viewer, ViewerState"
  "$python" -m pyright --pythonpath "$python" "$workspace/tests/installed_typing_consumer.py"
done
