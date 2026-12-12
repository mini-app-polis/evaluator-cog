"""Smoke tests for the deterministic conformance engine."""

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from evaluator_cog.engine.deterministic import (
    Finding,
    _deduplicate_same_repo_findings,
    _type_to_dod,
    check_astro_framework,
    check_canonical_ci_job_names,
    check_changelog,
    check_ci,
    check_common_python_utils_dep,
    check_dedup_handling_present,
    check_env_example,
    check_env_example_settings_parity,
    check_eval_003,
    check_eval_007,
    check_healthchecks_integration,
    check_mypy_in_ci,
    check_naming_conventions,
    check_no_hardcoded_secrets,
    check_no_hardcoded_urls,
    check_no_manual_changelog,
    check_no_print_statements,
    check_no_retired_trigger_patterns,
    check_no_setup_py,
    check_pnpm_lockfile,
    check_pre_commit,
    check_pyproject,
    check_pytest_config,
    check_react_hook_form_zod,
    check_readme,
    check_readme_running_locally,
    check_release_commit_message,
    check_release_gated_on_security,
    check_releaserc,
    check_releaserc_assets,
    check_respx_for_http_mocking,
    check_settings_field_consistency,
    check_shadcn,
    check_shared_library_used,
    check_split_package_identity,
    check_src_layout,
    check_structured_logging,
    check_tailwind,
    check_version_source,
    check_vite_react_ts,
    run_all_checks,
)
from evaluator_cog.engine.deterministic.runner import capped_severity
from evaluator_cog.engine.evaluator_config import EvaluatorConfig

_TEST_RULE_CATALOG: dict[str, dict] = {
    "DOC-001": {"applies_to": ["all"], "modifies": [], "status": "requirement"},
    "CD-009": {
        "applies_to": ["pipeline-cog", "trigger-cog", "api-service", "react-app"],
        "modifies": [],
        "status": "requirement",
    },
    "CD-002": {
        "applies_to": ["pipeline-cog", "trigger-cog", "api-service", "react-app"],
        "modifies": [],
        "status": "requirement",
    },
    "CD-015": {
        "applies_to": ["pipeline-cog", "trigger-cog"],
        "modifies": [],
        "status": "requirement",
    },
    "TEST-001": {
        "applies_to": ["pipeline-cog", "api-service"],
        "modifies": [],
        "status": "requirement",
    },
    "PY-006": {
        "applies_to": ["pipeline-cog", "api-service", "shared-library"],
        "modifies": [],
        "status": "requirement",
    },
    "PIPE-008": {
        "applies_to": ["pipeline-cog"],
        "modifies": [],
        "status": "requirement",
    },
    "PIPE-009": {
        "applies_to": ["pipeline-cog"],
        "modifies": [],
        "status": "requirement",
    },
    "PIPE-011": {
        "applies_to": ["pipeline-cog"],
        "modifies": [],
        "status": "requirement",
    },
}

_TEST_CATALOG_SCHEMA: dict = {
    "traits": {
        "logger-primitive": {
            "description": "is the logger",
            "exempts": ["CD-009"],
            "downgrades": [],
        },
        "pipeline-cog-evaluator": {
            "description": "self evaluator",
            "exempts": ["PIPE-011"],
            "downgrades": [],
        },
    }
}


def _attach_catalog(cfg: EvaluatorConfig) -> EvaluatorConfig:
    cfg.rule_catalog = _TEST_RULE_CATALOG
    cfg.catalog_schema = _TEST_CATALOG_SCHEMA
    return cfg


def _make_repo(files: dict[str, str], name: str | None = None) -> Path:
    """Create a temporary repo directory with the given files.

    `name` sets the directory's own name. Checks that derive the expected
    repo name from the directory — PY-011 does — need it; everything else
    can leave it unset and get the random tempdir name.
    """
    tmp = Path(tempfile.mkdtemp())
    if name is not None:
        tmp = tmp / name
        tmp.mkdir()
    for rel_path, content in files.items():
        full = tmp / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content)
    return tmp


def test_check_readme_missing() -> None:
    repo = _make_repo({})
    findings = check_readme(repo)
    assert any(f["rule_id"] == "DOC-001" for f in findings)


def test_check_readme_present() -> None:
    repo = _make_repo({"README.md": "# My Repo\nSome content."})
    findings = check_readme(repo)
    assert findings == []


def test_check_changelog_missing() -> None:
    repo = _make_repo({})
    findings = check_changelog(repo)
    assert any(f["rule_id"] == "DOC-003" for f in findings)


def test_check_src_layout_missing() -> None:
    repo = _make_repo({"mypackage/__init__.py": ""})
    findings = check_src_layout(repo)
    assert any(f["rule_id"] == "PY-005" for f in findings)


def test_check_src_layout_present() -> None:
    repo = _make_repo({"src/mypackage/__init__.py": ""})
    findings = check_src_layout(repo)
    assert findings == []


def test_check_common_python_utils_dep_missing() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "my-cog"\n',
            "uv.lock": "",
        }
    )
    findings = check_common_python_utils_dep(repo)
    assert any(f["rule_id"] == "PY-006" for f in findings)


def test_py017_passes_on_a_file_sourced_version() -> None:
    """PY-017: the shape all eight Python repos moved to on 2026-09-06."""
    repo = _make_repo(
        {
            "pyproject.toml": (
                '[project]\nname = "x"\ndynamic = ["version"]\n\n'
                '[tool.hatch.version]\npath = "src/x/_version.py"\n'
            ),
            "src/x/_version.py": '__version__ = "1.2.3"\n',
            ".releaserc.json": (
                '{"plugins": [["@semantic-release/exec", {"prepareCmd": '
                '"printf ... > src/x/_version.py"}], ["@semantic-release/git", '
                '{"assets": ["CHANGELOG.md", "src/x/_version.py"]}]]}'
            ),
        }
    )
    assert check_version_source(repo) == []


def test_py017_flags_a_lockfile_in_the_release_commit() -> None:
    """The assets list is the condition that actually causes the conflicts.

    Everything else can be correct while the release still commits uv.lock,
    so this must be reported on its own.
    """
    repo = _make_repo(
        {
            "pyproject.toml": (
                '[project]\nname = "x"\ndynamic = ["version"]\n\n'
                '[tool.hatch.version]\npath = "src/x/_version.py"\n'
            ),
            "src/x/_version.py": '__version__ = "1.2.3"\n',
            ".releaserc.json": (
                '{"plugins": [["@semantic-release/git", {"assets": '
                '["CHANGELOG.md", "uv.lock", "src/x/_version.py"]}]]}'
            ),
        }
    )
    findings = check_version_source(repo)
    assert len(findings) == 1, findings
    assert "uv.lock" in str(findings[0])


def test_py017_ignores_a_repo_that_does_not_release() -> None:
    """No .releaserc.json means no release commit to keep clean."""
    repo = _make_repo({"pyproject.toml": '[project]\nname = "x"\nversion = "1.0.0"\n'})
    assert check_version_source(repo) == []


def test_py011_documented_split_identity_is_not_flagged() -> None:
    """PY-011's split-identity carve-out: DOC-009 passing suppresses the split.

    identity's shape — distribution miniapppolis-identity, import package
    identity, repo identity. The convention is judged on the import package,
    which matches the repo, so nothing is flagged.
    """
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "miniapppolis-identity"\n',
            "src/identity/__init__.py": (
                '"""Install name: miniapppolis-identity. Import name: identity."""\n'
            ),
            "README.md": (
                "# identity\n\nInstall `miniapppolis-identity`, import `identity`.\n"
            ),
        },
        name="identity",
    )
    assert check_split_package_identity(repo) == []
    assert check_naming_conventions(repo) == []


def test_py011_undocumented_split_identity_is_still_flagged() -> None:
    """The carve-out is conditional. Without DOC-009, both halves still fire."""
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "miniapppolis-identity"\n',
            "src/identity/__init__.py": '"""No mention of either name."""\n',
            "README.md": "# identity\n",
        },
        name="identity",
    )
    assert check_split_package_identity(repo) != []
    findings = check_naming_conventions(repo)
    assert len(findings) == 2, findings


def test_py011_documented_split_still_flags_an_import_package_mismatch() -> None:
    """common-python-utils' shape: documented, but the import package still
    does not match the repo. That is a real deferral, not a carve-out case."""
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "miniapppolis-common-utils"\n',
            "src/mini_app_polis/__init__.py": (
                '"""Install name: miniapppolis-common-utils. '
                'Import name: mini_app_polis."""\n'
            ),
            "README.md": (
                "# common-python-utils\n\nInstall `miniapppolis-common-utils`, "
                "import `mini_app_polis`.\n"
            ),
        },
        name="common-python-utils",
    )
    assert check_split_package_identity(repo) == []
    findings = check_naming_conventions(repo)
    assert len(findings) == 1, findings


def test_check_common_python_utils_dep_accepts_the_pypi_distribution() -> None:
    """PY-006 passes on the published name, not just the legacy git-ref name.

    The distribution is published as miniapppolis-common-utils. A check
    that matched only the git-ref name would fire ERROR on every repo that
    depends on the published one.
    """
    repo = _make_repo(
        {
            "pyproject.toml": (
                '[project]\nname = "my-cog"\n'
                'dependencies = ["miniapppolis-common-utils>=5.0,<6"]\n'
            ),
            "uv.lock": "",
        }
    )
    assert check_common_python_utils_dep(repo) == []


def test_check_common_python_utils_dep_still_accepts_the_legacy_name() -> None:
    """Consumers migrate one at a time; the pre-rename git-ref name stays valid."""
    repo = _make_repo(
        {
            "pyproject.toml": (
                '[project]\nname = "my-cog"\ndependencies = ["common-python-utils"]\n'
            ),
            "uv.lock": "",
        }
    )
    assert check_common_python_utils_dep(repo) == []


def test_check_pyproject_missing_common_utils_not_emitted_by_check_pyproject() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "my-cog"\n',
            "uv.lock": "",
        }
    )
    findings = check_pyproject(repo)
    assert not any(f["rule_id"] == "PY-006" for f in findings)


def test_check_pyproject_respects_exceptions_for_subrules() -> None:
    repo = _make_repo({"pyproject.toml": '[project]\nname = "my-cog"\n'})
    findings = check_pyproject(repo, exceptions=frozenset({"CD-002", "PY-001"}))
    rule_ids = [f["rule_id"] for f in findings]
    assert "CD-002" not in rule_ids
    assert "PY-001" not in rule_ids
    assert "PY-002" in rule_ids


@pytest.mark.parametrize(
    ("requires_python", "flagged"),
    [
        ('requires-python = ">=3.11"', False),
        ('requires-python = ">=3.12"', False),
        ('requires-python = ">=3.14"', False),
        ("requires-python = '>= 3.14'", False),
        ('requires-python = ">=3.10"', True),
        ('requires-python = "~=3.11"', True),
        (None, True),
    ],
)
def test_check_pyproject_py003_compares_the_requires_python_floor(
    requires_python: str | None, flagged: bool
) -> None:
    lines = ["[project]", 'name = "my-cog"']
    if requires_python is not None:
        lines.append(requires_python)
    repo = _make_repo({"pyproject.toml": "\n".join(lines) + "\n"})
    rule_ids = [f["rule_id"] for f in check_pyproject(repo)]
    assert ("PY-003" in rule_ids) is flagged


def test_check_ci_missing_semantic_release() -> None:
    repo = _make_repo(
        {
            ".github/workflows/ci.yml": "name: CI\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
        }
    )
    findings = check_ci(repo)
    assert any(f["rule_id"] == "VER-003" for f in findings)


def test_check_ci_respects_exceptions_for_subrules() -> None:
    repo = _make_repo(
        {
            ".github/workflows/ci.yml": "name: CI\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
        }
    )
    findings = check_ci(repo, exceptions=frozenset({"VER-005"}))
    rule_ids = [f["rule_id"] for f in findings]
    assert "VER-005" not in rule_ids
    assert "VER-003" in rule_ids
    assert "VER-006" in rule_ids


# ── VER-003 / VER-005 / VER-006: the shared release tooling ─────────────────

_SHARED_WORKFLOW_CI = """\
jobs:
  release:
    needs: [test, security]
    if: github.ref == 'refs/heads/main' && github.event_name == 'push'
    uses: mini-app-polis/.github/.github/workflows/release.yml@v3
"""

_SHARED_ACTION_CI = """\
jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      id-token: write
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: astral-sh/setup-uv@v7
      - name: Release
        uses: mini-app-polis/.github/.github/actions/semantic-release@v3
        with:
          github-token: ${{ secrets.GITHUB_TOKEN }}
      - name: Ask the fleet to take this release
        run: gh api repos/mini-app-polis/.github/dispatches -f event_type=commons-released
"""


def _ci(tmp_path: Path, content: str, releaserc: str | None = None) -> list[str]:
    ci = tmp_path / ".github" / "workflows"
    ci.mkdir(parents=True, exist_ok=True)
    (ci / "ci.yml").write_text(content)
    if releaserc is not None:
        (tmp_path / ".releaserc.json").write_text(releaserc)
    return [f["rule_id"] for f in check_ci(tmp_path)]


def test_check_ci_passes_the_shared_release_workflow(tmp_path: Path) -> None:
    """A caller of release.yml has no checkout or semantic-release text of its own."""
    rule_ids = _ci(tmp_path, _SHARED_WORKFLOW_CI)
    assert "VER-003" not in rule_ids
    assert "VER-005" not in rule_ids
    assert "VER-006" not in rule_ids


