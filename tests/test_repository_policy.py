import re
import tomllib
from pathlib import Path


ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
DISTRIBUTION_SCRIPT = ROOT / ".github" / "build_distributions.sh"


def workflow_text(name):
    return (WORKFLOWS / name).read_text()


def test_project_uses_locked_dependency_groups_and_compas_3():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    compas = next(package for package in lock["package"] if package["name"] == "compas")
    assert "optional-dependencies" not in project["project"]
    assert set(project["dependency-groups"]) == {"dev", "docs"}
    assert "compas>=3,<4" in project["project"]["dependencies"]
    assert "compas" not in project["tool"].get("uv", {}).get("sources", {})
    assert compas["source"] == {"registry": "https://pypi.org/simple"}
    assert re.fullmatch(r"3\.\d+\.\d+", compas["version"])
    assert project["tool"]["pyright"]["include"] == ["src/compas_viewer", "docs/examples"]
    assert "black" not in project["tool"]


def test_workflows_use_release_tags_and_target_main():
    for workflow in WORKFLOWS.glob("*.yml"):
        config = workflow.read_text()
        assert "c3-upgrade" not in config
        for action, revision in re.findall(r"uses:\s+([^@\s]+)@([^\s]+)", config):
            assert re.fullmatch(r"v\d+(?:\.\d+\.\d+)?", revision), f"{workflow.name}: {action}@{revision}"
            if action.startswith("compas-dev/compas-actions/"):
                assert revision == "v2", f"{workflow.name}: {action}@{revision}"


def test_quality_workflow_keeps_headless_graphics_provisioning_visible():
    workflow = workflow_text("build.yml")
    assert "QT_QPA_PLATFORM: offscreen" in workflow
    assert "apt-get install --yes libegl1 python3-opengl" in workflow
    assert "uv run --no-sync ruff check ." in workflow
    assert "uv run --no-sync ruff format --check ." in workflow
    assert "uv run --no-sync pyright" in workflow
    assert "uv run --no-sync pytest" in workflow
    assert "docs-only" not in workflow
    assert "ruff check --fix" not in workflow
    assert "remove-future" not in workflow
    assert "compas-actions/setup-python@v2" in workflow


def test_authoritative_examples_have_declared_categories_and_no_temp_archive():
    examples = (ROOT / "docs" / "examples.md").read_text()
    assert "static-only interactive" in examples
    assert "static-and-smoke" in examples
    assert "static-plus-optional-runtime" in examples
    assert not (ROOT / "docs" / "examples" / "__temp").exists()


def test_documentation_and_release_workflows_are_strict_and_build_once():
    docs = workflow_text("docs.yml")
    release = workflow_text("release.yml")
    assert "QT_QPA_PLATFORM: offscreen" in docs
    assert "strict: true" in docs
    assert release.count("bash .github/build_distributions.sh") == 1
    assert "needs: [detect, docs-build, prepare]" in release
    assert "needs: [detect, publish]" in release
    assert "pypa/gh-action-pypi-publish@v" in release
    assert "id-token: write" in release


def test_artifact_workflows_verify_graphics_free_plugin_discovery():
    for name in ["build.yml", "release.yml"]:
        assert "bash .github/build_distributions.sh" in workflow_text(name)
    script = DISTRIBUTION_SCRIPT.read_text()
    verifier = '"$workspace/.github/verify_plugin_discovery.py"'
    assert script.index(verifier) < script.index('"$artifact" pyright')
    assert '"$python" -m pyright' in script
    assert "tests/installed_typing_consumer.py" in script


def test_build_checks_and_uploads_both_exact_distributions():
    workflow = workflow_text("build.yml")
    script = DISTRIBUTION_SCRIPT.read_text()
    assert "github.event.pull_request.head.sha || github.sha" in workflow
    assert 'test "$(git rev-parse HEAD)" = "${VIEWER_REVISION}"' in workflow
    assert 'for artifact in "$dist_dir"/*.whl "$dist_dir"/*.tar.gz; do' in script
    assert 'uv pip install --python "$python" --no-deps --no-cache "$artifact"' in script
    assert "sha256sum -- *.whl *.tar.gz > SHA256SUMS" in workflow
    assert "name: viewer-python-distributions" in workflow


def test_invoke_tasks_are_thin_uv_aliases():
    tasks = (ROOT / "tasks.py").read_text()
    assert "compas_invocations" not in tasks
    for command in [
        "uv run ruff check .",
        "uv run ruff format --check .",
        "uv run pyright",
        "uv run pytest",
        "uv run mkdocs build --strict",
    ]:
        assert command in tasks
