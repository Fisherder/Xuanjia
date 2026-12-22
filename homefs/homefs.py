import logging
import os
from pathlib import Path

from flask import Flask
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.routing import BaseConverter

from models import db
from btrfs_volume import check_volume_storage, BTRFSVolume, get_local_node_id
from volume_server import volume_server
from volume_driver import volume_driver
from utils import file_lock


STORAGE_ROOT = Path(os.environ.get("STORAGE_ROOT", "/data"))
SQLITE_BUSY_TIMEOUT_MS = max(1000, int(os.environ.get("HOMEFS_SQLITE_BUSY_TIMEOUT_MS", "30000")))
_sqlite_pragmas_registered = False


def configure_sqlite_connection(dbapi_connection, _connection_record=None):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    finally:
        cursor.close()


def _register_sqlite_pragmas():
    global _sqlite_pragmas_registered
    if _sqlite_pragmas_registered:
        return

    @event.listens_for(Engine, "connect")
    def _on_connect(dbapi_connection, connection_record):
        module_name = type(dbapi_connection).__module__
        if "sqlite" in module_name:
            configure_sqlite_connection(dbapi_connection, connection_record)

    _sqlite_pragmas_registered = True


class VolumeConverter(BaseConverter):
    def to_python(self, value):
        return BTRFSVolume(value)

    def to_url(self, value):
        return value.name


@file_lock("/run/homefs.lock")
def create_app():
    check_volume_storage()
    _register_sqlite_pragmas()

    app = Flask(__name__)

    homefs_db_path = Path(os.environ.get("HOMEFS_DB_PATH") or (STORAGE_ROOT / "homefs.db"))
    homefs_db_path.parent.mkdir(parents=True, exist_ok=True)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{homefs_db_path}"
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "connect_args": {"timeout": SQLITE_BUSY_TIMEOUT_MS / 1000.0},
    }

    db.init_app(app)

    with app.app_context():
        db.create_all()

    app.url_map.converters["volume"] = VolumeConverter

    @app.route("/.homefs-node-id", methods=["GET"])
    def homefs_node_id():
        return get_local_node_id(), 200

    app.register_blueprint(volume_driver, url_prefix="/")
    app.register_blueprint(volume_server, url_prefix="/volume")

    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        handler.setFormatter(formatter)
        root.addHandler(handler)
        root.setLevel(logging.INFO)

    return app
