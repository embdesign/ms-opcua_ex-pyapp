"""The packaging contract: one spec, launcher and smoke test per bundle.

These are text-level checks of ``packaging/`` and ``.github/``. They cannot
build a bundle (PyInstaller is not a dependency of this suite), but they fail
when a spec and its entry point, the pinned PyInstaller version, the smoke
tests or the release version guard drift apart.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

from opcua_workbench.exporters import load_snapshot_file

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGING = REPO_ROOT / "packaging"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
ACTIONS = REPO_ROOT / ".github" / "actions"

# The console script `opcua-workbench` is `opcua_workbench.app:main`, which imports
# the GUI inside `main`; the frozen launcher imports the GUI entry point directly.
GUI_LAUNCHER_MODULE = "opcua_workbench.gui.app"
GUI_BUNDLE = "opcua-workbench"
PYINSTALLER_PIN = "6.22.3"
SAMPLES = ("examples/demo-address-space.json", "examples/demo-nodeset2.xml")


def _pyproject() -> dict[str, Any]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


def _specs() -> dict[str, str]:
    specs = {path.stem: path.read_text(encoding="utf-8") for path in sorted(PACKAGING.glob("*.spec"))}
    assert specs, "packaging/ holds at least one .spec"
    return specs


def _launcher(spec_text: str) -> Path:
    match = re.search(r'"launchers"\s*/\s*"([^"]+)"', spec_text)
    assert match, "a spec must name its launcher script"
    return PACKAGING / "launchers" / match.group(1)


def test_every_bundle_has_a_spec_a_launcher_and_a_registered_entry_point() -> None:
    scripts = _pyproject()["project"]["scripts"]
    for name, text in _specs().items():
        assert name in scripts, f"{name} is not a registered entry point in pyproject.toml"
        launcher = _launcher(text)
        assert launcher.is_file(), launcher
        module = re.search(r"from (opcua_workbench[\w.]*) import main", launcher.read_text("utf-8"))
        assert module, f"{launcher.name} must import a main()"
        source = REPO_ROOT / "src" / (module.group(1).replace(".", "/") + ".py")
        assert source.is_file(), f"{launcher.name} imports a module that does not exist: {source}"
        target = scripts[name].split(":")[0]
        assert module.group(1) in (target, GUI_LAUNCHER_MODULE)


def test_every_spec_embeds_the_version_metadata_and_asyncua() -> None:
    for name, text in _specs().items():
        assert 'copy_metadata("opcua-workbench")' in text, f"{name} must embed the distribution metadata"
        assert 'collect_submodules("asyncua")' in text, f"{name} must collect asyncua wholesale"


def test_the_console_bundles_exclude_qt_and_the_gui_bundle_is_windowed() -> None:
    for name, text in _specs().items():
        if name == GUI_BUNDLE:
            assert "console=False" in text
            assert "EXCLUDES = [\n    \"tkinter\",\n    \"PySide6.QtWebEngineCore\"" in text
        else:
            assert "console=True" in text
            assert 'EXCLUDES = ["tkinter", "PySide6"]' in text, f"{name} must stay Qt-free"


def test_the_build_action_builds_every_spec_with_a_pinned_pyinstaller() -> None:
    action = (ACTIONS / "build-bundles" / "action.yml").read_text(encoding="utf-8")
    assert "for spec in packaging/*.spec" in action
    assert f'default: "{PYINSTALLER_PIN}"' in action
    assert 'uv run --with "pyinstaller==${PYINSTALLER_VERSION}" pyinstaller' in action
    assert "uv sync --locked" in action
    assert "./.github/actions/install-qt-runtime" in action


def test_the_smoke_action_covers_every_bundle_and_the_committed_samples() -> None:
    smoke = (ACTIONS / "smoke-bundles" / "action.yml").read_text(encoding="utf-8")
    for name in _specs():
        assert f"dist/pyinstaller/{name}/{name}" in smoke, f"{name} has no bundle smoke test"
    for sample in SAMPLES:
        assert sample in smoke, f"{sample} is not part of the offline comparison smoke test"
        assert (REPO_ROOT / sample).is_file(), f"{sample} is missing"
    assert "--self-check" in smoke
    assert "pyproject.toml" in smoke, "the smoke test must compare the reported version"


def test_both_workflows_build_smoke_test_and_pin_both_platforms() -> None:
    for name in ("package.yml", "release.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert "./.github/actions/build-bundles" in text
        assert "./.github/actions/smoke-bundles" in text
        assert "runs-on: ubuntu-22.04" in text, f"{name} must pin the glibc 2.35 floor"
        assert "runs-on: windows-latest" in text
        assert "actions/upload-artifact" in text
    package = (WORKFLOWS / "package.yml").read_text(encoding="utf-8")
    assert "if-no-files-found: error" in package


def test_the_release_guard_refuses_a_tag_that_is_not_the_project_version() -> None:
    release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    version = _pyproject()["project"]["version"]
    assert version, "pyproject.toml carries a version"
    assert 'tag="${GITHUB_REF_NAME#v}"' in release
    assert """sed -n 's/^version = "\\(.*\\)"/\\1/p' pyproject.toml""" in release
    assert 'if [ "$tag" != "$version" ]' in release
    assert "does not match the project version" in release
    assert "needs: build" in release
    assert "fail_on_unmatched_files: true" in release
    # The same sed expression reads the pinned version out of pyproject.toml.
    match = re.search(r'^version = "(.*)"$', (REPO_ROOT / "pyproject.toml").read_text("utf-8"), re.M)
    assert match is not None and match.group(1) == version


def test_the_committed_samples_load_offline() -> None:
    json_space = load_snapshot_file(REPO_ROOT / SAMPLES[0])
    assert json_space.node_count > 0
    assert json_space.complete, "the JSON sample is the observation the generator wrote"
    assert json_space.endpoint_url == "opc.tcp://127.0.0.1:4840"
    # A NodeSet2 document carries no download summary, so a file side is never
    # complete: the load reports it as partial rather than as an inventory.
    xml_space = load_snapshot_file(REPO_ROOT / SAMPLES[1])
    assert xml_space.node_count > 0
    assert not xml_space.complete


def test_the_example_generator_is_documented() -> None:
    script = REPO_ROOT / "scripts" / "generate_example_snapshot.py"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert "start_demo_server" in text and "write_nodeset2" in text
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "scripts/generate_example_snapshot.py" in readme
