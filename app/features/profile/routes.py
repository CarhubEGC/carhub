from flask import abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required, logout_user
from splent_framework.utils.form_helpers import form_error, form_success

from app.features.auth.services import AuthenticationService
from app.features.profile import profile_bp
from app.features.profile.forms import ChangePasswordForm, SessionActionForm, UserProfileForm
from app.features.profile.services import UserProfileService

authentication_service = AuthenticationService()
user_profile_service = UserProfileService()


@profile_bp.route("/profile/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    profile = authentication_service.get_authenticated_user_profile()
    if not profile:
        return redirect(url_for("public.index"))

    # obj=profile prefills the form on GET; on POST it backfills any field
    # absent from the submitted data, so a partial edit keeps stored values.
    form = UserProfileForm(obj=profile)
    if request.method == "POST":
        result, errors = user_profile_service.update_profile(profile.id, form)
        if errors:
            return form_error("profile/edit.html", form, errors)
        return form_success("profile.edit_profile", "Profile updated successfully")

    return render_template("profile/edit.html", form=form)


@profile_bp.route("/profile/summary")
@login_required
def my_profile():
    page = request.args.get("page", 1, type=int)
    summary = user_profile_service.summary_for_user(current_user.id, page)
    return render_template(
        "profile/summary.html",
        user_profile=current_user.profile,
        user=current_user,
        **summary,
    )


@profile_bp.route("/profile/sessions")
@login_required
def manage_sessions():
    return render_template(
        "profile/sessions.html",
        sessions=authentication_service.sessions_for_user(current_user.id),
        current_session_id=authentication_service.current_session_id(),
        action_form=SessionActionForm(),
    )


@profile_bp.route("/profile/sessions/<session_id>/close", methods=["POST"])
@login_required
def close_session(session_id):
    if not SessionActionForm().validate_on_submit():
        abort(400)
    if not authentication_service.close_session(current_user.id, session_id):
        return redirect(url_for("profile.manage_sessions"))
    if session_id == authentication_service.current_session_id():
        logout_user()
        return redirect(url_for("public.index"))
    return redirect(url_for("profile.manage_sessions"))


@profile_bp.route("/profile/sessions/close-others", methods=["POST"])
@login_required
def close_other_sessions():
    if not SessionActionForm().validate_on_submit():
        abort(400)
    authentication_service.close_other_sessions(
        current_user.id,
        authentication_service.current_session_id(),
    )
    return redirect(url_for("profile.manage_sessions"))


@profile_bp.route("/profile/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        if not current_user.check_password(form.current_password.data):
            form.current_password.errors.append("Current password is incorrect")
        else:
            authentication_service.change_password(
                current_user,
                form.new_password.data,
                authentication_service.current_session_id(),
            )
            return redirect(url_for("profile.manage_sessions"))
    return render_template("profile/change_password.html", form=form)