def test_check_ci_passes_a_canonical_pipeline_caller(tmp_path: Path) -> None:
    """pipeline.yml's release stage is the shared release workflow."""
    rule_ids = _ci(
        tmp_path,
        "jobs:\n"
        "  pipeline:\n"
        "    uses: mini-app-polis/.github/.github/workflows/pipeline.yml@v3\n"
        "    secrets: inherit\n",
    )
    assert "VER-003" not in rule_ids
    assert "VER-005" not in rule_ids
    assert "VER-006" not in rule_ids


_LOCAL_RELEASE_CI = """\
jobs:
  release:
    needs: [test]
    if: github.ref == 'refs/heads/main' && github.event_name == 'push'
    uses: ./.github/workflows/release.yml
"""


def _local_release_workflow(tmp_path: Path, with_shared_action: bool) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / "release.yml").write_text(
        "on:\n  workflow_call:\njobs:\n  release:\n    steps:\n"
        "      - uses: $/.github/actions/semantic-release\n"
    )
    if with_shared_action:
        action = tmp_path / ".github" / "actions" / "semantic-release"
        action.mkdir(parents=True)
        (action / "action.yml").write_text("name: semantic-release\n")


def test_check_ci_passes_the_pipeline_repos_local_release_workflow(
    tmp_path: Path,
) -> None:
    """mini-app-polis/.github calls its own release.yml, which runs the shared action it holds."""
    _local_release_workflow(tmp_path, with_shared_action=True)
    rule_ids = _ci(tmp_path, _LOCAL_RELEASE_CI)
    assert "VER-003" not in rule_ids
    assert "VER-005" not in rule_ids
    assert "VER-006" not in rule_ids


def test_check_ci_flags_a_local_release_workflow_without_the_shared_action(
    tmp_path: Path,
) -> None:
    """A repository's own release.yml is not the shared workflow unless it holds the shared action."""
    _local_release_workflow(tmp_path, with_shared_action=False)
    rule_ids = _ci(tmp_path, _LOCAL_RELEASE_CI)
    assert "VER-003" in rule_ids


_LOCAL_PIPELINE_CI = """
on: [push, pull_request]
jobs:
  pipeline:
    uses: ./.github/workflows/pipeline.yml
    with:
      profile: shared-workflows
    secrets: inherit
"""


def _local_pipeline_workflow(tmp_path: Path, calls_release: bool) -> None:
    _local_release_workflow(tmp_path, with_shared_action=True)
    release = "    uses: $/.github/workflows/release.yml\n" if calls_release else ""
    (tmp_path / ".github" / "workflows" / "pipeline.yml").write_text(
        "on:\n  workflow_call:\njobs:\n  release:\n" + release
    )


def test_check_ci_passes_the_pipeline_repos_own_pipeline(tmp_path: Path) -> None:
    """mini-app-polis/.github calls its own pipeline.yml, whose release stage is its release.yml."""
    _local_pipeline_workflow(tmp_path, calls_release=True)
    rule_ids = _ci(tmp_path, _LOCAL_PIPELINE_CI)
    assert "VER-003" not in rule_ids
    assert "VER-005" not in rule_ids


def test_check_ci_flags_a_local_pipeline_that_calls_no_release(tmp_path: Path) -> None:
    _local_pipeline_workflow(tmp_path, calls_release=False)
    assert "VER-003" in _ci(tmp_path, _LOCAL_PIPELINE_CI)


def test_check_ci_passes_the_shared_action_in_a_job_of_its_own(tmp_path: Path) -> None:
    """common-python-utils' shape: its own job, steps around the shared action."""
    rule_ids = _ci(tmp_path, _SHARED_ACTION_CI)
    assert "VER-006" not in rule_ids
    assert "VER-005" not in rule_ids


def test_check_ci_flags_npm_install_no_save(tmp_path: Path) -> None:
    rule_ids = _ci(
        tmp_path,
        "fetch-depth: 0\n"
        "        run: |\n"
        "          npm install --no-save \\\n"
        "            semantic-release \\\n"
        "            @semantic-release/git\n"
        "      - run: npx semantic-release\n",
    )
    assert "VER-006" in rule_ids


def test_check_ci_flags_inline_install_beside_the_shared_action(tmp_path: Path) -> None:
    """The action does not excuse an inline install elsewhere in ci.yml."""
    rule_ids = _ci(
        tmp_path,
        _SHARED_ACTION_CI + "      - run: npm i -g @semantic-release/exec\n",
    )
    assert "VER-006" in rule_ids


def test_check_ci_flags_npx_package_flags(tmp_path: Path) -> None:
    """npx -p pins at most a major and leaves transitive dependencies floating."""
    rule_ids = _ci(
        tmp_path,
        "fetch-depth: 0\n"
        "      - name: Release\n"
        "        run: >-\n"
        "          npx --yes\n"
        "          -p semantic-release@25\n"
        "          -p @semantic-release/git@11\n"
        "          semantic-release\n",
    )
    assert "VER-006" in rule_ids


def test_check_ci_flags_bare_npx_semantic_release(tmp_path: Path) -> None:
    rule_ids = _ci(tmp_path, "fetch-depth: 0\nrun: npx --yes semantic-release\n")
    assert "VER-006" in rule_ids


def test_check_ci_does_not_count_an_unrelated_npm_install(tmp_path: Path) -> None:
    """Other npm installs (the pinned @railway/cli, say) are not release tooling."""
    rule_ids = _ci(
        tmp_path,
        _SHARED_WORKFLOW_CI + "      - run: npm install -g @railway/cli@4.1.0\n",
    )
    assert "VER-006" not in rule_ids


def test_check_ci_flags_releaserc_listing_the_npm_plugin(tmp_path: Path) -> None:
    """The shared tooling replaces npm with a stub, so @semantic-release/npm fails at release."""
    rule_ids = _ci(
        tmp_path,
        _SHARED_WORKFLOW_CI,
        releaserc='{"plugins": [["@semantic-release/npm", {"npmPublish": false}]]}',
    )
    assert "VER-006" in rule_ids


def test_check_ci_passes_releaserc_bumping_package_json_with_exec(
    tmp_path: Path,
) -> None:
    rule_ids = _ci(
        tmp_path,
        _SHARED_WORKFLOW_CI,
        releaserc=(
            '{"plugins": [["@semantic-release/exec", {"prepareCmd": '
            '"npm version ${nextRelease.version} --no-git-tag-version --allow-same-version"}], '
            '"@semantic-release/git"]}'
        ),
    )
    assert "VER-006" not in rule_ids


def test_check_env_example_fires_when_absent_everywhere(tmp_path: Path) -> None:
    """DOC-004 should fire when .env.example is absent in all locations."""
    findings = check_env_example(tmp_path)
    assert any(f["rule_id"] == "DOC-004" for f in findings)


def _doc004(tmp_path: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return [f["finding"] for f in check_env_example(tmp_path)]


def test_doc004_python_reads_match_env_example(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "API_KEY=\n# TIMEOUT_SECONDS=30\n",
            "src/app/main.py": (
                "import os\n"
                "key = os.environ['API_KEY']\n"
                "t = os.getenv('TIMEOUT_SECONDS', '30')\n"
            ),
        },
    )
    assert findings == []


def test_doc004_flags_a_python_read_missing_from_env_example(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "API_KEY=\n",
            "src/app/main.py": (
                "import os\n"
                "key = os.environ.get('API_KEY')\n"
                "region = os.environ.get('AWS_REGION', 'us-east-1')\n"
            ),
        },
    )
    assert len(findings) == 1
    assert "reads AWS_REGION" in findings[0]
    assert "src/app/main.py" in findings[0]


def test_doc004_counts_settings_fields_as_reads(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "DATABASE_URL=\n",
            "src/app/config.py": (
                "from pydantic_settings import BaseSettings\n"
                "class Settings(BaseSettings):\n"
                "    database_url: str\n"
                "    log_level: str = 'INFO'\n"
            ),
        },
    )
    assert len(findings) == 1
    assert "LOG_LEVEL" in findings[0]


def test_doc004_follows_the_repositorys_own_wrappers(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "FOLDER_ID=\n# DRY_RUN=\n# MAX_ROUNDS=8\n# LEVEL=\n",
            "src/app/config.py": (
                "import os\n"
                "def _require(name):\n"
                "    return os.getenv(name, '')\n"
                "def _flag(name):\n"
                "    return _require(name) == 'true'\n"
                "class Cfg:\n"
                "    def number(self, default, name):\n"
                "        return os.environ.get(name) or default\n"
                "folder = _require('FOLDER_ID')\n"
                "dry = _flag('DRY_RUN')\n"
                "rounds = Cfg().number(8, 'MAX_ROUNDS')\n"
                "level = os.environ['LEVEL']\n"
                "os.environ['WRITTEN_ONLY'] = 'x'\n"
            ),
        },
    )
    assert findings == []


def test_doc004_resolves_module_constants_naming_a_variable(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": (
                "# FLAG=\n# TOKEN_PRD_PATH=\n# TOKEN_DEV_PATH=\n# TYPED=\n"
            ),
            "src/app/worker.py": (
                "import os\n"
                "FLAG_VAR = 'FLAG'\n"
                "TYPED_VAR: str = 'TYPED'\n"
                "TOKEN_VARS = {'prd': 'TOKEN_PRD_PATH', 'dev': 'TOKEN_DEV_PATH'}\n"
                "NOT_A_NAME = 'not a variable'\n"
                "MIXED = {'a': 'MIXED_ONE', 'b': 2}\n"
                "def _read(var):\n"
                "    return os.environ.get(var)\n"
                "def token(config):\n"
                "    return _read(TOKEN_VARS[config])\n"
                "on = os.environ.get(FLAG_VAR, '') == 'true'\n"
                "typed = os.getenv(TYPED_VAR)\n"
                "other = os.getenv(NOT_A_NAME)\n"
                "mixed = os.getenv(MIXED['a'])\n"
            ),
        },
    )
    assert findings == []


def test_doc004_resolves_constants_imported_from_the_repositorys_modules(
    tmp_path: Path,
) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "# STATE_FOLDER=\n# ROOT_FOLDER=\n",
            "src/app/safety.py": "STATE_VAR = 'STATE_FOLDER'\n",
            "src/app/backfill.py": (
                "import os\n"
                "from app.safety import STATE_VAR\n"
                "from app.safety import STATE_VAR as STATE\n"
                "ROOT_VAR = 'ROOT_FOLDER'\n"
                "state = os.getenv(STATE_VAR)\n"
                "again = os.getenv(STATE)\n"
                "root = os.getenv(ROOT_VAR)\n"
            ),
        },
    )
    assert findings == []


def test_doc004_follows_a_loop_over_a_constant_dict(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": (
                "# INPUT_FOLDER=\n# OUTPUT_FOLDER=\n# STATE_FOLDER=\n# EXTRA=\n"
            ),
            "src/app/safety.py": "STATE_VAR = 'STATE_FOLDER'\n",
            "src/app/intake.py": (
                "import os\n"
                "from app.safety import STATE_VAR\n"
                "FOLDER_VARS = {'in': 'INPUT_FOLDER', 'out': 'OUTPUT_FOLDER',"
                " 'state': STATE_VAR}\n"
                "EXTRA_VARS = {'x': 'EXTRA'}\n"
                "values = {r: os.getenv(v) for r, v in FOLDER_VARS.items()}\n"
                "for var in EXTRA_VARS.values():\n"
                "    os.getenv(var)\n"
            ),
        },
    )
    assert findings == []


def test_doc004_a_loop_over_a_dicts_keys_reads_nothing(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "# INPUT_FOLDER=\n",
            "src/app/intake.py": (
                "import os\n"
                "FOLDER_VARS = {'INPUT_KEY': 'INPUT_FOLDER'}\n"
                "for key in FOLDER_VARS:\n"
                "    os.getenv(key)\n"
            ),
        },
    )
    assert len(findings) == 1
    assert "lists INPUT_FOLDER" in findings[0]


def test_doc004_a_dataclass_named_settings_is_not_read_from_the_environment(
    tmp_path: Path,
) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "",
            "src/app/backfill.py": (
                "from dataclasses import dataclass\n"
                "@dataclass(frozen=True)\n"
                "class BackfillSettings:\n"
                "    root: str\n"
                "    chunk_size: int\n"
            ),
        },
    )
    assert findings == []


def test_doc004_a_parameter_shadowing_a_constant_is_still_a_wrapper(
    tmp_path: Path,
) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "PASSED=\n",
            "src/app/main.py": (
                "import os\n"
                "name = 'SHADOWED'\n"
                "def _require(name):\n"
                "    return os.getenv(name)\n"
                "value = _require('PASSED')\n"
            ),
        },
    )
    assert findings == []


def test_doc004_follows_script_wrappers_and_vite_config(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": ("SITE_API=\nSITE_SENTRY_DSN=\nE2E_BASE_URL=\nCI_TOKEN=\n"),
            "vite.config.ts": (
                "import { defineConfig, loadEnv } from 'vite';\n"
                "export default defineConfig(({ mode }) => {\n"
                "  const apiEnv = loadEnv(mode, '.', 'SITE_API');\n"
                "  const dsn = loadEnv(mode, '.', 'SITE_').SITE_SENTRY_DSN;\n"
                "  return { define: {\n"
                "    'import.meta.env.VITE_API_URL': JSON.stringify(apiEnv.SITE_API),\n"
                "    'import.meta.env.VITE_DSN': JSON.stringify(dsn),\n"
                "  } };\n"
                "});\n"
            ),
            "src/client.ts": "const url = import.meta.env.VITE_API_URL;\n",
            "e2e/env.ts": (
                "function required(name: string): string {\n"
                "  const v = process.env[name]?.trim();\n"
                "  return v ?? '';\n"
                "}\n"
                "export const base = required('E2E_BASE_URL');\n"
                'export const token = required("CI_TOKEN");\n'
            ),
        },
    )
    assert findings == []


