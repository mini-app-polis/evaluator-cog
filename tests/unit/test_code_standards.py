"""CODE- coding standards in the LLM conformance pass.

The owner's portable coding standards compile into the standards catalog
beside the fleet's rules, as CODE-NNN rules from coding-standards/. Nothing
here names them: the evaluator reads them from the catalog like any other
rule. These pin that a CODE- rule routed to the LLM reaches the prompt and
comes back as a finding under its own id, that the catalog's scope and the
repository's exemptions still apply to it, and that the deterministic pass
sends nothing to a model.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import api_fakes
import evaluator_cog.flows.conformance as conf_mod
from evaluator_cog.engine.evaluator_config import load_evaluator_config
from evaluator_cog.flows.conformance import (
    RunContext,
    _evaluate_service_deterministic,
    _fetch_full_rule_catalog,
    _fetch_standards_for_service,
    _run_standalone_conformance,
)


def _code_rule(rule_id: str, *, applies_to, check_mode="llm", **extra) -> dict:
    """A CODE- rule as ecosystem-standards compiles it."""
    marker = "LLM CHECK." if check_mode == "llm" else "DETERMINISTIC CHECK."
    rule = {
        "id": rule_id,
        "domain": "coding",
        "file": "coding-standards/general.yaml",
        "title": f"{rule_id} title",
        "status": "convention",
        "dimension": "structural_conformance",
        "severity": "WARN",
        "description": "What the rule asks for.",
        "checkable": True,
        "check_notes": f"{marker}\nHow to check {rule_id}.",
        "applies_to": applies_to,
        "modifies": [],
        "check_mode": check_mode,
    }
    rule.update(extra)
    return rule


#: A catalog shaped like the compiled one: a fleet rule and CODE- rules.
CATALOG = {
    "version": "9.1.0",
    "rule_count": 6,
    "schema": {},
    "rules": [
        {
            "id": "DOC-006",
            "domain": "documentation",
            "file": "standards/documentation.yaml",
            "title": "Docstrings",
            "status": "convention",
            "dimension": "documentation_coverage",
            "severity": "WARN",
            "checkable": True,
            "check_notes": "LLM CHECK.\nRead the public functions.",
            "applies_to": ["all"],
            "modifies": [],
            "check_mode": "llm",
        },
        # In scope everywhere, routed to the LLM, narrowed by path.
        _code_rule("CODE-001", applies_to=["all"], paths=["src/**/*.py"]),
        # Scoped by the catalog to another repo type.
        _code_rule("CODE-002", applies_to=["api-service"]),
        # Exempted by the repository's evaluator.yaml.
        _code_rule("CODE-003", applies_to=["all"]),
        # Routed to the deterministic engine.
        _code_rule("CODE-004", applies_to=["all"], check_mode="deterministic"),
        # Not checkable: never assessed.
        _code_rule("CODE-005", applies_to=["all"], checkable=False),
    ],
}

SERVICE = {"id": "test-repo", "type": "pipeline-cog", "language": "python"}


def _repo() -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "README.md").write_text("# Test repo\n")
    (root / "evaluator.yaml").write_text(
        "type: pipeline-cog\n"
        "exemptions:\n"
        "  - rule: CODE-003\n"
        "    reason: does not apply here\n"
    )
    return root


def _ctx() -> RunContext:
    ctx = RunContext()
    ctx.catalog = CATALOG
    return ctx


def test_the_rule_catalog_carries_each_rules_severity() -> None:
    """The runner caps findings at it; without it, a check's literal wins."""
    catalog = _fetch_full_rule_catalog(ctx=_ctx())
    assert catalog["DOC-006"]["severity"] == "WARN"
    assert catalog["CODE-004"]["severity"] == "WARN"


