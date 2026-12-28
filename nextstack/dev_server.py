"""The API for development and the browser checks: everybody is the person `demo` of dev_data.sql, without a sign-in.
It listens only on this computer."""

import os

import uvicorn

from nextstack.api import Identity, create_app

if __name__ == "__main__":
    uvicorn.run(
        create_app(lambda request: Identity(id="demo", name="Demo researcher")),
        host="127.0.0.1",
        port=int(os.environ.get("BLACKLODGE_DEV_PORT", "8090")),
    )