def test_doc004_follows_a_wrapper_around_a_wrapper(tmp_path: Path) -> None:
    """k6's num(name) parses what env(name) reads from __ENV[name]: both
    names are reads, listed or not."""
    script = (
        "function env(name, fallback) {\n"
        "  const v = (__ENV[name] || '').trim();\n"
        "  return v || fallback;\n"
        "}\n"
        "function num(name, fallback) {\n"
        "  const raw = env(name);\n"
        "  return raw === undefined ? fallback : Number(raw);\n"
        "}\n"
        "const cfg = { origin: env('LOAD_ORIGIN', 'x'), phones: num('LOAD_PHONES', 3) };\n"
    )
    listed = _doc004(
        tmp_path / "listed",
        {".env.example": "# LOAD_ORIGIN=\n# LOAD_PHONES=\n", "load/run.js": script},
    )
    assert listed == []
    unlisted = _doc004(
        tmp_path / "unlisted",
        {".env.example": "# LOAD_ORIGIN=\n", "load/run.js": script},
    )
    assert unlisted == [
        "load/run.js reads LOAD_PHONES, which .env.example does not list."
    ]


def test_doc004_flags_a_listed_name_nothing_reads(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "API_KEY=\n# OLD_SETTING=1\n",
            "src/app/main.py": "import os\nos.getenv('API_KEY')\n",
        },
    )
    assert len(findings) == 1
    assert "lists OLD_SETTING" in findings[0]


def test_doc004_skips_names_marked_external_tooling(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": (
                "API_KEY=\n"
                "\n"
                "# external tooling: read by the shared logger.\n"
                "# The level for every logger.\n"
                "# LOGGING_LEVEL=INFO\n"
                "SENTRY_DSN=\n"
                "\n"
                "# Not marked, after the blank line.\n"
                "STRAY=\n"
            ),
            "src/app/main.py": "import os\nos.getenv('API_KEY')\n",
        },
    )
    assert len(findings) == 1
    assert "lists STRAY" in findings[0]


def test_doc004_typescript_and_astro_reads(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "PUBLIC_API_URL=\nSECRET_TOKEN=\n",
            "src/lib/api.ts": (
                "const base = import.meta.env.PUBLIC_API_URL;\n"
                "if (import.meta.env.DEV) console.log(base);\n"
            ),
            "src/pages/index.astro": (
                "---\nconst token = process.env['SECRET_TOKEN'];\n"
                "const extra = import.meta.env.EXTRA_FLAG;\n---\n"
            ),
        },
    )
    assert len(findings) == 1
    assert "reads EXTRA_FLAG" in findings[0]
    assert "index.astro" in findings[0]


def test_doc004_ignores_tests_and_dependencies(tmp_path: Path) -> None:
    findings = _doc004(
        tmp_path,
        {
            ".env.example": "API_KEY=\n",
            "src/app/main.py": "import os\nos.getenv('API_KEY')\n",
            "tests/test_main.py": "import os\nos.getenv('TEST_ONLY')\n",
            "src/app/main.test.ts": "process.env.SPEC_ONLY\n",
            "node_modules/pkg/index.js": "process.env.DEP_ONLY\n",
            ".venv/lib/x.py": "import os\nos.getenv('VENV_ONLY')\n",
        },
    )
    assert findings == []


def test_run_all_checks_empty_repo() -> None:
    repo = _make_repo({})
    result = run_all_checks(repo)
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "DOC-001" in rule_ids
    assert "PY-005" in rule_ids


def test_run_all_checks_never_raises() -> None:
    # Should not raise even on a completely empty path
    repo = Path(tempfile.mkdtemp())
    result = run_all_checks(repo)
    assert isinstance(result.findings, list)
    assert isinstance(result.checked_rule_ids, set)


def test_run_all_checks_structured_exception_emits_no_finding() -> None:
    """Structured check_exceptions (legacy path, no catalog) should
    suppress the check entirely — no INFO 'Skipped:' finding is
    emitted. A rule that does not apply to this repo is simply absent
    from the report. INFO remains reserved for genuine weak-signal
    findings from checks that actually ran.
    """
    repo = _make_repo({})
    result = run_all_checks(
        repo,
        check_exceptions=["DOC-001"],
        exception_reasons={"DOC-001": "standards repo — no service entry point"},
        dod_type="new_cog",
    )
    findings = result.findings
    doc_001_findings = [f for f in findings if f["rule_id"] == "DOC-001"]
    assert doc_001_findings == [], (
        f"DOC-001 should be fully suppressed by check_exceptions, got: "
        f"{doc_001_findings}"
    )


def test_run_all_checks_non_python_skips_python_rules() -> None:
    repo = _make_repo({})
    result = run_all_checks(repo, language="typescript", service_type="site")
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "PY-005" not in rule_ids
    assert "DOC-001" in rule_ids


def test_run_all_checks_library_skips_env_example() -> None:
    repo = _make_repo({})
    result = run_all_checks(repo, service_type="library")
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "DOC-004" not in rule_ids


def test_run_all_checks_pipeline_tests_require_pipeline_subtype() -> None:
    repo = _make_repo({"tests/test_basic.py": "def test_ok():\n    assert True\n"})
    result = run_all_checks(repo, service_type="worker", language="python")
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "TEST-001" not in rule_ids

    result_pipeline = run_all_checks(
        repo,
        service_type="worker",
        language="python",
        cog_subtype="pipeline",
        dod_type="new_cog",
    )
    pipeline_rule_ids = [f["rule_id"] for f in result_pipeline.findings]
    assert "TEST-001" not in pipeline_rule_ids


def test_run_all_checks_skips_python_checks_for_frontend() -> None:
    """Frontend dod_type should not trigger Python-specific checks."""
    repo = _make_repo({})
    result = run_all_checks(
        repo,
        language="typescript",
        service_type="site",
        dod_type="new_frontend_site",
    )
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "PY-005" not in rule_ids
    assert "PY-006" not in rule_ids
    assert "PY-008" not in rule_ids


def test_check_naming_conventions_flags_camel_case_module() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": '[project]\nname = "my-package"\n',
            "src/myPackage/ProcessFiles.py": "x = 1\n",
        }
    )
    findings = check_naming_conventions(repo)
    assert any(f["rule_id"] == "PY-011" for f in findings)


def test_check_naming_conventions_passes_snake_case(tmp_path: Path) -> None:
    repo = tmp_path / "my-package"
    (repo / "src" / "my_package").mkdir(parents=True)
    (repo / "src" / "my_package" / "process_files.py").write_text("x = 1\n")
    (repo / "pyproject.toml").write_text('[project]\nname = "my-package"\n')
    findings = check_naming_conventions(repo)
    assert findings == []


def test_check_dedup_handling_present_passes_when_signal_exists() -> None:
    """Repo source containing any dedup signal passes PY-013."""
    # File-level pattern (deejay-cog style).
    file_level = _make_repo(
        {
            "src/my_pkg/archive.py": (
                "def archive(path):\n"
                "    # rename with possible_duplicate_ prefix on collision\n"
                "    return path\n"
            )
        }
    )
    assert check_dedup_handling_present(file_level) == []

    # Row-level pattern (transcription-cog/process-transcript style;
    # historically called the notes-ingest-cog pattern pre-merge).
    row_level = _make_repo(
        {
            "src/my_pkg/ingest.py": (
                "def ingest(row):\n"
                "    # server rejects via unique constraint; we skip\n"
                "    try:\n"
                "        store(row)\n"
                "    except IntegrityError:\n"
                "        return 'already processed'\n"
            )
        }
    )
    assert check_dedup_handling_present(row_level) == []


def test_check_dedup_handling_present_flags_when_no_signal() -> None:
    """Repo source containing no dedup signals fires PY-013."""
    repo = _make_repo(
        {"src/my_pkg/transform.py": ("def transform(x):\n    return x * 2\n")}
    )
    findings = check_dedup_handling_present(repo)
    assert any(f["rule_id"] == "PY-013" for f in findings)


def test_check_dedup_handling_present_no_src_dir() -> None:
    """Repo without a src/ directory emits no findings."""
    repo = _make_repo({"README.md": "# empty"})
    assert check_dedup_handling_present(repo) == []


def test_check_no_manual_changelog_flags_prose_section() -> None:
    repo = _make_repo(
        {"CHANGELOG.md": "# Changelog\n## 1.0.0 — 2026-03\nmanual notes\n"}
    )
    findings = check_no_manual_changelog(repo)
    assert any(f["rule_id"] == "VER-004" for f in findings)


def test_check_no_manual_changelog_passes_sr_format() -> None:
    repo = _make_repo(
        {"CHANGELOG.md": "# Changelog\n## [1.0.0](https://example.com) (2026-03-01)\n"}
    )
    findings = check_no_manual_changelog(repo)
    assert findings == []


def test_check_healthchecks_integration_skips_pipeline_cog() -> None:
    repo = _make_repo({})
    assert check_healthchecks_integration(repo, cog_subtype="pipeline") == []


def test_check_healthchecks_integration_flags_trigger_cog_missing_url() -> None:
    repo = _make_repo({"src/my_pkg/main.py": "def run():\n    pass\n"})
    findings = check_healthchecks_integration(repo, cog_subtype="trigger")
    assert any(f["rule_id"] == "CD-007" for f in findings)


def test_check_healthchecks_integration_passes_evaluator_suffix() -> None:
    repo = _make_repo(
        {
            ".env.example": "HEALTHCHECKS_URL_EVALUATOR=\n",
            "src/my_pkg/heartbeat.py": 'url = os.getenv("HEALTHCHECKS_URL_EVALUATOR", "")\n',
        }
    )
    assert check_healthchecks_integration(repo, cog_subtype="trigger") == []


def test_check_healthchecks_integration_passes_watcher_suffix() -> None:
    repo = _make_repo(
        {
            ".env.example": "HEALTHCHECKS_URL_WATCHER=\n",
            "src/my_pkg/heartbeat.py": 'url = os.getenv("HEALTHCHECKS_URL_WATCHER", "")\n',
        }
    )
    assert check_healthchecks_integration(repo, cog_subtype="trigger") == []


def test_check_healthchecks_integration_passes_healthchecks_in_src() -> None:
    """src reference via 'healthchecks' keyword (case-insensitive) is sufficient."""
    repo = _make_repo(
        {
            ".env.example": "HEALTHCHECKS_URL_CUSTOM=\n",
            "src/my_pkg/heartbeat.py": "import healthchecks\n",
        }
    )
    assert check_healthchecks_integration(repo, cog_subtype="trigger") == []


def test_check_structured_logging_flags_import_logging() -> None:
    repo = _make_repo(
        {"src/my_pkg/logs.py": "import logging\nlog = logging.getLogger(__name__)\n"}
    )
    findings = check_structured_logging(repo)
    assert any(f["rule_id"] == "CD-009" for f in findings)


def test_check_structured_logging_passes_shared_logger() -> None:
    repo = _make_repo(
        {
            "src/my_pkg/logs.py": "from mini_app_polis import logger as logger_mod\nlog = logger_mod.get_logger()\n"
        }
    )
    assert check_structured_logging(repo) == []


def test_check_no_hardcoded_secrets_flags_committed_env() -> None:
    repo = _make_repo({".env": "SECRET=abc\n"})
    findings = check_no_hardcoded_secrets(repo)
    assert any(f["rule_id"] == "CD-011" for f in findings)


def test_check_no_hardcoded_secrets_passes_clean_repo() -> None:
    repo = _make_repo({"src/my_pkg/main.py": "import os\nx = os.getenv('TOKEN')\n"})
    assert check_no_hardcoded_secrets(repo) == []


_DOPPLER_YAML = "setup:\n  - project: my-repo\n    config: dev\n"
_PYPROJECT = "[project]\nname = 'x'\ndependencies = ['httpx>=0.27']\n"


def _cd011(findings: list) -> list[str]:
    return [f["finding"] for f in findings if f["rule_id"] == "CD-011"]


def test_cd011_passes_a_python_repo_pinned_to_doppler_without_dotenv() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": _DOPPLER_YAML,
            "src/my_pkg/main.py": "import os\nx = os.getenv('TOKEN')\n",
        }
    )
    assert check_no_hardcoded_secrets(repo) == []


def test_cd011_flags_a_missing_doppler_yaml() -> None:
    repo = _make_repo({".env.example": "TOKEN=\n", "pyproject.toml": _PYPROJECT})
    assert _cd011(check_no_hardcoded_secrets(repo)) == ["doppler.yaml is missing."]


def test_cd011_flags_a_doppler_yaml_pinning_the_vault() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": "setup:\n  - project: mini-app-polis-ecosystem\n"
            "    config: dev\n",
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "doppler.yaml pins mini-app-polis-ecosystem, where values are edited; "
        "pin the repo's own project, which references them."
    ]


def test_cd011_flags_a_doppler_yaml_naming_no_project() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": "setup:\n  - config: dev\n",
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "doppler.yaml names no project."
    ]


