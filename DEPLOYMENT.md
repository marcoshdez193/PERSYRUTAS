# Despliegue de PERSY RUTAS

## Objetivo

Publicar la aplicación en `persyrutas.persycom.com` mediante Docker y proxy HTTPS, conservando SQLite y los PDF en volúmenes persistentes.

## Seguridad

- Las credenciales y claves se configuran únicamente en `.env`; nunca se versionan.
- En producción la aplicación no arranca si faltan usuario, contraseña o clave de sesión.
- El proxy debe publicar únicamente HTTPS. El puerto interno de la aplicación no debe quedar expuesto a Internet.

## Datos persistentes

- `./data:/srv/persyrutas/data`
- `./pdf_inbox:/srv/persyrutas/pdf_inbox`
- `./pdf_processed:/srv/persyrutas/pdf_processed`
- `./pdf_error:/srv/persyrutas/pdf_error`
- `./backups:/srv/persyrutas/backups`

Antes del primer arranque se deben copiar estas cuatro carpetas completas y conservar una copia de seguridad.

## Arranque

1. Copiar `.env.example` como `.env` y completar los valores privados.
2. Protegerlo con `chmod 600 .env`.
3. Ejecutar `docker compose up -d --build`.
4. Comprobar `docker compose logs --tail=100 persyrutas`.
5. Configurar el proxy para `persyrutas.persycom.com` hacia `127.0.0.1:8001`.

La aplicación debe responder en `/health` y redirigir el resto a `/login` cuando no exista una sesión válida.
