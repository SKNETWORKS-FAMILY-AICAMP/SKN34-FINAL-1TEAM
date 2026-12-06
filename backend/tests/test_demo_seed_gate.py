"""staging 목업은 일회성 스위치와 명시적 비밀번호가 있어야 한다."""

import asyncio
import copy

import pytest

from app import demo_scenarios, demo_vendors
from app.config import settings
from app.demo import demo_password, demo_seed_allowed


@pytest.mark.parametrize(
    ("env", "seed", "allowed"),
    [
        ("local", False, True),
        ("test", False, True),
        ("staging", False, False),
        ("staging", True, True),
        ("production", True, False),
    ],
)
def test_seed_gate(monkeypatch, env, seed, allowed):
    monkeypatch.setattr(settings, "app_env", env)
    monkeypatch.setattr(settings, "demo_seed", seed)
    assert demo_seed_allowed() is allowed


def test_staging_requires_explicit_password(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "demo_seed", True)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    with pytest.raises(SystemExit):
        demo_password()
    monkeypatch.setenv("DEMO_PASSWORD", "staging-test-password")
    assert demo_password() == "staging-test-password"


def test_staging_without_password_cannot_build_or_undo(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "demo_seed", True)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    with pytest.raises(SystemExit):
        asyncio.run(demo_vendors.build("test-password"))
    with pytest.raises(SystemExit):
        asyncio.run(demo_vendors.undo())
    with pytest.raises(SystemExit):
        asyncio.run(demo_scenarios.build("test-password"))


@pytest.mark.parametrize(("env", "seed"), [("staging", False), ("production", True)])
def test_closed_seeders_do_not_touch_database(monkeypatch, env, seed):
    monkeypatch.setattr(settings, "app_env", env)
    monkeypatch.setattr(settings, "demo_seed", seed)
    with pytest.raises(SystemExit):
        asyncio.run(demo_vendors.build("test-password"))
    with pytest.raises(SystemExit):
        asyncio.run(demo_vendors.undo())
    with pytest.raises(SystemExit):
        asyncio.run(demo_scenarios.build("test-password"))


def test_staging_seed_builds_vendors_and_scenarios(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "demo_seed", True)
    monkeypatch.setenv("DEMO_PASSWORD", "staging-test-password")
    spec = copy.deepcopy(demo_vendors.load_spec())
    for vendor in spec["vendors"]:
        vendor["history"]["done"] = 1
        vendor["history"]["stars"] = [1, 0, 0, 0, 0]
        vendor["calendar"] = None
    made = asyncio.run(demo_vendors.build(demo_password(), spec=spec))
    assert made["vendors"] == 12
    assert made["customers"] == 6
    assert len(asyncio.run(demo_scenarios.build(demo_password()))) == 6
