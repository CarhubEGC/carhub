# Despliegue local de CarHub con la imagen de Docker Hub

## 1. Descargar el Compose de la release

Abre Docker Desktop en modo de contenedores Linux. En [GitHub Releases](https://github.com/CarhubEGC/carhub/releases), abre la versión que quieras desplegar y descarga `docker-compose.release.yml` de **Assets**. Guárdalo en una carpeta nueva y abre PowerShell desde esa carpeta. El CD adjunta el archivo cuando termina de publicar la imagen.

```powershell
docker info --format '{{.OSType}}'
docker compose version
```

## 2. Configurar la imagen y las bases

Crea un archivo `.env` junto a `docker-compose.release.yml` con este contenido. Sustituye `TU_USUARIO_DOCKERHUB` por la cuenta que publicó la imagen y los valores `CAMBIAR_...` por valores largos y distintos. Usa contraseñas nuevas para este entorno local.

```dotenv
CARHUB_IMAGE=TU_USUARIO_DOCKERHUB/carhub:1.0.0
DOMAIN=localhost:8080
SECRET_KEY=CAMBIAR_CLAVE_DE_SESION
MARIADB_DATABASE=carhub
MARIADB_USER=carhub
MARIADB_PASSWORD=CAMBIAR_CONTRASENA_CARHUB
FAKENODO_DB_NAME=fakenodo
FAKENODO_DB_USER=fakenodo
FAKENODO_DB_PASSWORD=CAMBIAR_CONTRASENA_FAKENODO
```

Para la release `v1.0.0`, la etiqueta de Docker Hub es `1.0.0`, la versión del proyecto definida en `pyproject.toml`. Para otra release, usa la etiqueta que figure en Docker Hub. Si el repositorio de imágenes es privado, inicia sesión con `docker login` desde una cuenta con acceso.

Compose configura las direcciones internas de ambas bases y conecta CarHub a FakeNodo. Guarda el `.env` para volver a usar las mismas credenciales cuando reinicies el entorno. MariaDB aplica el usuario y la contraseña de inicialización al crear cada volumen.

## 3. Descargar la imagen y arrancar

```powershell
docker compose --env-file .env -f docker-compose.release.yml pull
docker compose --env-file .env -f docker-compose.release.yml up -d --wait
docker compose --env-file .env -f docker-compose.release.yml ps
```

El Compose arranca CarHub, FakeNodo y dos MariaDB. CarHub aplica sus migraciones y FakeNodo crea la tabla `deposits` automáticamente. Abre [CarHub local](http://localhost:8080) cuando el servicio `web` esté en marcha.

Si el puerto 8080 está ocupado, añade `CARHUB_PORT=8081` al `.env`, cambia `DOMAIN` a `localhost:8081` y vuelve a ejecutar `up`.

## 4. Comprobar la subida de un UVL

1. Crea una cuenta desde **Sign up** e inicia sesión.
2. En **Upload dataset**, sube un UVL, por ejemplo [`file1.uvl`](../app/features/dataset/uvl_examples/file1.uvl), y completa los campos del formulario.
3. En **My datasets**, comprueba que aparece como sincronizado con un DOI como `10.5072/fakenodo.1`. Desde la página del dataset, usa **Check** para verificar que CarHub puede leer y validar el UVL.

## 5. Consultar logs y detener el entorno

```powershell
docker compose --env-file .env -f docker-compose.release.yml logs --tail 100 web fakenodo db fakenodo-db
docker compose --env-file .env -f docker-compose.release.yml stop
```

Vuelve a ejecutar `up -d --wait` para retomarlo. Los volúmenes del proyecto `carhub-release` conservan las dos bases y los UVL al ejecutar `stop` o `down`. Usa `down -v` únicamente si quieres borrar esos datos.
