"""Корневой conftest для catalog-service — настраивает sys.path для
импортов на базе src."""

import sys
from pathlib import Path

# Добавляет src/ в sys.path для импортов пакетов сервиса.
src_path = Path(__file__).parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))
