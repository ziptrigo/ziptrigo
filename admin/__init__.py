from pathlib import Path

ADMIN_DIR = Path(__file__).parent
PROJECT_ROOT = Path(__file__).parents[1]

APP_NAME = 'ziptrigo'  # Same as in `pyproject.toml` > project > name; `inv secrets backup` prefix
