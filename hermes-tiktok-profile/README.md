# Hermes Solution

Aplicación web en español para consultar información y publicaciones públicas de perfiles de TikTok. Muestra los contadores disponibles de seguidores, seguidos, me gusta y publicaciones, y permite filtrar fotos y videos.

## Requisitos

- Python 3.10 o posterior
- Conexión a Internet para consultar TikTok

## Instalación

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Abre <http://localhost:8080> en el navegador.

En Windows, activa el entorno virtual con `.venv\Scripts\activate` en lugar de `source .venv/bin/activate`.

## Uso

Escribe un nombre de usuario público (con o sin `@`) o un enlace al perfil. La disponibilidad de estadísticas y publicaciones depende de que TikTok permita acceder a esos datos desde la red donde se ejecuta la aplicación.

## Notas

- La aplicación no solicita credenciales de TikTok ni intenta acceder a cuentas privadas.
- Los datos consultados pueden estar sujetos a cambios o restricciones de TikTok.
- El caché local se guarda en `data/cache.db` y no se incluye en Git.