def test_cd011_skips_repos_without_secrets_or_without_python() -> None:
    no_contract = _make_repo({"pyproject.toml": _PYPROJECT})
    not_python = _make_repo({".env.example": "TOKEN=\n", "package.json": "{}"})
    assert check_no_hardcoded_secrets(no_contract) == []
    assert check_no_hardcoded_secrets(not_python) == []


@pytest.mark.parametrize(
    "doppler_yaml",
    [
        'setup:\n  - project: "my-repo"  # pinned\n    config: dev\n',
        "setup:\n  project: my-repo\n  config: dev\n",
    ],
)
def test_cd011_accepts_quoted_commented_and_single_mapping_doppler_yaml(
    doppler_yaml: str,
) -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": doppler_yaml,
        }
    )
    assert check_no_hardcoded_secrets(repo) == []


def test_cd011_flags_a_doppler_yaml_pinned_to_prd() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": "setup:\n  - project: my-repo\n    config: prd\n",
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "doppler.yaml does not pin the dev config; local runs never use prd."
    ]


def test_cd011_flags_a_doppler_yaml_that_is_not_yaml() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": "setup: [unclosed\n",
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "doppler.yaml is not valid YAML."
    ]


@pytest.mark.parametrize(
    "requirement", ["python-dotenv>=1.0,<2.0", "Python_Dotenv[cli]", "python.dotenv"]
)
def test_cd011_flags_python_dotenv_as_a_dependency(requirement: str) -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "doppler.yaml": _DOPPLER_YAML,
            "pyproject.toml": "[project]\nname='x'\n"
            f"dependencies = ['{requirement}']\n",
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "python-dotenv is a runtime dependency."
    ]


@pytest.mark.parametrize(
    "source",
    [
        "from dotenv import load_dotenv\nload_dotenv()\n",
        "import dotenv\n",
        "from pydantic_settings import SettingsConfigDict\n"
        "model_config = SettingsConfigDict(env_file='.env', extra='ignore')\n",
        "model_config = SettingsConfigDict(env_file=('.env', '.env.prod'))\n",
        "model_config = {'env_file': '.env'}\n",
        "class Settings:\n    class Config:\n        env_file = '.env'\n",
        "settings = Settings(_env_file='.env')\n",
        "import dotenv.main\n",
        "import os, dotenv\ndotenv.load_dotenv()\n",
    ],
)
def test_cd011_flags_source_that_reads_a_env_file(source: str) -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": _DOPPLER_YAML,
            "src/my_pkg/config.py": source,
        }
    )
    assert _cd011(check_no_hardcoded_secrets(repo)) == [
        "src/my_pkg/config.py reads a .env file "
        "(dotenv, or a pydantic-settings env_file)."
    ]


def test_cd011_does_not_flag_source_that_only_names_dotenv() -> None:
    repo = _make_repo(
        {
            ".env.example": "TOKEN=\n",
            "pyproject.toml": _PYPROJECT,
            "doppler.yaml": _DOPPLER_YAML,
            "src/my_pkg/rules.py": "NAMES = ('load_dotenv', 'dotenv', 'env_file')\n"
            "from pydantic_settings import SettingsConfigDict\n"
            "from .dotenv_rules import RULES\n"
            "model_config = SettingsConfigDict(env_file=None)\n"
            "other = {'env_file': None}\n",
        }
    )
    assert check_no_hardcoded_secrets(repo) == []


def test_check_respx_flags_missing_from_dev_deps() -> None:
    repo = _make_repo({"pyproject.toml": "[project]\nname='x'\n"})
    findings = check_respx_for_http_mocking(repo)
    assert any(f["rule_id"] == "TEST-007" for f in findings)


def test_check_respx_passes_when_present_and_mocked() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": "[project]\nname='x'\n[tool.uv]\n[dependency-groups]\ndev=['respx']\n",
            "tests/test_http.py": "import httpx\nimport respx\n\ndef test_a():\n    with respx.mock:\n        httpx.get('https://x')\n",
        }
    )
    assert check_respx_for_http_mocking(repo) == []


_MYPY_CONFIG = "[project]\nname='x'\n[tool.mypy]\npython_version='3.11'\n"
_NO_MYPY_CONFIG = "[project]\nname='x'\n"
_CI_NO_MYPY = "name: CI\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
_CI_INLINE_MYPY = (
    "name: CI\njobs:\n  test:\n    steps:\n      - run: uv run mypy src/\n"
)
_CI_SHARED_MYPY = (
    "name: CI\njobs:\n  test:\n"
    "    uses: mini-app-polis/.github/.github/workflows/python-test.yml@v3\n"
    '    with:\n      typecheck: "uv run mypy src/"\n'
)


def test_check_mypy_in_ci_flags_repo_with_no_config_and_no_ci_step() -> None:
    """The case the old [tool.mypy] gate made invisible."""
    repo = _make_repo(
        {
            "pyproject.toml": _NO_MYPY_CONFIG,
            ".github/workflows/ci.yml": _CI_NO_MYPY,
        }
    )
    findings = check_mypy_in_ci(repo)
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "TEST-012"
    assert findings[0]["finding"].startswith("Nothing typechecks this repo")
    assert "exemption" in findings[0]["suggestion"]


def test_check_mypy_in_ci_flags_repo_with_no_workflows_at_all() -> None:
    repo = _make_repo({"pyproject.toml": _NO_MYPY_CONFIG})
    findings = check_mypy_in_ci(repo)
    assert [f["finding"][:25] for f in findings] == ["Nothing typechecks this r"]


def test_check_mypy_in_ci_flags_ci_step_without_config() -> None:
    """Running mypy on its defaults pins nothing about what is checked."""
    repo = _make_repo(
        {
            "pyproject.toml": _NO_MYPY_CONFIG,
            ".github/workflows/ci.yml": _CI_INLINE_MYPY,
        }
    )
    findings = check_mypy_in_ci(repo)
    assert len(findings) == 1
    assert "nothing pins what is checked" in findings[0]["finding"]


def test_check_mypy_in_ci_passes_inline_step_with_config() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": _MYPY_CONFIG,
            ".github/workflows/ci.yml": _CI_INLINE_MYPY,
        }
    )
    assert check_mypy_in_ci(repo) == []


def test_check_mypy_in_ci_passes_shared_workflow_typecheck_input() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": _MYPY_CONFIG,
            ".github/workflows/ci.yml": _CI_SHARED_MYPY,
        }
    )
    assert check_mypy_in_ci(repo) == []


def test_check_mypy_in_ci_ignores_mypy_mentioned_only_in_a_comment() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": _MYPY_CONFIG,
            ".github/workflows/ci.yml": "# TODO: add mypy\n" + _CI_NO_MYPY,
        }
    )
    findings = check_mypy_in_ci(repo)
    assert len(findings) == 1
    assert "is configured but mypy is not run" in findings[0]["finding"]


def test_check_mypy_in_ci_ignores_commented_out_tool_mypy() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": "[project]\nname='x'\n# [tool.mypy]\n",
            ".github/workflows/ci.yml": _CI_INLINE_MYPY,
        }
    )
    findings = check_mypy_in_ci(repo)
    assert len(findings) == 1
    assert "nothing pins what is checked" in findings[0]["finding"]


def test_check_mypy_in_ci_skips_repo_without_pyproject() -> None:
    """A TypeScript shared-library is in applies_to scope but not Python."""
    repo = _make_repo({"package.json": '{"name":"lib"}\n'})
    assert check_mypy_in_ci(repo) == []


def test_check_mypy_in_ci_flags_missing_ci_step() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": "[project]\nname='x'\n[tool.mypy]\npython_version='3.11'\n",
            ".github/workflows/ci.yml": "name: CI\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
        }
    )
    findings = check_mypy_in_ci(repo)
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "TEST-012"
    assert "is configured but mypy is not run" in findings[0]["finding"]


def test_check_astro_framework_flags_missing_package() -> None:
    repo = _make_repo({"package.json": '{"name":"site"}\n'})
    findings = check_astro_framework(repo)
    assert any(f["rule_id"] == "FE-001" for f in findings)


def test_check_astro_framework_passes_when_present() -> None:
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"astro":"^4"}}\n',
            "astro.config.mjs": "export default {}\n",
        }
    )
    assert check_astro_framework(repo) == []


def test_check_vite_react_ts_flags_missing_typescript() -> None:
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"vite":"1","react":"18"}}\n',
            "tsconfig.json": "{}\n",
        }
    )
    findings = check_vite_react_ts(repo)
    assert any(f["rule_id"] == "FE-002" for f in findings)


def test_check_vite_react_ts_passes() -> None:
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"vite":"1","react":"18","typescript":"5"}}\n',
            "tsconfig.json": "{}\n",
        }
    )
    assert check_vite_react_ts(repo) == []


def test_check_tailwind_and_shadcn_and_forms() -> None:
    failing = _make_repo(
        {
            "package.json": '{"dependencies":{"react":"18"}}\n',
            "src/app/page.tsx": "export const A = () => <form></form>\n",
        }
    )
    assert any(f["rule_id"] == "FE-003" for f in check_tailwind(failing))
    assert any(f["rule_id"] == "FE-004" for f in check_shadcn(failing))
    assert any(f["rule_id"] == "FE-005" for f in check_react_hook_form_zod(failing))
    passing = _make_repo(
        {
            "package.json": '{"dependencies":{"tailwindcss":"3","@radix-ui/react-slot":"1","react-hook-form":"7","zod":"3"}}\n',
            "tailwind.config.ts": "export default {}\n",
            "src/components/ui/button.tsx": "export const Button = () => null\n",
            "src/app/page.tsx": (
                'import { useForm } from "react-hook-form"\n'
                "export const A = () => { const f = useForm(); return <form></form> }\n"
            ),
        }
    )
    assert check_tailwind(passing) == []
    assert check_shadcn(passing) == []
    assert check_react_hook_form_zod(passing) == []


_FE005_PKG = '{"dependencies":{"react-hook-form":"7","zod":"3"}}\n'

# deejaytools-com's shape after its form migration: the component owns the
# form through useForm with a Zod resolver.
_FE005_RHF_FORM = """\
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

const schema = z.object({ name: z.string().min(1) });

export function TeamsSection() {
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) });
  return (
    <form onSubmit={form.handleSubmit(() => {})}>
      <input {...form.register("name")} />
    </form>
  );
}
"""

# The shape FE-005 forbids: per-field useState and a hand-rolled submit.
_FE005_USESTATE_FORM = """\
import { useState } from "react";

export function FeedbackPage() {
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); }}>
      <input value={name} onChange={(e) => setName(e.target.value)} />
      <textarea value={message} onChange={(e) => setMessage(e.target.value)} />
    </form>
  );
}
"""


def test_fe005_flags_each_form_component_without_use_form() -> None:
    repo = _make_repo(
        {
            "package.json": _FE005_PKG,
            "src/components/TeamsSection.tsx": _FE005_RHF_FORM,
            "src/pages/FeedbackPage.tsx": _FE005_USESTATE_FORM,
            "src/pages/Legacy.jsx": _FE005_USESTATE_FORM,
        }
    )
    findings = check_react_hook_form_zod(repo)
    assert sorted(f["file"] for f in findings) == [
        "src/pages/FeedbackPage.tsx",
        "src/pages/Legacy.jsx",
    ]
    assert all(f["rule_id"] == "FE-005" for f in findings)
    assert all("useForm" in f["finding"] for f in findings)


def test_fe005_accepts_use_form_context_and_ignores_non_form_elements() -> None:
    repo = _make_repo(
        {
            "package.json": _FE005_PKG,
            "src/components/Fields.tsx": (
                'import { useFormContext } from "react-hook-form";\n'
                "export const F = () => { const f = useFormContext(); "
                "return <form>{f.formState.isDirty}</form> };\n"
            ),
            # <Form> (shadcn's FormProvider wrapper) and <formatted-*> are not
            # <form> elements.
            "src/components/Display.tsx": (
                "export const D = () => <Form><formatted-date /></Form>;\n"
            ),
        }
    )
    assert check_react_hook_form_zod(repo) == []


def test_fe005_accepts_a_form_handed_down_by_its_owner() -> None:
    """A component the owner passes its useForm result to manages no state
    of its own: the form is React Hook Form's, held one level up."""
    repo = _make_repo(
        {
            "package.json": _FE005_PKG,
            "src/components/CheckinDialog.tsx": (
                'import type { UseFormReturn } from "react-hook-form";\n'
                "export default function D({ form }: { form: UseFormReturn<F> }) "
                "{ return <form onSubmit={form.handleSubmit(go)} />; }\n"
            ),
        }
    )
    assert check_react_hook_form_zod(repo) == []


def test_fe005_exempts_test_files() -> None:
    repo = _make_repo(
        {
            "package.json": _FE005_PKG,
            "src/components/staff/PersonPicker.test.tsx": _FE005_USESTATE_FORM,
            "src/components/Thing.spec.tsx": _FE005_USESTATE_FORM,
            "src/__tests__/Harness.tsx": _FE005_USESTATE_FORM,
        }
    )
    assert check_react_hook_form_zod(repo) == []


def test_check_tailwind_accepts_tailwind_4_css_import() -> None:
    """Tailwind 4 has no config file; the CSS import is the configuration."""
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"tailwindcss":"4"}}\n',
            "src/index.css": "@import 'tailwindcss';\n",
        }
    )
    assert check_tailwind(repo) == []


