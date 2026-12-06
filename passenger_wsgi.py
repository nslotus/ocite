"""cPanel "Setup Python App" entry point. Passenger speaks WSGI; the API is ASGI.

Application startup file: passenger_wsgi.py
Application Entry point: application
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a2wsgi import ASGIMiddleware  # noqa: E402

from citebot.api import create_app  # noqa: E402
from citebot.envfile import load_env  # noqa: E402

load_env()
application = ASGIMiddleware(create_app())
