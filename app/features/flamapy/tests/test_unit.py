"""Unit tests for the flamapy feature — pure logic, no Flask app, no DB."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flamapy.metamodels.fm_metamodel.transformations import GlencoeWriter, SPLOTWriter
from flamapy.metamodels.pysat_metamodel.transformations import DimacsWriter
from werkzeug.exceptions import NotFound

from app.features.flamapy import routes, services
from app.features.flamapy.services import _EXPORT_FORMATS, FlamapyService, _UVLErrorListener

pytestmark = pytest.mark.unit


def test_listener_starts_with_no_errors():
    assert _UVLErrorListener().errors == []


def test_syntax_error_records_position_and_message():
    listener = _UVLErrorListener()
    listener.syntaxError(None, None, 12, 4, "mismatched input 'foo'", None)

    assert len(listener.errors) == 1
    message = listener.errors[0]
    assert "Line 12:4" in message
    assert "mismatched input 'foo'" in message
    assert "following error" in message


def test_tab_related_message_is_classified_as_warning():
    # ANTLR escapes a literal tab as the two characters backslash + t, which the
    # listener uses to downgrade indentation problems from error to warning.
    listener = _UVLErrorListener()
    listener.syntaxError(None, None, 3, 0, "token recognition error at: '\\t'", None)

    assert "following warning" in listener.errors[0]
    assert "following error" not in listener.errors[0]


def test_errors_accumulate_in_call_order():
    listener = _UVLErrorListener()
    listener.syntaxError(None, None, 1, 0, "first problem", None)
    listener.syntaxError(None, None, 2, 0, "second problem", None)

    assert len(listener.errors) == 2
    assert "first problem" in listener.errors[0]
    assert "second problem" in listener.errors[1]


def test_export_dispatch_table_maps_each_target_to_writer_and_suffixes():
    assert set(_EXPORT_FORMATS) == {"glencoe", "splot", "cnf"}
    assert _EXPORT_FORMATS["glencoe"] == (GlencoeWriter, ".json", "_glencoe.txt")
    assert _EXPORT_FORMATS["splot"] == (SPLOTWriter, ".splx", "_splot.txt")
    assert _EXPORT_FORMATS["cnf"] == (DimacsWriter, ".cnf", "_cnf.txt")


def test_export_rejects_unknown_target_before_touching_the_database():
    with pytest.raises(ValueError) as excinfo:
        FlamapyService().export(1, "yaml")

    assert "yaml" in str(excinfo.value)


def test_cleanup_removes_the_file(tmp_path):
    doomed = tmp_path / "export.cnf"
    doomed.write_text("p cnf 1 1\n")

    FlamapyService.cleanup(str(doomed))

    assert not doomed.exists()


def test_cleanup_swallows_missing_file(tmp_path):
    # after_this_request may fire twice / after a failed export; must not raise.
    FlamapyService.cleanup(str(tmp_path / "never-created.cnf"))


@pytest.mark.parametrize("content,valid", [("features\n\tRoot\n", True), ("features\n\t@\n", False)])
def test_validate_uvl_reports_parser_errors(tmp_path, content, valid):
    model = tmp_path / "model.uvl"
    model.write_text(content, encoding="utf-8")
    service = FlamapyService()
    service._hubfiles = Mock()
    service._hubfiles.get_by_id.return_value = SimpleNamespace(get_path=lambda: str(model))

    assert (service.validate_uvl(42) == []) is valid
    service._hubfiles.get_by_id.assert_called_once_with(42)


@pytest.mark.parametrize("exists", [False, True])
def test_hubfile_exists_checks_repository_result(exists):
    service = FlamapyService()
    service._hubfiles = Mock()
    service._hubfiles.get_by_id.return_value = object() if exists else None

    assert service.hubfile_exists(42) is exists
    service._hubfiles.get_by_id.assert_called_once_with(42)


@pytest.mark.parametrize("target,suffix", [("glencoe", ".json"), ("splot", ".splx"), ("cnf", ".cnf")])
def test_export_writes_requested_format(tmp_path, monkeypatch, target, suffix):
    model = tmp_path / "model.uvl"
    model.write_text("features\n\tRoot\n", encoding="utf-8")
    monkeypatch.setattr(services.tempfile, "tempdir", str(tmp_path))
    service = FlamapyService()
    service._hubfiles = Mock()
    service._hubfiles.get_or_404.return_value = SimpleNamespace(name=model.name, get_path=lambda: str(model))

    output, download_name = service.export(42, target)

    assert Path(output).suffix == suffix
    assert Path(output).stat().st_size > 0
    assert download_name == f"model.uvl_{target}.txt"
    service._hubfiles.get_or_404.assert_called_once_with(42)


@pytest.fixture
def flamapy_route(monkeypatch):
    service = Mock()
    monkeypatch.setattr(routes, "flamapy_service", service)
    monkeypatch.setattr(routes, "jsonify", lambda data: data)
    return service


@pytest.mark.parametrize("endpoint", ["check_uvl", "valid"])
@pytest.mark.parametrize("errors", [[], ["Invalid syntax"], OSError("Unreadable")])
def test_validation_routes_report_outcome(flamapy_route, endpoint, errors):
    flamapy_route.hubfile_exists.return_value = True
    if isinstance(errors, OSError):
        flamapy_route.validate_uvl.side_effect = errors
        expected = ({"error": "Unreadable"}, 500)
    else:
        flamapy_route.validate_uvl.return_value = errors
        if endpoint == "valid":
            expected = ({"success": not errors, "file_id": 42}, 200)
        elif errors:
            expected = ({"errors": errors}, 400)
        else:
            expected = ({"message": "Valid Model"}, 200)

    assert getattr(routes, endpoint)(42) == expected
    flamapy_route.validate_uvl.assert_called_once_with(42)


def test_valid_returns_not_found_without_parsing(flamapy_route):
    flamapy_route.hubfile_exists.return_value = False

    assert routes.valid(42) == ({"error": "No hubfile with id 42"}, 404)
    flamapy_route.validate_uvl.assert_not_called()


@pytest.mark.parametrize("target", ["glencoe", "splot", "cnf"])
def test_export_routes_send_attachment_and_register_cleanup(monkeypatch, flamapy_route, target):
    flamapy_route.export.return_value = ("temporary-output", "download.txt")
    cleanup = Mock()
    send_file = Mock()
    after_request = Mock()
    monkeypatch.setattr(routes.FlamapyService, "cleanup", cleanup)
    monkeypatch.setattr(routes, "send_file", send_file)
    monkeypatch.setattr(routes, "after_this_request", after_request)

    response = getattr(routes, f"to_{target}")(42)

    assert response is send_file.return_value
    flamapy_route.export.assert_called_once_with(42, target)
    send_file.assert_called_once_with("temporary-output", as_attachment=True, download_name="download.txt")
    cleanup.assert_not_called()
    callback = after_request.call_args.args[0]
    assert callback(response) is response
    cleanup.assert_called_once_with("temporary-output")


@pytest.mark.parametrize(
    "error,message,status",
    [(NotFound(), "No hubfile with id 42", 404), (FileNotFoundError(), "The UVL file is missing from disk", 500)],
)
def test_export_route_reports_missing_file(flamapy_route, error, message, status):
    flamapy_route.export.side_effect = error

    assert routes.to_glencoe(42) == ({"error": message}, status)
