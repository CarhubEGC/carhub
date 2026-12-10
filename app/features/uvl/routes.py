from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flask import abort, jsonify, render_template, request
from flask_login import current_user, login_required

from app.features.dataset.routes import edit_metadata
from app.features.hubfile.services import HubfileService
from app.features.uvl import uvl_bp
from app.features.uvl.forms import DataSetForm, UvlDataSetEditForm
from app.features.uvl.services import UvlDataSetService

service = UvlDataSetService()


@uvl_bp.get("/uvl/files/<int:file_id>/tree")
def feature_tree(file_id):
    file = HubfileService().get_or_404(file_id)
    try:
        root = UVLReader(file.get_path()).transform().root
        return render_template("uvl/feature_tree.html", root=root)
    except FileNotFoundError:
        abort(404)
    except Exception:
        abort(422)


@uvl_bp.route("/dataset/upload", methods=["GET"])
@login_required
def create_dataset():
    return render_template("uvl/upload_dataset.html", form=DataSetForm())


@uvl_bp.route("/dataset/upload", methods=["POST"])
@login_required
def upload_dataset():
    form = DataSetForm()
    if not form.validate_on_submit():
        return jsonify({"message": form.errors}), 400

    result = service.upload_dataset(form=form, current_user=current_user)
    return jsonify({"message": result["message"]}), result["code"]


@uvl_bp.route("/dataset/file/upload", methods=["POST"])
@login_required
def upload():
    result = service.save_temp_file(request.files.get("file"), current_user)
    payload = {"message": result["message"]}
    if "filename" in result:
        payload["filename"] = result["filename"]
    return jsonify(payload), result["code"]


@uvl_bp.route("/dataset/file/delete", methods=["POST"])
@login_required
def delete():
    filename = (request.get_json() or {}).get("file")
    result = service.delete_temp_file(filename, current_user)
    payload = {k: result[k] for k in ("message", "error") if k in result}
    return jsonify(payload), result["code"]


@uvl_bp.route("/uvl/<int:dataset_id>/edit", methods=["GET", "POST"])
@login_required
def edit_dataset(dataset_id):
    dataset = service.get_or_404(dataset_id)
    if dataset.edit_endpoint != "uvl.edit_dataset":
        abort(404)
    return edit_metadata(dataset, UvlDataSetEditForm, service)
