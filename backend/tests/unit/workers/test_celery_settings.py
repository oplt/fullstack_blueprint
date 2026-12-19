"""Celery task deadlines must allow broker redelivery after worker loss."""

import pytest
from backend.core.config import Settings
from pydantic import ValidationError


def test_celery_timeouts_must_be_ordered():
    with pytest.raises(ValidationError, match="soft timeout < hard timeout"):
        Settings(
            CELERY_TASK_SOFT_TIME_LIMIT_SECONDS=120,
            CELERY_TASK_TIME_LIMIT_SECONDS=60,
            CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS=300,
        )