def test_check_tailwind_accepts_tailwind_4_vite_plugin() -> None:
    repo = _make_repo(
        {
            "package.json": (
                '{"dependencies":{"tailwindcss":"4","@tailwindcss/vite":"4"}}\n'
            ),
        }
    )
    assert check_tailwind(repo) == []


def test_check_tailwind_still_flags_the_dependency_alone() -> None:
    """A dependency with no configuration of either kind is not a setup."""
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"tailwindcss":"4"}}\n',
            "src/index.css": "body { margin: 0; }\n",
        }
    )
    assert any(f["rule_id"] == "FE-003" for f in check_tailwind(repo))


def test_check_shared_library_python_flags_missing() -> None:
    repo = _make_repo({"pyproject.toml": "[project]\nname='x'\n"})
    findings = check_shared_library_used(repo, language="python")
    assert any(f["rule_id"] == "XSTACK-001" for f in findings)


def test_check_shared_library_python_passes_when_present() -> None:
    repo = _make_repo(
        {
            "pyproject.toml": "[project]\nname='x'\ndependencies=['common-python-utils']\n",
            "src/x/main.py": "from mini_app_polis import logger as logger_mod\n",
        }
    )
    assert check_shared_library_used(repo, language="python") == []


def test_check_shared_library_python_accepts_the_pypi_distribution() -> None:
    """XSTACK-001 resolves the published distribution name, not the repo name."""
    repo = _make_repo(
        {
            "pyproject.toml": (
                "[project]\nname='x'\n"
                "dependencies=['miniapppolis-common-utils>=5.0,<6']\n"
            ),
            "src/x/main.py": "from mini_app_polis import logger as logger_mod\n",
        }
    )
    assert check_shared_library_used(repo, language="python") == []


def test_check_shared_library_ts_hand_rolled_ok_when_dep_declared() -> None:
    """XSTACK-001: hand-rolled helpers do not fire — only missing deps."""
    repo = _make_repo(
        {
            "package.json": '{"name":"x","dependencies":{"common-typescript-utils":"1.0.0"}}\n',
            "src/index.ts": "function createLogger(){ return console }\n",
        }
    )
    assert check_shared_library_used(repo, language="typescript") == []


# ── XSTACK-001 / common-typescript-utils ─────────────────────────────────────


def test_check_shared_library_ts_passes_with_common_typescript_utils() -> None:
    """XSTACK-001 must not fire when common-typescript-utils is declared."""
    repo = _make_repo(
        {
            "package.json": '{"name":"x","dependencies":{"common-typescript-utils":"1.0.0"}}\n',
            "src/index.ts": "import { createLogger } from 'common-typescript-utils'\n",
        }
    )
    assert check_shared_library_used(repo, language="typescript") == []


def test_check_shared_library_ts_never_flags() -> None:
    """XSTACK-001 is Python-only: common-typescript-utils is retired."""
    repo = _make_repo(
        {
            "package.json": '{"name":"x","dependencies":{}}\n',
            "src/index.ts": "export const x = 1\n",
        }
    )
    assert check_shared_library_used(repo, language="typescript") == []


def test_run_all_checks_xstack001_honoured_via_check_exceptions() -> None:
    """XSTACK-001 in check_exceptions must suppress the finding in run_all_checks."""
    repo = _make_repo(
        {
            "package.json": '{"name":"x","dependencies":{}}\n',
            "src/index.ts": "export const x = 1\n",
        }
    )
    result = run_all_checks(
        repo,
        language="typescript",
        dod_type="new_hono_service",
        check_exceptions=["XSTACK-001"],
        exception_reasons={"XSTACK-001": "static site — no server-side logic"},
    )
    error_findings = [
        f
        for f in result.findings
        if f["rule_id"] == "XSTACK-001" and f["severity"] == "ERROR"
    ]
    assert error_findings == []


def test_run_all_checks_xstack001_suppressed_for_frontend_site() -> None:
    """XSTACK-001 must not fire for new_frontend_site regardless of check_exceptions."""
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"astro":"4"}}\n',
            "astro.config.mjs": "export default {}\n",
        }
    )
    result = run_all_checks(
        repo,
        language="typescript",
        service_type="site",
        dod_type="new_frontend_site",
    )
    error_findings = [
        f
        for f in result.findings
        if f["rule_id"] == "XSTACK-001" and f["severity"] == "ERROR"
    ]
    assert error_findings == []


def test_run_all_checks_astro_language_does_not_trigger_ts_shared_lib_check() -> None:
    """Astro repos passed with language='astro' must not trigger XSTACK-001.
    conformance.py normalises 'astro' -> 'typescript' before calling run_all_checks,
    and new_frontend_site is exempt from XSTACK-001 by design.
    """
    repo = _make_repo(
        {
            "package.json": '{"dependencies":{"astro":"4"}}\n',
            "astro.config.mjs": "export default {}\n",
        }
    )
    # Simulate what conformance.py does after normalisation
    result = run_all_checks(
        repo,
        language="typescript",
        service_type="site",
        dod_type="new_frontend_site",
    )
    error_findings = [
        f
        for f in result.findings
        if f["rule_id"] == "XSTACK-001" and f["severity"] == "ERROR"
    ]
    assert error_findings == []


def test_run_all_checks_frontend_wires_new_frontend_rules() -> None:
    repo = _make_repo({"package.json": '{"dependencies":{"react":"18"}}\n'})
    result = run_all_checks(
        repo, language="typescript", service_type="site", dod_type="new_frontend_site"
    )
    findings = result.findings
    rule_ids = [f["rule_id"] for f in findings]
    assert "FE-001" in rule_ids
    assert "FE-003" in rule_ids


def test_run_all_checks_returns_checked_rule_ids() -> None:
    """checked_rule_ids includes rules that passed, not just findings."""
    repo = _make_repo(
        {
            "README.md": "# My Repo",
            "CHANGELOG.md": "",
            ".releaserc.json": "{}",
        }
    )
    result = run_all_checks(repo, dod_type="new_cog")
    assert "DOC-001" in result.checked_rule_ids
    assert not any(f["rule_id"] == "DOC-001" for f in result.findings)


def test_checked_rule_ids_includes_pyproject_subrules() -> None:
    """Rule IDs checked inside check_pyproject appear in checked_rule_ids."""
    repo = _make_repo(
        {
            "pyproject.toml": (
                '[project]\nname = "my-cog"\n'
                "[tool.ruff]\nline-length = 88\n"
                "[tool.uv]\n"
                'requires-python = ">=3.11"\n'
            ),
            "uv.lock": "",
        }
    )
    result = run_all_checks(repo, language="python", dod_type="new_cog")
    assert "PY-001" in result.checked_rule_ids
    assert "PY-002" in result.checked_rule_ids


# ── CD-015: Prefect serve() ───────────────────────────────────────────────────


# ── VER-008: .releaserc.json assets ──────────────────────────────────────────


def test_check_releaserc_assets_flags_missing_changelog(tmp_path: Path) -> None:
    (tmp_path / ".releaserc.json").write_text(
        '{"plugins":[["@semantic-release/git",{"assets":["pyproject.toml"]}]]}'
    )
    findings = check_releaserc_assets(tmp_path)
    assert any(
        f["rule_id"] == "VER-008" and "CHANGELOG" in f["finding"] for f in findings
    )


def test_check_releaserc_assets_flags_missing_managed_file(tmp_path: Path) -> None:
    (tmp_path / ".releaserc.json").write_text(
        '{"plugins":[["@semantic-release/exec",{"prepareCmd":"uv version ${nextRelease.version} pyproject.toml"}],["@semantic-release/git",{"assets":["CHANGELOG.md"]}]]}'
    )
    findings = check_releaserc_assets(tmp_path)
    assert any(
        f["rule_id"] == "VER-008" and "pyproject.toml" in f["finding"] for f in findings
    )


def test_check_releaserc_assets_ignores_the_github_plugin(tmp_path: Path) -> None:
    """A configured @semantic-release/github after git does not hide git's assets."""
    (tmp_path / ".releaserc.json").write_text(
        '{"plugins":[["@semantic-release/git",{"assets":["CHANGELOG.md"]}],'
        '["@semantic-release/github",{"successComment":false}]]}'
    )
    assert check_releaserc_assets(tmp_path) == []


def test_check_releaserc_assets_passes_when_complete(tmp_path: Path) -> None:
    (tmp_path / ".releaserc.json").write_text(
        '{"plugins":[["@semantic-release/exec",{"prepareCmd":"uv version ${nextRelease.version} pyproject.toml"}],["@semantic-release/git",{"assets":["CHANGELOG.md","pyproject.toml"]}]]}'
    )
    assert check_releaserc_assets(tmp_path) == []


# ── XSTACK-003: pnpm lockfile ─────────────────────────────────────────────────


def test_check_pnpm_lockfile_flags_package_lock(tmp_path: Path) -> None:
    (tmp_path / "package-lock.json").write_text("{}")
    findings = check_pnpm_lockfile(tmp_path)
    assert any(
        f["rule_id"] == "XSTACK-003" and "package-lock" in f["finding"]
        for f in findings
    )


def test_check_pnpm_lockfile_passes_with_pnpm_lock(tmp_path: Path) -> None:
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    assert check_pnpm_lockfile(tmp_path) == []


# ── Other check functions ─────────────────────────────────────────────────────


def test_check_no_print_statements_flags_print(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "main.py").write_text("print('hello')\n")
    findings = check_no_print_statements(tmp_path)
    assert any(f["rule_id"] == "CD-003" for f in findings)


def test_check_no_print_statements_passes_clean(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "main.py").write_text("x = 1\n")
    assert check_no_print_statements(tmp_path) == []


def test_check_no_setup_py_flags_requirements_txt(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("requests\n")
    findings = check_no_setup_py(tmp_path)
    assert any(f["rule_id"] == "PY-007" for f in findings)


def test_check_releaserc_flags_missing(tmp_path: Path) -> None:
    findings = check_releaserc(tmp_path)
    assert any(f["rule_id"] == "VER-003" for f in findings)


def test_check_releaserc_passes_when_present(tmp_path: Path) -> None:
    (tmp_path / ".releaserc.json").write_text("{}\n")
    assert check_releaserc(tmp_path) == []


def test_check_pre_commit_flags_missing(tmp_path: Path) -> None:
    findings = check_pre_commit(tmp_path)
    assert any(f["rule_id"] == "PY-008" for f in findings)


def test_check_pre_commit_passes_when_present(tmp_path: Path) -> None:
    (tmp_path / ".pre-commit-config.yaml").write_text("repos: []\n")
    assert check_pre_commit(tmp_path) == []


def test_check_no_hardcoded_urls_flags_railway_url(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "client.py").write_text(
        'BASE = "https://my-service.up.railway.app"\n'
    )
    findings = check_no_hardcoded_urls(tmp_path)
    assert any(f["rule_id"] == "FE-007" for f in findings)


def test_check_pytest_config_flags_missing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    findings = check_pytest_config(tmp_path)
    assert any(f["rule_id"] == "TEST-005" for f in findings)


def test_check_pytest_config_passes_when_present(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'x'\n[tool.pytest.ini_options]\n"
    )
    assert check_pytest_config(tmp_path) == []


def test_check_pytest_config_no_pyproject_is_silent(tmp_path: Path) -> None:
    assert check_pytest_config(tmp_path) == []


def test_check_no_retired_trigger_patterns_flags_repository_dispatch(
    tmp_path: Path,
) -> None:
    # Under PIPE-008, a bare URL string does not trip the check — it must
    # be an active HTTP call to the retired dispatches endpoint.
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "trigger.py").write_text(
        "import httpx\n"
        "def trigger_remote():\n"
        "    httpx.post('https://api.github.com/repos/org/repo/dispatches', json={})\n"
    )
    findings = check_no_retired_trigger_patterns(tmp_path)
    assert any(f["rule_id"] == "PIPE-008" for f in findings)


# ── XSTACK-003 wiring coverage ────────────────────────────────────────────────


def test_run_all_checks_xstack003_fires_for_hono_service(tmp_path: Path) -> None:
    """XSTACK-003 must fire for new_hono_service missing pnpm-lock.yaml."""
    (tmp_path / "package.json").write_text('{"name":"api"}\n')
    (tmp_path / "package-lock.json").write_text("{}")
    result = run_all_checks(
        tmp_path,
        language="typescript",
        dod_type="new_hono_service",
    )
    rule_ids = [f["rule_id"] for f in result.findings]
    assert "XSTACK-003" in rule_ids


def test_run_all_checks_xstack003_fires_for_react_app(tmp_path: Path) -> None:
    """XSTACK-003 must fire for new_react_app missing pnpm-lock.yaml."""
    (tmp_path / "package.json").write_text('{"name":"app"}\n')
    (tmp_path / "package-lock.json").write_text("{}")
    result = run_all_checks(
        tmp_path,
        language="typescript",
        dod_type="new_react_app",
    )
    rule_ids = [f["rule_id"] for f in result.findings]
    assert "XSTACK-003" in rule_ids


def test_run_all_checks_xstack003_does_not_fire_for_frontend_site(
    tmp_path: Path,
) -> None:
    """XSTACK-003 must not fire for new_frontend_site — static sites are exempt."""
    (tmp_path / "package.json").write_text('{"dependencies":{"astro":"4"}}\n')
    (tmp_path / "astro.config.mjs").write_text("export default {}\n")
    (tmp_path / "package-lock.json").write_text("{}")
    result = run_all_checks(
        tmp_path,
        language="typescript",
        service_type="site",
        dod_type="new_frontend_site",
    )
    rule_ids = [f["rule_id"] for f in result.findings]
    assert "XSTACK-003" not in rule_ids


