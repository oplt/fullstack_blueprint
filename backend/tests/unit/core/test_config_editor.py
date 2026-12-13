import unittest

import pytest
from backend.core.config import settings
from backend.modules.admin.settings import configuration as config_service
from backend.modules.admin.settings.config_metadata import CONFIG_EDITOR_KEYS
from backend.modules.admin.settings.schemas import ConfigEntryUpdate
from fastapi import HTTPException


def test_config_editor_rejects_unknown_keys_without_writing(monkeypatch, tmp_path):
    config_file = tmp_path / ".env"
    monkeypatch.setattr(config_service, "ENV_FILE", config_file)
    monkeypatch.setattr(settings, "APP_ENV", "dev")

    with pytest.raises(HTTPException) as error:
        config_service.SettingsConfigService._update_config_entries_sync(
            [ConfigEntryUpdate(key="INJECTED_VALUE", value="x")]
        )

    unittest.TestCase().assertEqual(error.value.status_code, 422)
    unittest.TestCase().assertFalse(config_file.exists())


def test_config_editor_exposes_only_allowed_settings():
    response = config_service.SettingsConfigService._build_config_entries()

    unittest.TestCase().assertEqual([item.key for item in response.items], list(CONFIG_EDITOR_KEYS))
    unittest.TestCase().assertTrue(
        {item.key for item in response.items}.isdisjoint(
            {"DATABASE_URL", "JWT_SECRET", "SMTP_PASSWORD", "SENTRY_DSN", "STORAGE_BUCKET"}
        )
    )


def test_config_editor_rejects_deployment_settings_without_writing(monkeypatch, tmp_path):
    config_file = tmp_path / ".env"
    monkeypatch.setattr(config_service, "ENV_FILE", config_file)
    monkeypatch.setattr(settings, "APP_ENV", "dev")

    with pytest.raises(HTTPException) as error:
        config_service.SettingsConfigService._update_config_entries_sync(
            [ConfigEntryUpdate(key="DATABASE_URL", value="postgresql://unsafe")]
        )

    unittest.TestCase().assertEqual(error.value.status_code, 422)
    unittest.TestCase().assertFalse(config_file.exists())


def test_config_editor_escapes_values_and_reports_restart_policy(monkeypatch, tmp_path):
    config_file = tmp_path / ".env"
    monkeypatch.setattr(config_service, "ENV_FILE", config_file)
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    original_sender = settings.SMTP_FROM

    response = config_service.SettingsConfigService._update_config_entries_sync(
        [ConfigEntryUpdate(key="SMTP_FROM", value='quoted "value"')]
    )

    testcase = unittest.TestCase()
    testcase.assertIn('SMTP_FROM="quoted \\"value\\""', config_file.read_text())
    testcase.assertEqual(original_sender, settings.SMTP_FROM)
    testcase.assertTrue(response.notice.endswith("for changes to take effect."))
    testcase.assertFalse(
        next(item for item in response.items if item.key == "SMTP_FROM").requires_restart
    )
    testcase.assertEqual(config_file.stat().st_mode & 0o777, 0o600)
    testcase.assertEqual(
        next(item.value for item in response.items if item.key == "SMTP_FROM"),
        'quoted "value"',
    )
    testcase.assertEqual(
        next(
            item.value
            for item in config_service.SettingsConfigService._build_config_entries().items
            if item.key == "SMTP_FROM"
        ),
        'quoted "value"',
    )


def test_config_editor_is_disabled_in_production(monkeypatch, tmp_path):
    config_file = tmp_path / ".env"
    monkeypatch.setattr(config_service, "ENV_FILE", config_file)
    monkeypatch.setattr(settings, "APP_ENV", "production")

    with pytest.raises(HTTPException) as error:
        config_service.SettingsConfigService._update_config_entries_sync(
            [ConfigEntryUpdate(key="SMTP_FROM", value="changed@example.com")]
        )

    unittest.TestCase().assertEqual(error.value.status_code, 403)
    unittest.TestCase().assertFalse(config_file.exists())


def test_config_validation_error_does_not_echo_submitted_value(monkeypatch, tmp_path):
    config_file = tmp_path / ".env"
    monkeypatch.setattr(config_service, "ENV_FILE", config_file)
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    submitted_value = "invalid-port-value"

    with pytest.raises(HTTPException) as error:
        config_service.SettingsConfigService._update_config_entries_sync(
            [ConfigEntryUpdate(key="APP_PORT", value=submitted_value)]
        )

    testcase = unittest.TestCase()
    testcase.assertEqual(error.value.status_code, 422)
    testcase.assertNotIn(submitted_value, str(error.value.detail))
    testcase.assertFalse(config_file.exists())
