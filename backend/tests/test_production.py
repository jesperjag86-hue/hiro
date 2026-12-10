"""HORIZON_ENV=prod refuses settings meant only for test data (production.py)."""

import pytest

from production import UnsafeForProduction, problems, refuse_unsafe, services_in


def test_local_and_test_allow_everything():
    for where in ("local", "dev", "test"):
        env = {"HORIZON_ENV": where}
        assert refuse_unsafe(env, demo_mode=True, database_url="sqlite://", services={"groq"}) == where
    assert refuse_unsafe({}) == "local"  # not set: local


def test_an_unknown_environment_is_refused_everywhere():
    with pytest.raises(UnsafeForProduction, match="HORIZON_ENV must be one of"):
        refuse_unsafe({"HORIZON_ENV": "production"})


def test_prod_refuses_demo_mode_sqlite_and_unapproved_services():
    with pytest.raises(UnsafeForProduction) as refused:
        refuse_unsafe({"HORIZON_ENV": "prod"}, demo_mode=True, database_url="sqlite:///x.db",
                      services={"groq", "pymupdf"})
    reason = str(refused.value)
    assert "DEMO_MODE" in reason and "PostgreSQL" in reason and "'groq'" in reason
    assert "pymupdf" not in reason  # runs on our own machine


def test_prod_starts_with_approved_services():
    env = {"HORIZON_ENV": "prod", "APPROVED_SERVICES": "Anthropic, llamaparse"}
    assert refuse_unsafe(env, demo_mode=False, database_url="postgresql://hiro@db/horizon",
                         services={"anthropic", "llamaparse", "rules"}) == "prod"
    assert problems(env, services={"gemini"}) != []


def test_the_services_hiro_sends_documents_to_come_from_hyperparams():
    from hyperparams import PipelineConfig

    found = services_in(PipelineConfig())
    assert "llamaparse" in found and "groq" in found  # parse.engine and the LLM steps' provider
