from flask import abort, flash, make_response, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.features.cars import cars_bp
from app.features.cars.forms import CarDataSetEditForm, CarDataSetForm
from app.features.cars.services import CSV_COLUMNS, MAX_CSV_BYTES, CarDataSetService, csv_path
from app.features.dataset.models import CarDataSet
from app.features.dataset.routes import edit_metadata, record_dataset_download

service = CarDataSetService()


@cars_bp.route("/cars/<int:dataset_id>/edit", methods=["GET", "POST"])
@login_required
def edit_dataset(dataset_id):
    dataset = service.get_or_404(dataset_id)
    if not isinstance(dataset, CarDataSet):
        abort(404)
    return edit_metadata(dataset, CarDataSetEditForm, service)


@cars_bp.route("/cars/upload", methods=["GET", "POST"])
@login_required
def upload():
    request.max_content_length = MAX_CSV_BYTES + 64 * 1024
    form = CarDataSetForm()
    if form.validate_on_submit():
        try:
            dataset = service.create_csv_dataset(form, current_user)
        except ValueError as exc:
            form.csv_file.errors = [str(exc)]
        else:
            if dataset.ds_meta_data.dataset_doi:
                return redirect(url_for("dataset.subdomain_index", doi=dataset.ds_meta_data.dataset_doi))
            flash("Dataset saved locally. Zenodo did not return a DOI.", "warning")
            return redirect(url_for("dataset.get_unsynchronized_dataset", dataset_id=dataset.id))

    return render_template("cars/upload.html", form=form, csv_columns=CSV_COLUMNS), (
        400 if request.method == "POST" else 200
    )


@cars_bp.route("/cars/<int:dataset_id>/csv")
def download_csv(dataset_id):
    dataset = service.get_or_404(dataset_id)
    if not isinstance(dataset, CarDataSet) or dataset.csv_file is None:
        abort(404)
    path = csv_path(dataset, dataset.csv_file.name).resolve()
    if not path.is_file():
        abort(404)
    response = make_response(send_file(path, as_attachment=True, mimetype="text/csv"))
    return record_dataset_download(dataset_id, response)
