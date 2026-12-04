from unittest.mock import Mock

import pytest

from app.features.team import routes

pytestmark = pytest.mark.unit


def test_index_renders_team_template(monkeypatch):
    render = Mock()
    monkeypatch.setattr(routes, "render_template", render)

    assert routes.index() is render.return_value
    render.assert_called_once_with("team/index.html")
