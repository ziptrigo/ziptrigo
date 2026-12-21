"""The backup prefix and the project name must follow the repository's name."""

import tomllib

from admin import APP_NAME, PROJECT_ROOT
from admin.secrets import TARGET


def test_backups_go_under_the_ziptrigo_prefix():
    assert TARGET == 's3://files-058264312820/ziptrigo/'


def test_app_name_is_the_project_name():
    project = tomllib.loads((PROJECT_ROOT / 'pyproject.toml').read_text())['project']
    assert APP_NAME == project['name'] == 'ziptrigo'
