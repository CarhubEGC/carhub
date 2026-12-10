from io import BytesIO

import pytest
from werkzeug.datastructures import FileStorage

from app.features.cars import services
from app.features.cars.tests import CSV, CSV_HEADER, CSV_ROW


@pytest.mark.parametrize(
    "content, message",
    [
        (b"", "column names"),
        (b"Marca del coche,MARCA DEL COCHE\nSeat,Seat\n", "distinct"),
        (CSV.replace(b",Par motor", b",Otro"), "Missing columns: Par motor"),
        (CSV_HEADER.encode(), "at least one car"),
        (CSV.replace(b",250.0", b""), "number of values"),
        (CSV.replace(b",Leon,", b",,"), "Modelo del coche: enter text"),
        (CSV.replace(b",1498,", b",14.98,"), "enter an integer"),
        (CSV.replace(b",gasolina,", b",hidrogeno,"), "Tipo de combustible"),
        (CSV.replace(b",8.4,", b",NaN,"), "Aceleración 0–100 km/h"),
        (CSV.replace(b",24500.50,", b",1e999,"), "Precio"),
        (CSV.replace(b"Seat,Leon", b'Seat,"Leon'), "Malformed CSV"),
        (b"\xff", "UTF-8"),
    ],
)
def test_invalid_car_csv_is_rejected(content, message):
    with pytest.raises(ValueError, match=message):
        services.read_car_csv(FileStorage(stream=BytesIO(content), filename="cars.csv"))


def test_valid_car_csv_keeps_original_bytes_and_sanitizes_filename():
    columns = CSV_HEADER.replace("Marca del coche", "MARCA DEL COCHE").replace("0–100", "0-100")
    row = CSV_ROW.replace("gasolina", "HÍBRIDO")
    content = f'{columns},notes\r\n{row},"comma, inside"\r\n'.encode("utf-8-sig")
    result = services.read_car_csv(FileStorage(stream=BytesIO(content), filename=r"C:\fakepath\used cars.CSV"))
    assert result == ("used_cars.CSV", content)


def test_csv_size_is_checked_before_parsing(monkeypatch):
    monkeypatch.setattr(services, "MAX_CSV_BYTES", 4)
    with pytest.raises(ValueError, match="exceeds"):
        services.read_car_csv(FileStorage(stream=BytesIO(b"0123456789"), filename="cars.csv"))
