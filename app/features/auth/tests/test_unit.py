"""Unit tests for the auth feature — pure logic, no Flask app, no DB."""

from datetime import timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import column

import app
from app.features import auth
from app.features.auth import models, routes, services
from app.features.auth.models import User
from app.features.auth.repositories import UserRepository
from app.features.auth.seeders import AuthSeeder

pytestmark = pytest.mark.unit


def test_set_password_hashes_value():
    user = User(email="alice@example.com")
    user.set_password("secret")
    assert user.password != "secret"
    assert user.check_password("secret") is True


def test_check_password_rejects_wrong_value():
    user = User(email="alice@example.com")
    user.set_password("secret")
    assert user.check_password("nope") is False


@pytest.fixture
def auth_service(monkeypatch):
    service = services.AuthenticationService()
    service.repository = Mock()
    monkeypatch.setattr(services, "db", Mock())
    return service


@pytest.mark.parametrize("account_exists,password_matches", [(False, False), (True, False), (True, True)])
def test_login_only_starts_session_for_valid_credentials(auth_service, monkeypatch, account_exists, password_matches):
    user = Mock() if account_exists else None
    if user is not None:
        user.check_password.return_value = password_matches
    auth_service.repository.get_by_email.return_value = user
    start_session = Mock()
    monkeypatch.setattr(auth_service, "start_session", start_session)

    assert auth_service.login("alice@example.com", "secret", remember=False) is password_matches

    auth_service.repository.get_by_email.assert_called_once_with("alice@example.com")
    if user is not None:
        user.check_password.assert_called_once_with("secret")
    if password_matches:
        start_session.assert_called_once_with(user, remember=False)
    else:
        start_session.assert_not_called()


@pytest.mark.parametrize("session_exists", [False, True])
def test_close_session_only_deletes_a_session_owned_by_the_user(auth_service, monkeypatch, session_exists):
    auth_session = object() if session_exists else None
    session_model = Mock()
    session_model.query.filter_by.return_value.first.return_value = auth_session
    monkeypatch.setattr(services, "AuthenticationSession", session_model)

    assert auth_service.close_session(user_id=12, session_id="session-1") is session_exists

    session_model.query.filter_by.assert_called_once_with(id="session-1", user_id=12)
    if session_exists:
        services.db.session.delete.assert_called_once_with(auth_session)
        services.db.session.commit.assert_called_once_with()
    else:
        assert services.db.session.mock_calls == []


def test_start_session_records_request_details_and_logs_in_user(auth_service, monkeypatch):
    user = User(id=12)
    agent = "a" * 600
    request = SimpleNamespace(user_agent=SimpleNamespace(string=agent), remote_addr="192.0.2.1")
    monkeypatch.setattr(services, "request", request)
    monkeypatch.setattr(services.secrets, "token_urlsafe", Mock(return_value="session-1"))
    login_user = Mock()
    monkeypatch.setattr(services, "login_user", login_user)

    auth_service.start_session(user, remember=False)

    session = services.db.session.add.call_args.args[0]
    assert (session.id, session.user_id, session.user_agent, session.ip_address) == (
        "session-1",
        12,
        agent[:512],
        "192.0.2.1",
    )
    assert session.created_at == session.last_activity
    assert session.created_at.utcoffset().total_seconds() == 0
    assert user._auth_session_id == session.id
    services.db.session.commit.assert_called_once_with()
    login_user.assert_called_once_with(user, remember=False)


@pytest.mark.parametrize("authenticated", [False, True])
def test_current_user_accessors_require_authentication(auth_service, monkeypatch, authenticated):
    profile = object()
    user = SimpleNamespace(is_authenticated=authenticated, profile=profile, _auth_session_id="session-1")
    monkeypatch.setattr(services, "current_user", user)

    assert auth_service.current_session_id() == ("session-1" if authenticated else None)
    assert auth_service.get_authenticated_user() is (user if authenticated else None)
    assert auth_service.get_authenticated_user_profile() is (profile if authenticated else None)


def test_sessions_for_user_orders_by_most_recent_activity(auth_service, monkeypatch):
    query = Mock()
    sorted_query = query.filter_by.return_value.order_by.return_value
    sorted_query.all.return_value = [object(), object()]
    session_model = SimpleNamespace(query=query, last_activity=column("last_activity"))
    monkeypatch.setattr(services, "AuthenticationSession", session_model)

    assert auth_service.sessions_for_user(12) == sorted_query.all.return_value
    query.filter_by.assert_called_once_with(user_id=12)
    assert str(query.filter_by.return_value.order_by.call_args.args[0]) == "last_activity DESC"


