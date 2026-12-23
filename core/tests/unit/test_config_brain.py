from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from jarvis.config import BrainConfig, JarvisConfig, ModelsConfig, load_config


def test_brain_defaults() -> None:
    c = JarvisConfig()
    assert (c.models.fast, c.models.default, c.models.deep) == (
        "gemini-3.5-flash-lite", "gemini-3.5-flash-lite", "gemini-helium")
    assert c.models.fallbacks == ["gemini-3.1-flash-lite"]
    assert (c.models.fast_thinking, c.models.default_thinking, c.models.deep_thinking) == (
        "minimal", "low", "medium")
    assert (c.budget.daily_usd, c.budget.monthly_usd, c.budget.warn_ratio) == (1.0, 10.0, 0.8)
    assert c.brain.provider == "gemini" and c.brain.quick_commands is True
    assert (c.brain.history_turns, c.brain.max_output_tokens, c.brain.request_timeout_s) == (6, 8192, 60)
    helium = c.models.prices["gemini-helium"]
    assert (helium.input, helium.output, helium.cached) == (1.50, 7.50, 0.075)
    lite = c.models.prices["gemini-3.5-flash-lite"]
    assert (lite.input, lite.output, lite.cached) == (0.30, 2.50, 0.03)
    old_lite = c.models.prices["gemini-3.1-flash-lite"]
    assert (old_lite.input, old_lite.output, old_lite.cached) == (0.25, 1.50, 0.025)
    assert (c.models.free_limits["gemini-helium"].rpm, c.models.free_limits["gemini-helium"].rpd) == (5, 20)
    for lite_id in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
        assert (c.models.free_limits[lite_id].rpm, c.models.free_limits[lite_id].rpd) == (10, 500)


def test_toml_override_merges_prices_and_limits(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text(
        '[models.prices."my-model"]\ninput = 1.0\noutput = 2.0\n'
        '[models.free_limits."my-model"]\nrpm = 2\nrpd = 50\n'
        '[models.prices."gemini-helium"]\ninput = 2.0\noutput = 9.0\n',
        encoding="utf-8",
    )
    models = load_config(p).models
    assert models.prices["my-model"].cached == 0.0
    assert models.prices["gemini-helium"].output == 9.0
    assert models.prices["gemini-3.5-flash-lite"].output == 2.50
    assert models.free_limits["my-model"].rpd == 50
    assert models.free_limits["gemini-helium"].rpd == 20


def test_invalid_thinking_level_rejected() -> None:
    with pytest.raises(ValidationError):
        ModelsConfig(deep_thinking="huge")  # type: ignore[arg-type]


@pytest.mark.parametrize(("field", "value"), [("history_turns", -1), ("history_turns", 51),
                                              ("max_output_tokens", 255), ("max_output_tokens", 65537)])
def test_brain_limits_are_enforced(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        BrainConfig.model_validate({field: value})


def test_example_config_matches_defaults() -> None:
    example = load_config(Path(__file__).resolve().parents[3] / "config.example.toml")
    defaults = JarvisConfig()
    assert example.models == defaults.models
    assert example.brain == defaults.brain
    assert example.budget == defaults.budget
