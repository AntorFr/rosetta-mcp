from rosetta.addons._common import new_server

mcp = new_server("demarre")


class _Gestionnaire:
    def run(self):
        raise OSError("SECRET-START postgres://u:pw@10.0.0.9/db")


# mcp 2.x crée son gestionnaire de sessions dans streamable_http_app() : on le
# remplace après cette construction, pas avant.
_construit = mcp.streamable_http_app


def _streamable_http_app(**kwargs):
    app = _construit(**kwargs)
    mcp._lowlevel_server._session_manager = _Gestionnaire()
    return app


mcp.streamable_http_app = _streamable_http_app