@pytest.mark.parametrize("change_password", [False, True])
def test_revoke_other_sessions_preserves_current_session(auth_service, monkeypatch, change_password):
    user = Mock(id=12)
    query = Mock()
    session_model = SimpleNamespace(query=query, user_id=column("user_id"), id=column("id"))
    monkeypatch.setattr(services, "AuthenticationSession", session_model)

    if change_password:
        auth_service.change_password(user, "new-password", "session-1")
        user.set_password.assert_called_once_with("new-password")
    else:
        auth_service.close_other_sessions(user.id, "session-1")

    query.filter.assert_called_once()
    owner, other_session = query.filter.call_args.args
    assert owner.compare(session_model.user_id == 12)
    assert other_session.compare(session_model.id != "session-1")
    query.filter.return_value.delete.assert_called_once_with(synchronize_session=False)
    services.db.session.commit.assert_called_once_with()


@pytest.mark.parametrize("missing_field", [None, "email", "password", "name", "surname"])
def test_create_with_profile_validates_and_persists_both_records(auth_service, monkeypatch, missing_field):
    fields = {"email": "alice@example.com", "password": "secret", "name": "Alice", "surname": "Smith"}
    create = Mock(return_value=SimpleNamespace(id=12))
    create_profile = Mock()
    monkeypatch.setattr(auth_service, "create", create)
    monkeypatch.setattr(auth_service.user_profile_repository, "create", create_profile)

    if missing_field:
        del fields[missing_field]
        with pytest.raises(ValueError, match=f"{missing_field.capitalize()} is required"):
            auth_service.create_with_profile(**fields)
        create.assert_not_called()
        create_profile.assert_not_called()
        auth_service.repository.session.rollback.assert_called_once_with()
        auth_service.repository.session.commit.assert_not_called()
    else:
        assert auth_service.create_with_profile(**fields) is create.return_value
        create.assert_called_once_with(commit=False, email=fields["email"], password=fields["password"])
        create_profile.assert_called_once_with(name=fields["name"], surname=fields["surname"], user_id=12)
        auth_service.repository.session.commit.assert_called_once_with()


@pytest.mark.parametrize("account_exists", [False, True])
def test_email_is_available_only_when_no_account_exists(auth_service, account_exists):
    auth_service.repository.get_by_email.return_value = object() if account_exists else None

    assert auth_service.is_email_available("alice@example.com") is (not account_exists)
    auth_service.repository.get_by_email.assert_called_once_with("alice@example.com")


def test_temp_folder_is_scoped_to_user_id(auth_service, monkeypatch, tmp_path):
    monkeypatch.setattr(services, "uploads_folder_name", lambda: str(tmp_path))

    assert auth_service.temp_folder_by_user(User(id=12)) == str(tmp_path / "temp" / "12")


def test_user_login_identity_includes_session_when_available(monkeypatch, tmp_path):
    user = User(id=12, email="alice@example.com", password="secret")
    assert user.check_password("secret")
    assert repr(user) == "<User alice@example.com>"
    assert user.get_id() == "12"
    user._auth_session_id = "session-1"
    assert user.get_id() == "12:session-1"
    monkeypatch.setattr(services, "uploads_folder_name", lambda: str(tmp_path))
    assert user.temp_folder() == str(tmp_path / "temp" / "12")


@pytest.mark.parametrize("commit", [False, True])
def test_user_repository_hashes_password_and_honors_transaction_mode(commit):
    repository = UserRepository()
    repository.session = Mock()

    user = repository.create(email="alice@example.com", password="secret", commit=commit)

    assert user.check_password("secret")
    repository.session.add.assert_called_once_with(user)
    assert repository.session.commit.call_count == int(commit)
    assert repository.session.flush.call_count == int(not commit)


def test_user_repository_queries_by_email():
    repository = UserRepository()
    query = Mock()
    repository.model = SimpleNamespace(query=query)

    assert repository.get_by_email("alice@example.com") is query.filter_by.return_value.first.return_value
    query.filter_by.assert_called_once_with(email="alice@example.com")


@pytest.mark.parametrize(
    "identity,has_session,has_user",
    [("bad", False, False), ("12:s", False, False), ("12:s", True, False), ("12:s", True, True)],
)
def test_load_user_accepts_only_existing_user_session(monkeypatch, identity, has_session, has_user):
    login_manager = Mock()
    monkeypatch.setattr(auth, "LoginManager", lambda: login_manager)
    monkeypatch.setattr(auth, "register_asset", Mock())
    query = Mock()
    session = SimpleNamespace(last_activity=None) if has_session else None
    query.filter_by.return_value.first.return_value = session
    monkeypatch.setattr(models, "AuthenticationSession", SimpleNamespace(query=query))
    db = Mock()
    user = User(id=12) if has_user else None
    db.session.get.return_value = user
    monkeypatch.setattr(app, "db", db)
    flask_app = object()

    auth.init_feature(flask_app)
    load_user = login_manager.user_loader.call_args.args[0]
    assert load_user(identity) is user

    login_manager.init_app.assert_called_once_with(flask_app)
    assert login_manager.login_view == "auth.login"
    if ":" in identity:
        query.filter_by.assert_called_once_with(id="s", user_id=12)
    else:
        query.filter_by.assert_not_called()
    if session is not None:
        assert session.last_activity.tzinfo == timezone.utc
        db.session.get.assert_called_once_with(User, 12)
    else:
        db.session.get.assert_not_called()
    if user is not None:
        assert user.get_id() == identity
        db.session.commit.assert_called_once_with()
    else:
        db.session.commit.assert_not_called()


