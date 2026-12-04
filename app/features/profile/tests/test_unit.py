"""Unit tests for the profile feature — pure logic, no Flask app, no DB."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from werkzeug.exceptions import BadRequest

from app.features.profile import models, routes
from app.features.profile.models import UserProfile
from app.features.profile.services import UserProfileService

pytestmark = pytest.mark.unit


class StubForm:
    """Minimal stand-in for ``UserProfileForm`` (no app context required)."""

    def __init__(self, valid, data=None, errors=None):
        self._valid = valid
        self.data = data or {}
        self.errors = errors or {}

    def validate(self):
        return self._valid


def make_service():
    """Build a service whose repositories are replaced by mocks."""
    service = UserProfileService()
    service.repository = MagicMock()
    service._datasets = MagicMock()
    return service


def test_optional_profile_fields_default_to_none():
    profile = UserProfile(user_id=1, name="Ada", surname="Lovelace")
    assert profile.name == "Ada"
    assert profile.surname == "Lovelace"
    assert profile.orcid is None
    assert profile.affiliation is None


@pytest.mark.parametrize("profile_id", [None, 5])
def test_save_adds_only_new_profiles(monkeypatch, profile_id):
    db = MagicMock()
    monkeypatch.setattr(models, "db", db)
    profile = UserProfile(id=profile_id, user_id=1, name="Ada", surname="Lovelace")

    profile.save()

    if profile_id is None:
        db.session.add.assert_called_once_with(profile)
    else:
        db.session.add.assert_not_called()
    db.session.commit.assert_called_once_with()


def test_update_profile_delegates_only_model_fields_to_repository():
    service = make_service()
    updated = object()
    service.repository.update.return_value = updated
    form = StubForm(
        valid=True,
        data={"name": "Ada", "surname": "Lovelace", "submit": True, "csrf_token": "token"},
    )

    instance, errors = service.update_profile(42, form)

    assert instance is updated
    assert errors is None
    # submit and csrf_token are form-only fields and must never reach the model.
    service.repository.update.assert_called_once_with(42, name="Ada", surname="Lovelace")


def test_update_profile_returns_errors_and_skips_repository_when_invalid():
    service = make_service()
    form = StubForm(valid=False, errors={"orcid": ["Invalid ORCID format"]})

    instance, errors = service.update_profile(42, form)

    assert instance is None
    assert errors == {"orcid": ["Invalid ORCID format"]}
    service.repository.update.assert_not_called()


def test_summary_for_user_assembles_pagination_payload():
    service = make_service()
    pagination = MagicMock()
    pagination.items = ["ds-1", "ds-2"]
    service._datasets.paginate_for_user.return_value = pagination
    service._datasets.count_for_user.return_value = 7

    summary = service.summary_for_user(9, page=2, per_page=3)

    assert summary == {
        "datasets": ["ds-1", "ds-2"],
        "pagination": pagination,
        "total_datasets": 7,
    }
    service._datasets.paginate_for_user.assert_called_once_with(9, 2, 3)
    service._datasets.count_for_user.assert_called_once_with(9)


def test_summary_for_user_uses_five_items_per_page_by_default():
    service = make_service()
    service._datasets.count_for_user.return_value = 0

    service.summary_for_user(9, page=1)

    service._datasets.paginate_for_user.assert_called_once_with(9, 1, 5)


@pytest.fixture
def profile_route(monkeypatch):
    auth = Mock()
    profiles = Mock()
    user = Mock(id=12)
    form = Mock()
    form.current_password.data = "old password"
    form.current_password.errors = []
    form.new_password.data = "new password"
    auth.current_session_id.return_value = "current"
    monkeypatch.setattr(routes, "authentication_service", auth)
    monkeypatch.setattr(routes, "user_profile_service", profiles)
    monkeypatch.setattr(routes, "current_user", user)
    monkeypatch.setattr(routes, "SessionActionForm", lambda: form)
    monkeypatch.setattr(routes, "ChangePasswordForm", lambda: form)
    monkeypatch.setattr(routes, "render_template", Mock())
    monkeypatch.setattr(routes, "url_for", lambda endpoint: endpoint)
    monkeypatch.setattr(routes, "redirect", lambda location: location)
    monkeypatch.setattr(routes, "logout_user", Mock())
    return auth, profiles, user, form


@pytest.mark.parametrize("state", ["missing", "get", "invalid", "updated"])
def test_edit_profile_handles_each_outcome(profile_route, monkeypatch, state):
    auth, profiles, _, form = profile_route
    profile = SimpleNamespace(id=42)
    auth.get_authenticated_user_profile.return_value = None if state == "missing" else profile
    monkeypatch.setattr(routes, "request", SimpleNamespace(method="GET" if state == "get" else "POST"))
    create_form = Mock(return_value=form)
    monkeypatch.setattr(routes, "UserProfileForm", create_form)
    monkeypatch.setattr(routes, "form_error", Mock())
    monkeypatch.setattr(routes, "form_success", Mock())
    errors = {"name": ["Required"]} if state == "invalid" else None
    profiles.update_profile.return_value = (None, errors)

    result = routes.edit_profile.__wrapped__()

    if state == "missing":
        assert result == "public.index"
        create_form.assert_not_called()
    else:
        create_form.assert_called_once_with(obj=profile)
    if state == "get":
        routes.render_template.assert_called_once_with("profile/edit.html", form=form)
        assert result is routes.render_template.return_value
    if state in ("invalid", "updated"):
        profiles.update_profile.assert_called_once_with(42, form)
        if errors:
            routes.form_error.assert_called_once_with("profile/edit.html", form, errors)
            assert result is routes.form_error.return_value
        else:
            routes.form_success.assert_called_once_with("profile.edit_profile", "Profile updated successfully")
            assert result is routes.form_success.return_value
    else:
        profiles.update_profile.assert_not_called()


def test_my_profile_uses_requested_page(profile_route, monkeypatch):
    _, profiles, user, _ = profile_route
    args = Mock()
    args.get.return_value = 3
    monkeypatch.setattr(routes, "request", SimpleNamespace(args=args))
    profiles.summary_for_user.return_value = {"datasets": ["ds-1"]}

    assert routes.my_profile.__wrapped__() is routes.render_template.return_value
    args.get.assert_called_once_with("page", 1, type=int)
    profiles.summary_for_user.assert_called_once_with(12, 3)
    routes.render_template.assert_called_once_with(
        "profile/summary.html", user_profile=user.profile, user=user, datasets=["ds-1"]
    )


def test_manage_sessions_identifies_current_session(profile_route):
    auth, _, _, form = profile_route
    auth.sessions_for_user.return_value = ["current", "other"]

    assert routes.manage_sessions.__wrapped__() is routes.render_template.return_value
    auth.sessions_for_user.assert_called_once_with(12)
    routes.render_template.assert_called_once_with(
        "profile/sessions.html", sessions=["current", "other"], current_session_id="current", action_form=form
    )


@pytest.mark.parametrize("session,closed", [("absent", False), ("other", True), ("current", True)])
def test_close_session_logs_out_only_if_current_session_was_closed(profile_route, session, closed):
    auth, _, _, form = profile_route
    form.validate_on_submit.return_value = True
    auth.close_session.return_value = closed

    destination = routes.close_session.__wrapped__(session)

    auth.close_session.assert_called_once_with(12, session)
    if session == "current":
        assert destination == "public.index"
        routes.logout_user.assert_called_once_with()
    else:
        assert destination == "profile.manage_sessions"
        routes.logout_user.assert_not_called()


def test_close_other_sessions_preserves_current_session(profile_route):
    auth, _, _, form = profile_route
    form.validate_on_submit.return_value = True

    assert routes.close_other_sessions.__wrapped__() == "profile.manage_sessions"
    auth.close_other_sessions.assert_called_once_with(12, "current")
    routes.logout_user.assert_not_called()


@pytest.mark.parametrize(
    "endpoint,arguments", [(routes.close_session, ("current",)), (routes.close_other_sessions, ())]
)
def test_session_routes_reject_invalid_forms(profile_route, endpoint, arguments):
    auth, _, _, form = profile_route
    form.validate_on_submit.return_value = False

    with pytest.raises(BadRequest):
        endpoint.__wrapped__(*arguments)
    auth.close_session.assert_not_called()
    auth.close_other_sessions.assert_not_called()


@pytest.mark.parametrize("state", ["invalid", "wrong-password", "changed"])
def test_change_password_requires_valid_form_and_current_password(profile_route, state):
    auth, _, user, form = profile_route
    form.validate_on_submit.return_value = state != "invalid"
    user.check_password.return_value = state != "wrong-password"

    result = routes.change_password.__wrapped__()

    if state == "changed":
        assert result == "profile.manage_sessions"
        auth.change_password.assert_called_once_with(user, "new password", "current")
    else:
        assert result is routes.render_template.return_value
        routes.render_template.assert_called_once_with("profile/change_password.html", form=form)
        auth.change_password.assert_not_called()
    if state == "wrong-password":
        assert form.current_password.errors == ["Current password is incorrect"]
