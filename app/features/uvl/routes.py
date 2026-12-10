from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flask import abort, render_template

from app.features.hubfile.services import HubfileService
from app.features.uvl import uvl_bp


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
