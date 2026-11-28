"""
pytest configuration and shared fixtures for RideFlow backend test suite.
"""

import os
import pytest

# Ensure testing environment is active across all tests
os.environ["APP_ENV"] = "testing"

from app.core.config import settings
settings.APP_ENV = "testing"
