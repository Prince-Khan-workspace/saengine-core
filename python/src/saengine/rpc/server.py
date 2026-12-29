"""The JSON-RPC server's public place (``python -m saengine.rpc.server``): :mod:`saengine.rpc.host`."""

from saengine.rpc.host import _scoped, create_server, main  # noqa: F401

if __name__ == "__main__":
    raise SystemExit(main())
