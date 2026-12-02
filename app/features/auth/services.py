import os
import secrets
from datetime import datetime, timezone

from flask import request
from flask_login import current_user, login_user
from splent_framework.configuration.configuration import uploads_folder_name
from splent_framework.services.BaseService import BaseService

from app import db
from app.features.auth.models import AuthenticationSession, User
from app.features.auth.repositories import UserRepository
from app.features.profile.models import UserProfile
from app.features.profile.repositories import UserProfileRepository


class AuthenticationService(BaseService):
    def __init__(self):
        super().__init__(UserRepository())
        self.user_profile_repository = UserProfileRepository()

    def login(self, email, password, remember=True):
        user = self.repository.get_by_email(email)
        if user is not None and user.check_password(password):
            self.start_session(user, remember=remember)
            return True
        return False

    def start_session(self, user: User, remember: bool = True) -> None:
        now = datetime.now(timezone.utc)
        session_id = secrets.token_urlsafe(32)
        auth_session = AuthenticationSession(
            id=session_id,
            user_id=user.id,
            user_agent=request.user_agent.string[:512],
            ip_address=request.remote_addr,
            created_at=now,
            last_activity=now,
        )
        db.session.add(auth_session)
        db.session.commit()
        user._auth_session_id = session_id
        login_user(user, remember=remember)

    def current_session_id(self) -> str | None:
        if not current_user.is_authenticated:
            return None
        return getattr(current_user, "_auth_session_id", None)

    def sessions_for_user(self, user_id: int) -> list[AuthenticationSession]:
        return (
            AuthenticationSession.query.filter_by(user_id=user_id)
            .order_by(AuthenticationSession.last_activity.desc())
            .all()
        )

    def close_session(self, user_id: int, session_id: str) -> bool:
        auth_session = AuthenticationSession.query.filter_by(id=session_id, user_id=user_id).first()
        if auth_session is None:
            return False
        db.session.delete(auth_session)
        db.session.commit()
        return True

    def close_other_sessions(self, user_id: int, current_session_id: str) -> None:
        AuthenticationSession.query.filter(
            AuthenticationSession.user_id == user_id,
            AuthenticationSession.id != current_session_id,
        ).delete(synchronize_session=False)
        db.session.commit()

    def change_password(self, user: User, password: str, current_session_id: str) -> None:
        user.set_password(password)
        AuthenticationSession.query.filter(
            AuthenticationSession.user_id == user.id,
            AuthenticationSession.id != current_session_id,
        ).delete(synchronize_session=False)
        db.session.commit()

    def is_email_available(self, email: str) -> bool:
        return self.repository.get_by_email(email) is None

    def create_with_profile(self, **kwargs):
        try:
            email = kwargs.pop("email", None)
            password = kwargs.pop("password", None)
            name = kwargs.pop("name", None)
            surname = kwargs.pop("surname", None)

            if not email:
                raise ValueError("Email is required.")
            if not password:
                raise ValueError("Password is required.")
            if not name:
                raise ValueError("Name is required.")
            if not surname:
                raise ValueError("Surname is required.")

            user_data = {"email": email, "password": password}

            profile_data = {
                "name": name,
                "surname": surname,
            }

            user = self.create(commit=False, **user_data)
            profile_data["user_id"] = user.id
            self.user_profile_repository.create(**profile_data)
            self.repository.session.commit()
        except Exception as exc:
            self.repository.session.rollback()
            raise exc
        return user

    def get_authenticated_user(self) -> User | None:
        if current_user.is_authenticated:
            return current_user
        return None

    def get_authenticated_user_profile(self) -> UserProfile | None:
        if current_user.is_authenticated:
            return current_user.profile
        return None

    def temp_folder_by_user(self, user: User) -> str:
        return os.path.join(uploads_folder_name(), "temp", str(user.id))