def test_a_check_reporting_error_is_capped_at_its_catalog_warn() -> None:
    """TEST-011's check says ERROR; its catalog entry says WARN, and wins."""
    from evaluator_cog.engine.deterministic.runner import run_all_checks

    ctx = RunContext()
    ctx.catalog = {
        "version": "9.1.0",
        "rule_count": 1,
        "schema": {},
        "rules": [
            {
                "id": "TEST-011",
                "domain": "testing",
                "file": "standards/testing.yaml",
                "title": "Mock verification required",
                "status": "requirement",
                "dimension": "testing_coverage",
                "severity": "WARN",
                "checkable": True,
                "check_notes": "DETERMINISTIC CHECK.\nFind unverified mocks.",
                "applies_to": ["all"],
                "modifies": [],
                "check_mode": "deterministic",
            }
        ],
    }
    root = _repo()
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text(
        "from unittest.mock import MagicMock\n\n\n"
        "def test_unverified():\n"
        "    m = MagicMock()\n"
        "    m.go()\n"
    )
    rule_catalog = _fetch_full_rule_catalog(ctx=ctx)
    cfg = load_evaluator_config(root, rule_catalog=rule_catalog, catalog_schema={})

    found = run_all_checks(
        root, evaluator_config=cfg, rule_catalog=rule_catalog, catalog_schema={}
    ).findings

    test_011 = [f for f in found if f.get("rule_id") == "TEST-011"]
    assert test_011, "the unverified mock is still reported"
    assert {f["severity"] for f in test_011} == {"WARN"}


def test_code_rules_in_scope_reach_the_service_rule_list() -> None:
    ctx = _ctx()
    cfg = load_evaluator_config(
        _repo(), rule_catalog=_fetch_full_rule_catalog(ctx=ctx), catalog_schema={}
    )
    ids = [r["id"] for r in _fetch_standards_for_service(SERVICE, cfg, ctx=ctx)]
    assert "CODE-001" in ids
    assert "CODE-002" not in ids  # scoped to api-service by the catalog
    assert "CODE-005" not in ids  # not checkable


def test_llm_pass_asks_about_code_rules_and_posts_their_findings(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("KAIANO_API_BASE_URL", "https://test.example.com")
    ctx = _ctx()
    prompts: list[str] = []
    posted: list[dict] = []

    def _fake_model(**kwargs) -> str:
        prompts.append(kwargs["user_prompt"])
        return (
            '{"findings":[{"rule_id":"CODE-001","dimension":"structural_conformance",'
            '"severity":"WARN","finding":"Functions mix I/O with logic.",'
            '"suggestion":"Split them."}]}'
        )

    def _fake_post(path: str, payload: dict) -> dict:
        posted.append(payload)
        return api_fakes.store(path, payload)

    with (
        patch.object(conf_mod, "_anthropic_messages_create", side_effect=_fake_model),
        patch("evaluator_cog.engine.api_client.CommonPythonApiClient") as client,
        patch.object(conf_mod, "log", MagicMock()),
    ):
        client.from_env.return_value = api_fakes.api(post=_fake_post)
        _run_standalone_conformance(
            SERVICE,
            _repo(),
            "9.1.0",
            "conformance-9.1.0-test",
            rule_catalog=_fetch_full_rule_catalog(ctx=ctx),
            catalog_schema={},
            ctx=ctx,
        )

    assert len(prompts) == 1
    listing = (
        prompts[0].split("RULES TO ASSESS:", 1)[1].split("WHAT YOU ARE AND ARE NOT")[0]
    )
    assert "CODE-001" in listing
    assert "How to check CODE-001." in listing
    for absent in ("CODE-002", "CODE-003", "CODE-004", "CODE-005"):
        assert absent not in listing, absent

    code_findings = [p for p in posted if p.get("violation_id") == "CODE-001"]
    assert len(code_findings) == 1
    assert code_findings[0]["source"] == "conformance_llm"
    assert code_findings[0]["finding"] == "Functions mix I/O with logic."


def test_the_deterministic_pass_sends_no_code_rule_to_a_model(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("KAIANO_API_BASE_URL", "https://test.example.com")
    ctx = _ctx()
    model = MagicMock(return_value='{"findings":[]}')
    with (
        patch.object(conf_mod, "_anthropic_messages_create", model),
        patch.object(conf_mod, "log", MagicMock()),
    ):
        _evaluate_service_deterministic(
            SERVICE,
            _repo(),
            "9.1.0",
            "deterministic-9.1.0-test",
            rule_catalog=_fetch_full_rule_catalog(ctx=ctx),
            catalog_schema={},
            ctx=ctx,
        )
    model.assert_not_called()
