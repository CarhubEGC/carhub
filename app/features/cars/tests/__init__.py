CSV_HEADER = (
    "Marca del coche,Modelo del coche,Tipo de motor,Cilindrada / Capacidad de batería,Potencia (CV/HP),"
    "Velocidad máxima,Aceleración 0–100 km/h,Precio (USD),Tipo de combustible,Capacidad de pasajeros,Par motor"
)
CSV_ROW = "Seat,Leon,1.5 TSI,1498,150,215,8.4,24500.50,gasolina,5 plazas,250.0"
CSV = f"{CSV_HEADER}\n{CSV_ROW}\n".encode()
