"""CD-026, CD-031, TEST-012 and TEST-019 for a caller of the canonical pipeline.

Two shapes call it: one `pipeline` job calling ``pipeline.yml``, and the
stage workflows (``stages-*.yml``) called as jobs of the repository's own
ci.yml. Either way the pipeline does the work these rules look for in ci.yml.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from evaluator_cog.engine.deterministic import (
    check_canonical_ci_job_names,
    check_cd_031,
    check_coverage_floor,
    check_mypy_in_ci,
)
from evaluator_cog.engine.deterministic._workflows import (
    CANONICAL_PIPELINE_DEFAULTS,
    calls_canonical_pipeline,
    canonical_pipeline_workflow,
)

_SHARED = "mini-app-polis/.github/.github/workflows"
_ON = "name: CI\non:\n  push:\n    branches: [main, dev]\n  pull_request:\njobs:\n"

_PYPROJECT = (
    "[project]\nname = 'x'\n\n[tool.mypy]\npython_version = '3.14'\n\n"
    "[tool.coverage.report]\nfail_under = 80\n"
)


def _pipeline_ci(with_: str = "") -> str:
    """The target shape: one `pipeline` job."""
    return (
        _ON
        + f"  pipeline:\n    uses: {_SHARED}/pipeline.yml@v3\n"
        + "    with:\n      profile: python-service\n"
        + with_
        + "    secrets: inherit\n"
    )


def _stages_ci(test_with: str = "", evaluate_phase: str = "pre-release") -> str:
    """The transitional shape: the stage workflows as jobs of ci.yml."""
    return (
        _ON
        + f"  stages:\n    uses: {_SHARED}/stages-test.yml@v3\n"
        + "    with:\n      profile: python-service\n"
        + test_with
        + f"  build:\n    needs: stages\n    uses: {_SHARED}/stages-build.yml@v3\n"
        + "    with:\n      profile: python-service\n"
        + "  evaluate-pre:\n    needs: build\n"
        + f"    uses: {_SHARED}/stages-evaluate.yml@v3\n"
        + f"    with:\n      phase: {evaluate_phase}\n"
        + "  release:\n    needs: [build, evaluate-pre]\n"
        + f"    uses: {_SHARED}/release.yml@v3\n"
        + f"  deploy:\n    needs: release\n    uses: {_SHARED}/stages-deploy.yml@v3\n"
        + f"  verify:\n    needs: deploy\n    uses: {_SHARED}/stages-verify.yml@v3\n"
        + "  evaluate-post:\n    needs: [release, verify]\n"
        + f"    uses: {_SHARED}/stages-evaluate.yml@v3\n"
        + "    with:\n      phase: post-release\n"
    )


def _repo(tmp_path: Path, ci: str, pyproject: str = _PYPROJECT) -> Path:
    (tmp_path / "pyproject.toml").write_text(pyproject)
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(ci)
    return tmp_path


_SHAPES = pytest.mark.parametrize("shape", [_pipeline_ci, _stages_ci])


# --- the helper ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("uses", "expected"),
    [
        (f"{_SHARED}/pipeline.yml@v3", "pipeline.yml"),
        (f"{_SHARED}/stages-test.yml@v3", "stages-test.yml"),
        ("./.github/workflows/stages-evaluate.yml", "stages-evaluate.yml"),
        (f"{_SHARED}/release.yml@v3", None),
        (f"{_SHARED}/python-test.yml@v3", None),
        ("actions/checkout@v4", None),
        ("", None),
    ],
)
def test_canonical_pipeline_workflow_names_the_called_file(
    uses: str, expected: str | None
) -> None:
    assert canonical_pipeline_workflow(uses) == expected


def test_a_stage_is_run_by_its_workflow_and_by_pipeline_yml() -> None:
    assert calls_canonical_pipeline(f"{_SHARED}/pipeline.yml@v3", "test")
    assert calls_canonical_pipeline(f"{_SHARED}/stages-test.yml@v3", "test")
    assert not calls_canonical_pipeline(f"{_SHARED}/stages-build.yml@v3", "test")


# --- CD-026 -------------------------------------------------------------------


@_SHAPES
def test_cd_026_accepts_the_canonical_pipelines_jobs(tmp_path: Path, shape) -> None:
    assert check_canonical_ci_job_names(_repo(tmp_path, shape())) == []


def test_cd_026_still_flags_an_inline_job_beside_the_stages(tmp_path: Path) -> None:
    ci = (
        _stages_ci()
        + "  lint:\n    runs-on: ubuntu-latest\n    steps:\n      - run: x\n"
    )
    findings = check_canonical_ci_job_names(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["CD-026"]
    assert "`lint`" in findings[0]["finding"]


def test_cd_026_flags_a_non_pipeline_shared_workflow_job(tmp_path: Path) -> None:
    ci = _ON + f"  checks:\n    uses: {_SHARED}/python-test.yml@v3\n"
    findings = check_canonical_ci_job_names(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["CD-026"]


# --- CD-031 -------------------------------------------------------------------


@_SHAPES
def test_cd_031_accepts_the_pipelines_evaluation_stage(tmp_path: Path, shape) -> None:
    assert check_cd_031(_repo(tmp_path, shape())) == []


def test_cd_031_needs_the_pre_release_evaluation(tmp_path: Path) -> None:
    # evaluate-post alone skips a push that cuts no release.
    ci = _stages_ci(evaluate_phase="post-release")
    findings = check_cd_031(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["CD-031"]


def test_cd_031_needs_a_push_trigger(tmp_path: Path) -> None:
    ci = _pipeline_ci().replace("  push:\n    branches: [main, dev]\n", "")
    findings = check_cd_031(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["CD-031"]


# --- TEST-012 -----------------------------------------------------------------


@_SHAPES
def test_012_the_default_typecheck_runs_mypy(tmp_path: Path, shape) -> None:
    assert "mypy" in CANONICAL_PIPELINE_DEFAULTS["typecheck"]
    assert check_mypy_in_ci(_repo(tmp_path, shape())) == []


@_SHAPES
def test_012_an_empty_typecheck_runs_nothing(tmp_path: Path, shape) -> None:
    ci = shape('      typecheck: ""\n')
    findings = check_mypy_in_ci(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["TEST-012"]
    assert "not run in CI" in findings[0]["finding"]


def test_012_a_stage_that_does_not_lint_runs_nothing(tmp_path: Path) -> None:
    ci = _ON + f"  build:\n    uses: {_SHARED}/stages-build.yml@v3\n"
    findings = check_mypy_in_ci(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["TEST-012"]


# --- TEST-019 -----------------------------------------------------------------


@_SHAPES
def test_019_the_default_unit_args_measure_coverage(tmp_path: Path, shape) -> None:
    assert "--cov" in CANONICAL_PIPELINE_DEFAULTS["unit-pytest-args"]
    assert check_coverage_floor(_repo(tmp_path, shape())) == []


@_SHAPES
def test_019_unit_args_with_cov_measure_coverage(tmp_path: Path, shape) -> None:
    ci = shape('      unit-pytest-args: "--cov=src/x -q"\n')
    assert check_coverage_floor(_repo(tmp_path, ci)) == []


@_SHAPES
def test_019_unit_args_without_cov_do_not(tmp_path: Path, shape) -> None:
    ci = shape('      unit-pytest-args: "-q"\n')
    findings = check_coverage_floor(_repo(tmp_path, ci))
    assert [f["rule_id"] for f in findings] == ["TEST-019"]
    assert "not measured" in findings[0]["finding"]


def test_019_a_node_repos_pipeline_call_is_not_pytest_coverage(
    tmp_path: Path,
) -> None:
    (tmp_path / "package.json").write_text('{"scripts": {"test": "vitest"}}')
    (tmp_path / "vitest.config.ts").write_text("thresholds: {}")
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(_pipeline_ci().replace("python-service", "astro-site"))
    findings = check_coverage_floor(tmp_path)
    assert [f["rule_id"] for f in findings] == ["TEST-019"]
