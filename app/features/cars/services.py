import csv
import hashlib
import io
import math
import os
import re
from itertools import islice
from pathlib import Path
from unicodedata import normalize

from werkzeug.utils import secure_filename

from app.features.cars.models import CarCsvFile, CarDataSet
from app.features.dataset.models import DataSetType
from app.features.dataset.services import DataSetService

MAX_CSV_BYTES = 10 * 1024 * 1024
CSV_COLUMNS = {
    "Marca del coche": "text",
    "Modelo del coche": "text",
    "Tipo de motor": "text",
    "Cilindrada / Capacidad de batería": "integer",
    "Potencia (CV/HP)": "integer",
    "Velocidad máxima": "integer",
    "Aceleración 0–100 km/h": "number",
    "Precio (USD)": "number",
    "Tipo de combustible": "fuel",
    "Capacidad de pasajeros": "text",
    "Par motor": "number",
}
FUEL_TYPES = {"gasolina", "diésel", "eléctrico", "híbrido"}


def column_key(value: str) -> str:
    return normalize("NFC", value.strip()).casefold().replace("–", "-")


def finite_number(value: str) -> bool:
    pattern = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    return bool(re.fullmatch(pattern, value)) and math.isfinite(float(value))


FIELD_VALIDATORS = {
    "text": (bool, "enter text"),
    "integer": (lambda value: re.fullmatch(r"[+-]?[0-9]+", value), "enter an integer"),
    "number": (finite_number, "enter a finite number using a decimal point"),
    "fuel": (lambda value: column_key(value) in FUEL_TYPES, "use gasolina, diésel, eléctrico or híbrido"),
}


def read_car_csv(upload) -> tuple[str, bytes]:
    if not upload.filename or not upload.filename.lower().endswith(".csv"):
        raise ValueError("Select a CSV file.")
    filename = secure_filename(upload.filename.replace("\\", "/").rsplit("/", 1)[-1])
    if not filename.lower().endswith(".csv") or len(filename) > 120:
        raise ValueError("Use a CSV filename with a name and at most 120 characters.")

    content = upload.stream.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        raise ValueError("The CSV exceeds 10 MiB.")
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Save the CSV as UTF-8.") from exc
    if "\0" in decoded:
        raise ValueError("The CSV contains a NUL character.")

    reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
    try:
        header = [column_key(column) for column in next(reader, [])]
        if not header or any(not column for column in header) or len(set(header)) != len(header):
            raise ValueError("The CSV must have distinct, nonempty column names.")
        missing = [column for column in CSV_COLUMNS if column_key(column) not in header]
        if missing:
            raise ValueError(f"Missing columns: {', '.join(missing)}.")
        fields = [
            (header.index(column_key(column)), column, *FIELD_VALIDATORS[kind]) for column, kind in CSV_COLUMNS.items()
        ]
        has_rows = False
        for row in reader:
            if not row:
                continue
            has_rows = True
            if len(row) != len(header):
                raise ValueError(f"Line {reader.line_num} has a different number of values than the header.")
            for index, column, validate, message in fields:
                if not validate(row[index].strip()):
                    raise ValueError(f"Line {reader.line_num}, {column}: {message}.")
        if not has_rows:
            raise ValueError("Add at least one car to the CSV.")
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV near line {reader.line_num}.") from exc
    return filename, content


def csv_path(dataset: CarDataSet, filename: str) -> Path:
    return (
        Path(os.getenv("WORKING_DIR", "")) / "uploads" / f"user_{dataset.user_id}" / f"dataset_{dataset.id}" / filename
    )


def preview_car_csv(dataset: CarDataSet):
    if dataset.csv_file is None:
        return None

    limit = 10
    try:
        with csv_path(dataset, dataset.csv_file.name).open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            header = [column_key(column) for column in next(reader, [])]
            indexes = [header.index(column_key(column)) for column in CSV_COLUMNS]
            records = list(islice((record for record in reader if record), limit + 1))
            rows = [
                [record[index] if len(record[index]) <= 120 else f"{record[index][:120]}…" for index in indexes]
                for record in records[:limit]
            ]
    except (OSError, ValueError, IndexError, csv.Error):
        return None

    return tuple(CSV_COLUMNS), rows, len(records) > limit


class CarDataSetService(DataSetService):
    def create_csv_dataset(self, form, owner) -> CarDataSet:
        filename, content = read_car_csv(form.csv_file.data)
        session = self.repository.session
        written = None
        try:
            metadata = self.create_metadata_from_form(form, owner)
            dataset = self.create(
                commit=False, dataset_type=DataSetType.CAR, user_id=owner.id, ds_meta_data_id=metadata.id
            )
            dataset.csv_file = CarCsvFile(name=filename, checksum=hashlib.md5(content).hexdigest(), size=len(content))
            path = csv_path(dataset, filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                written = path
                target.write(content)
            session.commit()
        except Exception:
            session.rollback()
            if written is not None:
                written.unlink(missing_ok=True)
            raise

        self.publish_dataset(
            dataset, lambda zenodo, deposition_id: zenodo.upload_dataset_file(deposition_id, filename, path)
        )
        return dataset