# ── Other check functions ─────────────────────────────────────────────────────


def test_check_readme_running_locally_flags_missing_uv_sync(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text(
        "# My Cog\nRun with python main.py\n",
    )
    findings = check_readme_running_locally(tmp_path, dod_type="new_cog")
    assert any("uv sync" in f["finding"] for f in findings)


def test_check_readme_running_locally_passes_for_cog(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text(
        "# My Cog\n"
        "## Running locally\n"
        "Prerequisites: Python 3.11, uv\n"
        "Install: uv sync --all-extras\n"
        "Pre-commit: uv run pre-commit install && uv run pre-commit run --all-files\n"
        "Run: uv run python -m my_cog\n"
        "Test: uv run pytest\n",
    )
    findings = check_readme_running_locally(tmp_path, dod_type="new_cog")
    assert findings == []


def test_check_split_package_identity_passes_when_names_match(tmp_path: Path) -> None:
    """No finding when install name and src package name match."""
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-cog"\n')
    (tmp_path / "src" / "my_cog").mkdir(parents=True)
    (tmp_path / "src" / "my_cog" / "__init__.py").write_text("")
    findings = check_split_package_identity(tmp_path)
    assert findings == []


def test_check_split_package_identity_flags_undocumented_split(tmp_path: Path) -> None:
    """Finding when install name differs from src package and neither doc mentions both."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "common-python-utils"\n'
    )
    (tmp_path / "src" / "mini_app_polis").mkdir(parents=True)
    (tmp_path / "src" / "mini_app_polis" / "__init__.py").write_text(
        '"""Package."""\n',
    )
    (tmp_path / "README.md").write_text(
        "# common-python-utils\nInstall this package.\n"
    )
    findings = check_split_package_identity(tmp_path)
    assert any(f["rule_id"] == "DOC-009" for f in findings)


# ── Shared library declaration ─────────────────────────────────────────────


def test_run_all_checks_react_app_without_shared_library_passes(
    tmp_path: Path,
) -> None:
    """A react-app with no shared library dep gets no XSTACK-001 finding."""
    (tmp_path / "package.json").write_text(
        '{"name": "app", "dependencies": {"react": "19"}}'
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "main.tsx").write_text("export const x = 1\n")

    result = run_all_checks(tmp_path, language="typescript")
    assert not [f for f in result.findings if f["rule_id"] == "XSTACK-001"]


# ── Category A: trigger cog exclusion ─────────────────────────────────────


def test_trigger_cog_skips_pipe008(tmp_path: Path) -> None:
    """PIPE-008 must not fire on trigger cogs (cog_subtype=trigger)."""
    src = tmp_path / "src" / "watcher_cog"
    src.mkdir(parents=True)
    (src / "main.py").write_text(
        "# uses repository_dispatch pattern\nrepository_dispatch = True\n"
    )

    result = run_all_checks(
        tmp_path,
        language="python",
        dod_type="new_cog",
        cog_subtype="trigger",
    )
    rule_ids = [f["rule_id"] for f in result.findings]
    assert "PIPE-008" not in rule_ids, "PIPE-008 must not fire on trigger cogs"


def test_retired_pattern_in_tests_not_flagged(tmp_path: Path) -> None:
    """Retired trigger patterns in tests/ must not trigger PIPE-008."""
    src = tmp_path / "src" / "my_cog"
    src.mkdir(parents=True)
    (src / "main.py").write_text("# clean source\n")

    tests = tmp_path / "tests" / "my_cog"
    tests.mkdir(parents=True)
    (tests / "test_trigger.py").write_text(
        'def test_retired():\n    pattern = "repository_dispatch"\n    assert pattern in old_config\n'
    )

    result = run_all_checks(
        tmp_path,
        language="python",
        dod_type="new_cog",
        cog_subtype="pipeline",
    )
    rule_ids = [f["rule_id"] for f in result.findings]
    assert "PIPE-008" not in rule_ids, (
        "PIPE-008 must not fire for retired patterns in test files"
    )


# ── Category B: same-repo deduplication ───────────────────────────────────


def test_cd010_supersedes_cd002_and_cd009() -> None:
    """When CD-010 fires, CD-002 and CD-009 findings should be dropped."""
    raw_findings: list[Finding] = [
        {
            "rule_id": "CD-010",
            "severity": "ERROR",
            "dimension": "cd_readiness",
            "finding": "Three-layer observability stack is absent.",
            "suggestion": "",
        },
        {
            "rule_id": "CD-002",
            "severity": "WARN",
            "dimension": "cd_readiness",
            "finding": "sentry-sdk not found in pyproject.toml.",
            "suggestion": "",
        },
        {
            "rule_id": "CD-009",
            "severity": "WARN",
            "dimension": "cd_readiness",
            "finding": "Hand-rolled logging detected.",
            "suggestion": "",
        },
        {
            "rule_id": "DOC-001",
            "severity": "ERROR",
            "dimension": "documentation_coverage",
            "finding": "README.md is absent.",
            "suggestion": "",
        },
    ]
    result = _deduplicate_same_repo_findings(raw_findings)
    rule_ids = [f["rule_id"] for f in result]
    assert "CD-010" in rule_ids, "CD-010 should be retained"
    assert "CD-002" not in rule_ids, "CD-002 should be dropped when CD-010 fires"
    assert "CD-009" not in rule_ids, "CD-009 should be dropped when CD-010 fires"
    assert "DOC-001" in rule_ids, "Unrelated findings should be retained"


def test_cd002_not_dropped_without_cd010() -> None:
    """CD-002 should NOT be dropped if CD-010 did not fire."""
    raw_findings: list[Finding] = [
        {
            "rule_id": "CD-002",
            "severity": "WARN",
            "dimension": "cd_readiness",
            "finding": "sentry-sdk not found.",
            "suggestion": "",
        },
    ]
    result = _deduplicate_same_repo_findings(raw_findings)
    assert len(result) == 1
    assert result[0]["rule_id"] == "CD-002"


# ── Evaluator.yaml / EvaluatorConfig integration ────────────────────────────


def _write_evaluator_yaml(root: Path, content: str = "type: pipeline-cog\n") -> None:
    (root / "evaluator.yaml").write_text(content)


def test_eval008_when_evaluator_yaml_absent(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# x\n")
    result = run_all_checks(tmp_path, language="python", dod_type="new_cog")
    assert any(f.get("rule_id") == "EVAL-008" for f in result.findings)


def test_eval008_not_emitted_when_evaluator_yaml_present(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# x\n")
    _write_evaluator_yaml(tmp_path)
    result = run_all_checks(tmp_path, language="python", dod_type="new_cog")
    assert not any(f.get("rule_id") == "EVAL-008" for f in result.findings)


def test_eval008_when_evaluator_yaml_does_not_parse(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# x\n")
    _write_evaluator_yaml(
        tmp_path,
        "type: api-service\nexemptions:\n  - rule: API-006\n"
        '    reason: "declare ForeignKey("users.id") here"\n',
    )
    result = run_all_checks(tmp_path, language="python", dod_type="new_cog")
    eval008 = [f for f in result.findings if f.get("rule_id") == "EVAL-008"]
    assert len(eval008) == 1
    assert "does not parse at line 4" in eval008[0]["finding"]


def test_eval008_when_evaluator_yaml_has_no_type(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# x\n")
    _write_evaluator_yaml(tmp_path, "exemptions: []\n")
    result = run_all_checks(tmp_path, language="python", dod_type="new_cog")
    assert any(
        f.get("rule_id") == "EVAL-008" and "declares no type" in f["finding"]
        for f in result.findings
    )


def test_deferred_finding_has_info_and_flag(tmp_path: Path) -> None:
    """Deferrals downgrade severity to INFO and set deferred=True on findings."""
    cfg = _attach_catalog(
        EvaluatorConfig(
            repo_type="pipeline-cog",
            deferral_ids=["DOC-001"],
            deferral_reasons={"DOC-001": "scheduled"},
        )
    )
    # No README → DOC-001 would normally ERROR/WARN from check_readme
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
    )
    doc = [f for f in result.findings if f.get("rule_id") == "DOC-001"]
    assert doc, "expected a DOC-001 finding"
    assert all(f.get("severity") == "INFO" for f in doc)
    assert all(f.get("deferred") is True for f in doc)


def _with_severity(rule_id: str, severity: str) -> dict[str, dict]:
    catalog = {k: dict(v) for k, v in _TEST_RULE_CATALOG.items()}
    catalog[rule_id]["severity"] = severity
    return catalog


def test_a_finding_takes_its_rules_catalog_severity(tmp_path: Path) -> None:
    """A rule lowered in the catalog is lowered in every finding.

    check_readme reports a missing README at ERROR; the catalog says WARN,
    and the catalog is what the finding carries.
    """
    cfg = _attach_catalog(EvaluatorConfig(repo_type="pipeline-cog"))
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
        rule_catalog=_with_severity("DOC-001", "WARN"),
    )
    doc = [f for f in result.findings if f.get("rule_id") == "DOC-001"]
    assert doc, "expected a DOC-001 finding"
    assert {f["severity"] for f in doc} == {"WARN"}


def test_a_deferral_still_applies_below_the_catalog_severity(tmp_path: Path) -> None:
    cfg = _attach_catalog(
        EvaluatorConfig(
            repo_type="pipeline-cog",
            deferral_ids=["DOC-001"],
            deferral_reasons={"DOC-001": "scheduled"},
        )
    )
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
        rule_catalog=_with_severity("DOC-001", "WARN"),
    )
    doc = [f for f in result.findings if f.get("rule_id") == "DOC-001"]
    assert doc and {f["severity"] for f in doc} == {"INFO"}


@pytest.mark.parametrize(
    ("emitted", "catalog", "expected"),
    [
        ("ERROR", "WARN", "WARN"),
        ("CRITICAL", "ERROR", "ERROR"),
        ("ERROR", "INFO", "INFO"),
        ("INFO", "ERROR", "INFO"),
        ("WARN", "WARN", "WARN"),
        ("SUCCESS", "ERROR", "SUCCESS"),
        ("ERROR", None, "ERROR"),
        ("ERROR", "", "ERROR"),
        ("ERROR", "bogus", "ERROR"),
    ],
)
def test_capped_severity(emitted: str, catalog: str | None, expected: str) -> None:
    assert capped_severity(emitted, catalog) == expected


def test_evaluator_config_trigger_cog_skips_pipeline_rules(tmp_path: Path) -> None:
    cfg = _attach_catalog(EvaluatorConfig(repo_type="trigger-cog"))
    src = tmp_path / "src" / "watcher"
    src.mkdir(parents=True)
    (src / "main.py").write_text("repository_dispatch = True\n")
    _write_evaluator_yaml(tmp_path)
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
    )
    pipe = {"PIPE-008", "PIPE-011", "PIPE-016", "PIPE-017", "PIPE-018"}
    hit = {f["rule_id"] for f in result.findings} & pipe
    assert not hit, f"pipeline rules should not fire for trigger-cog: {hit}"


def test_evaluator_config_shared_library_no_cd002_test001_py006_violations(
    tmp_path: Path,
) -> None:
    """Catalog-derived skips prevent WARN/ERROR on rules not applicable to shared-library."""
    cfg = _attach_catalog(EvaluatorConfig(repo_type="shared-library"))
    _write_evaluator_yaml(tmp_path)
    (tmp_path / "README.md").write_text("# lib\n")
    (tmp_path / "CHANGELOG.md").write_text("# c\n")
    (tmp_path / ".releaserc.json").write_text("{}")
    src = tmp_path / "src" / "mylib"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("")
    # Deliberately omit sentry-sdk — would be CD-002 without the exception
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="x"\nversion="0.1.0"\nrequires-python=">=3.11"\n'
        'dependencies = []\n[build-system]\nrequires = ["hatchling"]\n'
        'build-backend = "hatchling.build"\n[tool.uv]\n[tool.ruff]\nline-length = 88\n'
    )
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
    )
    bad = {
        f["rule_id"]
        for f in result.findings
        if f["rule_id"] in ("CD-002", "TEST-001")
        and f.get("severity") in ("WARN", "ERROR")
    }
    assert not bad, f"unexpected violations: {bad}"


def test_evaluator_config_pipeline_logger_primitive_skips_cd009_violation(
    tmp_path: Path,
) -> None:
    cfg = _attach_catalog(
        EvaluatorConfig(
            repo_type="pipeline-cog",
            traits=["logger-primitive"],
        )
    )
    _write_evaluator_yaml(tmp_path)
    (tmp_path / "README.md").write_text("# p\ninput\noutput\n")
    (tmp_path / "CHANGELOG.md").write_text("# c\n")
    (tmp_path / ".releaserc.json").write_text("{}")
    src = tmp_path / "src" / "pipe"
    src.mkdir(parents=True)
    (src / "main.py").write_text(
        "import logging\nlogging.getLogger(__name__).info('x')\n"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="x"\nversion="0.1.0"\nrequires-python=">=3.11"\n'
        'dependencies = ["sentry-sdk"]\n[build-system]\nrequires = ["hatchling"]\n'
        'build-backend = "hatchling.build"\n[tool.uv]\n[tool.ruff]\nline-length = 88\n'
    )
    result = run_all_checks(
        tmp_path,
        language="python",
        evaluator_config=cfg,
    )
    cd009_bad = [
        f
        for f in result.findings
        if f.get("rule_id") == "CD-009" and f.get("severity") in ("WARN", "ERROR")
    ]
    assert not cd009_bad


def _eval_003_api(fake_response: dict) -> object:
    """A real client whose GET /v1/evaluations answers with these rows.

    Each row is completed to a full evaluation row, the shape the API
    returns and the client validates. Ids that are not UUIDs — the
    readable ones these tests use — stand in for one, derived from them. A
    rule is attributed through ``violation_id``, the only rule field an
    evaluation row has.
    """
    import uuid

    import api_fakes

    rows = []
    for raw in fake_response["data"]:
        row = dict(raw)
        if "id" in row:
            try:
                uuid.UUID(str(row["id"]))
            except ValueError:
                row["id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, str(row["id"])))
        rows.append(api_fakes.row(**row))
    return api_fakes.api(get=MagicMock(return_value=api_fakes.rows(*rows)))


def test_check_eval_003_flags_untagged_finding() -> None:
    """A finding with no rule_id field flags EVAL-003.

    Ground truth for "is this finding attributed to a rule?" is the
    rule_id column, not a regex match on the finding text. A finding
    emitted without rule_id set (or with the CHECKER sentinel) is an
    orphan — no rule owns it.
    """
    fake_response = {
        "data": [
            {
                "id": 1,
                "finding": "Something is wrong but we won't say what rule",
                "severity": "WARN",
                "suggestion": "A sufficiently long remediation string that passes the length check easily.",
                "standards_version": "4.0.0",
                "run_id": "x",
                # rule_id intentionally absent
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert any(
        f["rule_id"] == "EVAL-003" and "not tagged with a rule_id" in f["finding"]
        for f in findings
    )


def test_check_eval_003_accepts_tagged_finding_without_rule_id_in_text() -> None:
    """A finding with rule_id set on the row does NOT flag EVAL-003,
    even if the finding text does not repeat the rule ID inline.

    Regression guard: matching the finding text for a rule-ID pattern
    would fire on correctly-tagged findings like
    "docs/decisions/ exists but no ADR-NNNN-*.md files were found."
    (rule_id="DOC-005"). The check looks at the rule_id field directly,
    so these pass.
    """
    fake_response = {
        "data": [
            {
                "id": 100,
                "violation_id": "DOC-005",
                "finding": "docs/decisions/ exists but no ADR-NNNN-*.md files were found.",
                "severity": "WARN",
                "suggestion": "Create a first ADR or remove the empty docs/decisions directory.",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_skips_checker_infrastructure_errors() -> None:
    """CHECKER-sentinel findings (emitted when a check itself raised) are
    infrastructure errors with no owning rule by design. EVAL-003 should
    not grade them as orphans."""
    fake_response = {
        "data": [
            {
                "id": 200,
                "violation_id": "CHECKER",
                "finding": "Check check_foo raised an unexpected error: boom",
                "severity": "WARN",
                "suggestion": "Investigate the checker itself.",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_skips_run_status_rows() -> None:
    """A STATUS row says a repo was not assessed or not evaluated. It is a
    statement about the run, not a finding against a rule, and has no rule
    to be tagged with — which is what EVAL-003 reported on 2026-10-04."""
    fake_response = {
        "data": [
            {
                "id": 300,
                "violation_id": "STATUS",
                "finding": "wiki-curator-cog was not assessed against the LLM "
                "checks for standards v7.13.0: the LLM assessment failed.",
                "severity": "WARN",
                "suggestion": "See this run's llm_assessment_failed detail, fix "
                "the cause, and run the LLM sweep again.",
                "standards_version": "7.13.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_accepts_short_but_clear_finding() -> None:
    """Short-but-actionable findings should not be flagged for length alone.

    The legacy ≤60-char length check was removed in 2026-04. A concise
    finding like "PY-001 bad" still isn't flagged for length (even though
    it's arguably too terse to be useful — we accept that trade-off to
    avoid false positives on legitimate short findings like "Layer 1
    missing: no HEALTHCHECKS_URL env var or healthchecks.io ping").
    Remediation coverage (below) still catches under-specified findings.
    """
    fake_response = {
        "data": [
            {
                "id": 2,
                "finding": "PY-001 bad",  # has rule id
                "severity": "WARN",
                "suggestion": "A sufficiently long remediation string here.",
                "standards_version": "4.0.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert not any("too short" in f["finding"] for f in findings)
    assert not any("finding_text too short" in f["finding"] for f in findings)


def test_check_eval_003_skips_info_severity_dispatcher_findings() -> None:
    """INFO-severity rows (dispatcher meta) are not graded.

    Skipped: / deferred / downgraded notes emitted by the deterministic
    dispatcher carry severity INFO and are intentionally short,
    rule-ID-free, and remediation-free. Regression guard for the
    2026-04 Introspection noise spike.
    """
    fake_response = {
        "data": [
            {
                "id": 10,
                "finding": "Skipped: Exempted by trait: logger-primitive",
                "severity": "INFO",
                "suggestion": "",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
            {
                "id": 11,
                "finding": "Run completed successfully.",
                "severity": "SUCCESS",
                "suggestion": "",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_skips_skipped_prefix_even_at_warn() -> None:
    """Belt-and-suspenders: "Skipped:"-prefixed rows are dropped even if
    severity somehow arrives as WARN (defensive — catches future
    dispatcher bugs where a skip note leaks through with the wrong
    severity)."""
    fake_response = {
        "data": [
            {
                "id": 20,
                "finding": "Skipped: Evaluator false positive — check_foo mismatch",
                "severity": "WARN",
                "suggestion": "",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_does_not_grade_its_own_prior_emissions() -> None:
    """EVAL-003 must not recursively grade its own stored findings."""
    fake_response = {
        "data": [
            {
                "id": 30,
                "violation_id": "EVAL-003",
                "finding": "Finding xyz violates EVAL-003: no rule ID reference",
                "severity": "WARN",
                "suggestion": "",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_passes_well_formed_finding() -> None:
    fake_response = {
        "data": [
            {
                "id": 3,
                "violation_id": "PY-011",
                "finding": "PY-011: Module names in the snake_case directory use camelCase — inconsistent with PEP 8 and the repo's convention.",
                "severity": "WARN",
                "suggestion": "Rename the affected modules to snake_case per PY-011. Update imports across the codebase.",
                "standards_version": "4.0.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_accepts_concise_but_actionable_remediation() -> None:
    """Long findings with concise actionable remediation should pass.

    Regression guard for false positives where EVAL-003 required
    remediation length to be >=50% of finding length.
    """
    fake_response = {
        "data": [
            {
                "id": "cc10cd52-ff5e-4808-9ef2-440bb0a1e17c",
                "violation_id": "EVAL-007",
                "finding": (
                    "Rule CD-004 is a deterministic checkable rule in the catalog "
                    "but is not registered in evaluator-cog's deterministic package "
                    "(no CHECK_ID constant, _run() call, or _mark_checked() "
                    "reference found in any module under "
                    "evaluator_cog/engine/deterministic/)."
                ),
                "severity": "WARN",
                "suggestion": (
                    "Add a check function for CD-004 and register it via "
                    '_run(check_fn, "CD-004") or declare CHECK_ID = "CD-004".'
                ),
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert findings == []


def test_check_eval_003_flags_trivially_short_remediation() -> None:
    """Very short remediation text should still be flagged."""
    fake_response = {
        "data": [
            {
                "id": "short-remediation-row",
                "violation_id": "API-004",
                "finding": "API routes are missing the required /v1 prefix in several endpoints.",
                "severity": "WARN",
                "suggestion": "Fix this.",
                "standards_version": "4.1.0",
                "run_id": "x",
            },
        ],
    }

    with patch(
        "mini_app_polis.api.KaianoApiClient.from_env",
        return_value=_eval_003_api(fake_response),
    ):
        findings = check_eval_003()

    assert any("remediation too short" in f["finding"] for f in findings)


def test_check_eval_007_flags_unimplemented_rules() -> None:
    """A rule in the catalog with no matching CHECK_ID constant fires EVAL-007."""
    catalog = {
        "MADE-UP-999": {"applies_to": ["all"], "modifies": [], "status": "requirement"},
    }
    findings = check_eval_007(rule_catalog=catalog)
    assert any(
        f["rule_id"] == "EVAL-007"
        and "MADE-UP-999" in f["finding"]
        and "not registered" in f["finding"]
        for f in findings
    )


def test_check_eval_007_skips_llm_routed_rules() -> None:
    """LLM-routed rules are handled in engine/llm.py and must not be
    flagged as unimplemented by EVAL-007 just because they have no
    deterministic CHECK_ID constant."""
    catalog = {
        "LLM-ONLY-001": {
            "applies_to": ["all"],
            "modifies": [],
            "status": "requirement",
            "check_mode": "llm",
        },
        "DET-MISSING-002": {
            "applies_to": ["all"],
            "modifies": [],
            "status": "requirement",
            "check_mode": "deterministic",
        },
    }
    findings = check_eval_007(rule_catalog=catalog)
    # LLM rule must not appear as unimplemented
    assert not any("LLM-ONLY-001" in f["finding"] for f in findings)
    # Deterministic rule without CHECK_ID must still be flagged
    assert any("DET-MISSING-002" in f["finding"] for f in findings)


def test_check_eval_007_no_catalog_returns_empty() -> None:
    assert check_eval_007(rule_catalog=None) == []
    assert check_eval_007(rule_catalog={}) == []


def test_check_eval_007_flags_major_version_skew() -> None:
    catalog = {
        "DOC-001": {"applies_to": ["all"], "modifies": [], "status": "requirement"}
    }
    findings = check_eval_007(
        rule_catalog=catalog,
        current_standards_version="5.0.0",
        evaluator_standards_version="4.3.1",
    )
    assert any("major version skew" in f["finding"] for f in findings)


def test_check_eval_007_scans_whole_deterministic_package() -> None:
    """Regression test for the post-split scan bug.

    Prior to the deterministic.py → package split, check_eval_007 called
    inspect.getsource on its own module, which read only introspection.py.
    After the split, this collected just the three CHECK_IDs that live in
    introspection.py (EVAL-003, MONO-003, EVAL-007) and falsely flagged
    every rule implemented elsewhere in the package as unimplemented —
    producing ~100 false-positive drift findings per run.

    This test seeds the catalog with rules registered via each of the
    three implementation patterns, across multiple files, and asserts
    none are flagged as unimplemented:
      - CHECK_ID constant in python.py (PY-001, PY-008)
      - CHECK_ID constant in api.py (API-001)
      - _run() call in runner.py (API-004)
      - _mark_checked() call in runner.py (PY-002, VER-005, CD-002)
    """
    catalog = {
        rid: {
            "applies_to": ["all"],
            "modifies": [],
            "status": "requirement",
            "check_mode": "deterministic",
        }
        for rid in (
            "PY-001",
            "PY-008",
            "PY-002",
            "API-001",
            "API-004",
            "VER-005",
            "CD-002",
        )
    }
    findings = check_eval_007(rule_catalog=catalog)
    unimplemented = [
        f for f in findings if "not registered" in str(f.get("finding", ""))
    ]
    assert unimplemented == [], (
        "Expected all seeded rules to be detected as implemented "
        "across the deterministic package; got false drift for: "
        f"{[f['finding'][:80] for f in unimplemented]}"
    )


@pytest.mark.parametrize(
    ("repo_type", "language", "expected"),
    [
        ("pipeline-cog", "python", "new_cog"),
        ("trigger-cog", "python", "new_cog"),
        ("api-service", "python", "new_fastapi_service"),
        ("api-service", "typescript", "new_hono_service"),
        ("shared-library", "python", None),
        ("static-site", "typescript", "new_frontend_site"),
        ("react-app", "typescript", "new_react_app"),
        ("standards-repo", "python", None),
    ],
)
def test_type_to_dod_mapping(
    repo_type: str,
    language: str,
    expected: str | None,
) -> None:
    assert _type_to_dod(repo_type, language) == expected


# --------------------------------------------------------------------------
# SEC-007 — automated dependency updates
# --------------------------------------------------------------------------


def _sec007_repo(tmp_path, *, files: dict[str, str]):
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return tmp_path


_GOOD = """version: 2
updates:
  - package-ecosystem: "uv"
    directory: "/"
    schedule: {interval: "weekly"}
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule: {interval: "weekly"}
"""


def test_sec_007_passes_when_every_used_ecosystem_is_covered(tmp_path) -> None:
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "pyproject.toml": "[project]\nname='x'\n",
            "uv.lock": "",
            ".github/workflows/ci.yml": "name: CI\n",
            ".github/dependabot.yml": _GOOD,
        },
    )
    assert check_sec_007(repo) == []


def test_sec_007_reports_a_missing_config(tmp_path) -> None:
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={"pyproject.toml": "[project]\nname='x'\n", "uv.lock": ""},
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "No .github/dependabot.yml" in findings[0]["finding"]


def test_sec_007_catches_the_half_configured_case(tmp_path) -> None:
    """Covering only Actions is the shape a half-finished config takes.

    Actions is the easiest ecosystem to declare, so a config that stops
    there is the common way this rule gets passed without being met —
    the repo's real exposure is its dependency tree, which stays manual.
    """
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "package.json": '{"name":"x","dependencies":{"astro":"^5.0.0"}}',
            ".github/workflows/ci.yml": "name: CI\n",
            ".github/dependabot.yml": (
                "version: 2\n"
                "updates:\n"
                '  - package-ecosystem: "github-actions"\n'
                '    directory: "/"\n'
                '    schedule: {interval: "weekly"}\n'
            ),
        },
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "does not cover JavaScript" in findings[0]["finding"]
    assert "github-actions" in findings[0]["finding"]


def test_sec_007_a_terraform_lock_means_terraform(tmp_path) -> None:
    """Provider versions go stale too; covering only Actions leaves them manual."""
    from evaluator_cog.engine.deterministic.security import check_sec_007

    actions_only = (
        "version: 2\n"
        "updates:\n"
        '  - package-ecosystem: "github-actions"\n'
        '    directory: "/"\n'
        '    schedule: {interval: "weekly"}\n'
    )
    repo = _sec007_repo(
        tmp_path,
        files={
            ".terraform.lock.hcl": 'provider "registry.terraform.io/hashicorp/aws" {}\n',
            ".github/workflows/terraform.yml": "name: terraform\n",
            ".github/dependabot.yml": actions_only,
        },
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "does not cover Terraform" in findings[0]["finding"]

    (repo / ".github/dependabot.yml").write_text(
        actions_only
        + '  - package-ecosystem: "terraform"\n'
        + '    directory: "/"\n'
        + '    schedule: {interval: "weekly"}\n'
    )
    assert check_sec_007(repo) == []


def test_sec_007_accepts_any_tool_that_delivers_updates(tmp_path) -> None:
    """The rule is that updates arrive, not which tool delivers them."""
    from evaluator_cog.engine.deterministic.security import check_sec_007

    for eco in ("npm", "pnpm", "yarn"):
        repo = _sec007_repo(
            tmp_path / eco,
            files={
                "package.json": '{"name":"x","devDependencies":{"vitest":"^3"}}',
                ".github/dependabot.yml": (
                    f'version: 2\nupdates:\n  - package-ecosystem: "{eco}"\n'
                    '    directory: "/"\n'
                ),
            },
        )
        assert check_sec_007(repo) == [], eco


def test_sec_007_a_version_only_package_json_is_not_javascript(tmp_path) -> None:
    """Regression: the .github repo keeps a package.json only because
    semantic-release needs a version file (VER-003). No dependencies means
    nothing for an npm updater to do, so Actions-only coverage is complete."""
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "package.json": '{"name":"x","version":"3.3.0","private":true}',
            ".github/workflows/ci.yml": "name: CI\n",
            ".github/dependabot.yml": (
                "version: 2\n"
                "updates:\n"
                '  - package-ecosystem: "github-actions"\n'
                '    directory: "/"\n'
            ),
        },
    )
    assert check_sec_007(repo) == []


def test_sec_007_a_lockfile_is_javascript_whatever_the_manifest_says(
    tmp_path,
) -> None:
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "package.json": '{"name":"x"}',
            "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
            ".github/workflows/ci.yml": "name: CI\n",
            ".github/dependabot.yml": (
                "version: 2\n"
                "updates:\n"
                '  - package-ecosystem: "github-actions"\n'
                '    directory: "/"\n'
            ),
        },
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "does not cover JavaScript" in findings[0]["finding"]


def test_sec_007_an_unparseable_package_json_counts_as_javascript(tmp_path) -> None:
    """Unreadable is not evidence of empty."""
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "package.json": "{not json",
            ".github/dependabot.yml": (
                'version: 2\nupdates:\n  - package-ecosystem: "github-actions"\n'
                '    directory: "/"\n'
            ),
        },
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "does not cover JavaScript" in findings[0]["finding"]


def test_sec_007_reports_an_unparseable_config(tmp_path) -> None:
    """A config GitHub cannot parse is inert — nothing fails, updates
    simply never arrive, which is worse than not having one."""
    from evaluator_cog.engine.deterministic.security import check_sec_007

    repo = _sec007_repo(
        tmp_path,
        files={
            "pyproject.toml": "[project]\nname='x'\n",
            ".github/dependabot.yml": "version: 2\nupdates: [oops\n",
        },
    )
    findings = check_sec_007(repo)
    assert len(findings) == 1
    assert "could not be parsed" in findings[0]["finding"]


def test_sec_007_is_silent_when_there_is_nothing_to_update(tmp_path) -> None:
    from evaluator_cog.engine.deterministic.security import check_sec_007

    assert check_sec_007(_sec007_repo(tmp_path, files={"README.md": "# x"})) == []


# ------------------------------------------------- CD-025 / CD-026 / VER-009


def _repo_with_ci(tmp_path: Path, ci_yaml: str) -> Path:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    (wf / "ci.yml").write_text(ci_yaml)
    return tmp_path


_GATED = """
on:
  push:
    branches: [main]
jobs:
  security:
    uses: org/.github/.github/workflows/security.yml@v2
  test:
    runs-on: ubuntu-latest
  release:
    needs: [test, security]
    runs-on: ubuntu-latest
"""

_UNGATED = _GATED.replace("needs: [test, security]", "needs: test")


def test_cd_025_passes_when_release_needs_security(tmp_path) -> None:
    assert check_release_gated_on_security(_repo_with_ci(tmp_path, _GATED)) == []


def test_cd_025_flags_a_release_that_ignores_the_security_job(tmp_path) -> None:
    """website-astro-software shipped like this: security ran, gated nothing."""
    findings = check_release_gated_on_security(_repo_with_ci(tmp_path, _UNGATED))
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "CD-025"
    assert findings[0]["severity"] == "ERROR"


def test_cd_025_silent_without_both_jobs(tmp_path) -> None:
    """No security job means nothing to gate on — CD-025 has no opinion."""
    only_test = "on:\n  push:\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
    assert check_release_gated_on_security(_repo_with_ci(tmp_path, only_test)) == []


def test_cd_025_silent_without_a_ci_file(tmp_path) -> None:
    assert check_release_gated_on_security(tmp_path) == []


def test_cd_026_accepts_the_canonical_job_set(tmp_path) -> None:
    assert check_canonical_ci_job_names(_repo_with_ci(tmp_path, _GATED)) == []


def test_cd_026_accepts_an_evaluate_job(tmp_path) -> None:
    """`evaluate` is a stage, not a non-canonical name.

    Every repo asks for its own conformance evaluation on release, by
    calling the shared workflow. Before this was in the set, fifteen repos
    carried the same WARN for the same reason — which is a rule that has
    fallen behind its architecture rather than fifteen mistakes.
    """
    with_evaluate = _GATED + (
        "  evaluate:\n"
        "    needs: release\n"
        "    uses: org/.github/.github/workflows/evaluate.yml@v3\n"
    )
    assert check_canonical_ci_job_names(_repo_with_ci(tmp_path, with_evaluate)) == []


def test_cd_026_accepts_a_deploy_job(tmp_path) -> None:
    """`deploy` is the stage between release and evaluate for a Lambda cog.

    evaluator-cog and deejay-cog both carry it, calling the shared
    lambda-deploy.yml, and this check must not flag either.
    """
    with_deploy = _GATED + (
        "  deploy:\n"
        "    needs: release\n"
        "    uses: org/.github/.github/workflows/lambda-deploy.yml@v3\n"
        "  evaluate:\n"
        "    needs: deploy\n"
        "    uses: org/.github/.github/workflows/evaluate.yml@v3\n"
    )
    assert check_canonical_ci_job_names(_repo_with_ci(tmp_path, with_deploy)) == []


def test_cd_026_flags_a_non_canonical_work_job(tmp_path) -> None:
    findings = check_canonical_ci_job_names(
        _repo_with_ci(tmp_path, _GATED.replace("  test:", "  build:"))
    )
    assert len(findings) == 1
    assert "build" in findings[0]["finding"]
    assert findings[0]["dimension"] == "structural_conformance"


def test_cd_026_skips_reusable_workflows(tmp_path) -> None:
    """A workflow_call file names its jobs for its callers, not for us."""
    reusable = (
        "on:\n  workflow_call:\njobs:\n  security-python:\n    runs-on: ubuntu-latest\n"
    )
    assert check_canonical_ci_job_names(_repo_with_ci(tmp_path, reusable)) == []


def _repo_with_releaserc(tmp_path: Path, message: str | None) -> Path:
    plugins: list = ["@semantic-release/commit-analyzer"]
    if message is not None:
        plugins.append(["@semantic-release/git", {"message": message}])
    (tmp_path / ".releaserc.json").write_text(
        json.dumps({"branches": ["main"], "plugins": plugins})
    )
    return tmp_path


def test_ver_009_accepts_the_canonical_message(tmp_path) -> None:
    msg = "chore(release): ${nextRelease.version} [skip ci]\n\n${nextRelease.notes}"
    assert check_release_commit_message(_repo_with_releaserc(tmp_path, msg)) == []


def test_ver_009_accepts_skip_actions(tmp_path) -> None:
    # Cloudflare Pages sites: stops Actions, but Pages still builds the commit.
    msg = (
        "chore(release): ${nextRelease.version} [skip actions]\n\n${nextRelease.notes}"
    )
    assert check_release_commit_message(_repo_with_releaserc(tmp_path, msg)) == []


def test_ver_009_flags_missing_skip_ci(tmp_path) -> None:
    msg = "chore(release): ${nextRelease.version}\n\n${nextRelease.notes}"
    findings = check_release_commit_message(_repo_with_releaserc(tmp_path, msg))
    assert len(findings) == 1
    assert "[skip ci]" in findings[0]["finding"]


def test_ver_009_flags_missing_notes(tmp_path) -> None:
    msg = "chore(release): ${nextRelease.version} [skip ci]"
    findings = check_release_commit_message(_repo_with_releaserc(tmp_path, msg))
    assert len(findings) == 1
    assert "nextRelease.notes" in findings[0]["finding"]


def test_ver_009_flags_both_when_both_are_missing(tmp_path) -> None:
    findings = check_release_commit_message(
        _repo_with_releaserc(tmp_path, "chore(release): ${nextRelease.version}")
    )
    assert len(findings) == 2


def test_ver_009_silent_without_the_git_plugin(tmp_path) -> None:
    """No commit back means no release commit to annotate."""
    assert check_release_commit_message(_repo_with_releaserc(tmp_path, None)) == []


def test_ver_009_leaves_the_absent_config_to_ver_003(tmp_path) -> None:
    assert check_release_commit_message(tmp_path) == []


# ─────────────────────────────────────────────
# CFG-001 / CFG-002 — computed Settings attributes
# ─────────────────────────────────────────────


def _repo_with_settings(tmp_path: Path, config_src: str, usage_src: str) -> Path:
    pkg = tmp_path / "src" / "svc"
    pkg.mkdir(parents=True)
    (pkg / "config.py").write_text(config_src)
    (pkg / "usage.py").write_text(usage_src)
    return tmp_path


_COMPUTED_SETTINGS = """
import functools

from pydantic import computed_field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    GH_TOKEN: str | None = None

    @property
    def gh_token(self) -> str | None:
        return self.GH_TOKEN

    @functools.cached_property
    def cached_token(self) -> str | None:
        return self.GH_TOKEN

    @computed_field(return_type=str)
    def computed_token(self) -> str | None:
        return self.GH_TOKEN
"""


def test_cfg_001_accepts_computed_settings_attributes(tmp_path: Path) -> None:
    """A @property / @cached_property / @computed_field is a real attribute.

    api-kaianolevine-com resolves GITHUB_DASHBOARD_TOKEN, GH_TOKEN and
    GITHUB_TOKEN behind one `github_dashboard_token` property; reading it
    was reported as an undeclared field on every run.
    """
    repo = _repo_with_settings(
        tmp_path,
        _COMPUTED_SETTINGS,
        "from .config import settings\n"
        "a = settings.gh_token\n"
        "b = settings.cached_token\n"
        "c = settings.computed_token\n"
        'd = getattr(settings, "gh_token")\n',
    )
    assert check_settings_field_consistency(repo) == []


def test_cfg_001_still_flags_an_undeclared_attribute(tmp_path: Path) -> None:
    repo = _repo_with_settings(
        tmp_path,
        _COMPUTED_SETTINGS,
        "from .config import settings\n\nx = settings.nonexistent_token\n",
    )
    findings = check_settings_field_consistency(repo)
    assert [f["rule_id"] for f in findings] == ["CFG-001"]
    assert "nonexistent_token" in findings[0]["finding"]


def test_cfg_002_does_not_treat_a_property_as_settable(tmp_path: Path) -> None:
    """CFG-002 asks what the environment can set, which a property cannot.

    ``computed_token`` is a real attribute — CFG-001 accepts reading it —
    but nothing in the environment can assign it, so an .env.example key
    of that name is still an undeclared key and must be reported.
    """
    repo = _repo_with_settings(tmp_path, _COMPUTED_SETTINGS, "")
    (repo / ".env.example").write_text("GH_TOKEN=\nCOMPUTED_TOKEN=\n")
    findings = check_env_example_settings_parity(repo)
    assert [f["rule_id"] for f in findings] == ["CFG-002"]
    assert "COMPUTED_TOKEN" in findings[0]["finding"]


def test_cfg_002_still_honours_the_external_tooling_marker(tmp_path: Path) -> None:
    """transcription-cog's KAIANO_API_BASE_URL_DEV shape."""
    repo = _repo_with_settings(tmp_path, _COMPUTED_SETTINGS, "")
    (repo / ".env.example").write_text(
        "# external tooling: read by common-python-utils.\n"
        "# The second comment line must not cancel the marker.\n"
        "SOMETHING_ELSE=\n"
    )
    assert check_env_example_settings_parity(repo) == []
