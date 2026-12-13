"""WSGI entrypoint for production servers (Gunicorn / PythonAnywhere / Render)."""

from app.main import create_app


app = create_app()
