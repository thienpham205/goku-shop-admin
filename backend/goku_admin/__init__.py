"""Web quản trị GoKu Shop."""

import os
from pathlib import Path

# Thư mục dự án (chứa backend/ và frontend/): nơi đặt .env và là gốc cho các đường dẫn tương đối trong đó.
ROOT = Path(__file__).resolve().parents[2]


def read_config():
    config = ROOT / ".env"
    values = {}
    if config.is_file():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    values.update(os.environ)
    return values
