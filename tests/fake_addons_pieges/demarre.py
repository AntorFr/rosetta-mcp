from rosetta.addons._common import new_server

mcp = new_server("demarre")


class _Gestionnaire:
    def run(self):
        raise OSError("SECRET-START postgres://u:pw@10.0.0.9/db")


mcp._session_manager = _Gestionnaire()