def test_auth_seeder_links_profiles_to_inserted_users(monkeypatch):
    seeder = AuthSeeder()
    seed = Mock(side_effect=[[SimpleNamespace(id=11), SimpleNamespace(id=12)], None])
    monkeypatch.setattr(seeder, "seed", seed)

    seeder.run()

    users, profiles = (entry.args[0] for entry in seed.call_args_list)
    assert [user.email for user in users] == ["user1@example.com", "user2@example.com"]
    assert [(profile.user_id, profile.name, profile.surname) for profile in profiles] == [
        (11, "John", "Doe"),
        (12, "Jane", "Doe"),
    ]


@pytest.fixture
def auth_route(monkeypatch):
    service = Mock()
    user = SimpleNamespace(id=12, is_authenticated=False)
    form = Mock()
    form.email.data = "alice@example.com"
    form.password.data = "secret"
    form.data = {"email": "alice@example.com", "password": "secret"}
    monkeypatch.setattr(routes, "authentication_service", service)
    monkeypatch.setattr(routes, "current_user", user)
    monkeypatch.setattr(routes, "SignupForm", lambda: form)
    monkeypatch.setattr(routes, "LoginForm", lambda: form)
    monkeypatch.setattr(routes, "render_template", Mock())
    monkeypatch.setattr(routes, "form_error", Mock())
    monkeypatch.setattr(routes, "url_for", Mock(return_value="/"))
    monkeypatch.setattr(routes, "redirect", Mock())
    return service, user, form


@pytest.mark.parametrize("state", ["authenticated", "invalid", "duplicate", "created"])
def test_signup_routes_handle_each_form_outcome(auth_route, state):
    service, user, form = auth_route
    user.is_authenticated = state == "authenticated"
    form.validate_on_submit.return_value = state in ("duplicate", "created")
    service.is_email_available.return_value = state == "created"

    result = routes.show_signup_form()

    if state == "invalid":
        assert result is routes.render_template.return_value
        routes.render_template.assert_called_once_with("auth/signup_form.html", form=form)
    elif state == "duplicate":
        assert result is routes.form_error.return_value
        routes.form_error.assert_called_once_with(
            "auth/signup_form.html", form, {"email": ["alice@example.com in use"]}
        )
    else:
        assert result is routes.redirect.return_value
        routes.url_for.assert_called_once_with("public.index")
    if state == "created":
        service.create_with_profile.assert_called_once_with(**form.data)
        service.start_session.assert_called_once_with(service.create_with_profile.return_value, remember=True)
    else:
        service.create_with_profile.assert_not_called()
        service.start_session.assert_not_called()


@pytest.mark.parametrize("state", ["authenticated", "get", "invalid", "rejected", "accepted"])
def test_login_routes_handle_each_form_outcome(auth_route, monkeypatch, state):
    service, user, form = auth_route
    user.is_authenticated = state == "authenticated"
    monkeypatch.setattr(routes, "request", SimpleNamespace(method="GET" if state == "get" else "POST"))
    form.validate_on_submit.return_value = state != "invalid"
    service.login.return_value = state == "accepted"

    result = routes.login()

    if state in ("authenticated", "accepted"):
        assert result is routes.redirect.return_value
        routes.url_for.assert_called_once_with("public.index")
    else:
        assert result is routes.render_template.return_value
        extra = {"error": "Invalid credentials"} if state == "rejected" else {}
        routes.render_template.assert_called_once_with("auth/login_form.html", form=form, **extra)
    if state in ("accepted", "rejected"):
        service.login.assert_called_once_with(form.email.data, form.password.data)
    else:
        service.login.assert_not_called()


@pytest.mark.parametrize("authenticated", [False, True])
def test_logout_closes_the_active_session_before_redirect(auth_route, monkeypatch, authenticated):
    service, user, _ = auth_route
    user.is_authenticated = authenticated
    service.current_session_id.return_value = "session-1"
    logout_user = Mock()
    monkeypatch.setattr(routes, "logout_user", logout_user)

    assert routes.logout() is routes.redirect.return_value

    if authenticated:
        service.close_session.assert_called_once_with(12, "session-1")
    else:
        service.close_session.assert_not_called()
    logout_user.assert_called_once_with()
    routes.url_for.assert_called_once_with("public.index")
