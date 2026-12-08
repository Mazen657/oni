import os

import uvicorn

from oni.app import create_app

app = create_app(os.environ.get("ONI_DB", "oni.db"))
uvicorn.run(
    app,
    host=os.environ.get("ONI_HOST", "127.0.0.1"),
    port=int(os.environ.get("ONI_PORT", "8000")),
)
