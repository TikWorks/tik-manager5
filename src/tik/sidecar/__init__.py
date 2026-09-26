"""The sidecar: the engine as a helper process beside the hub.

- ``tik.sidecar.api``: transport-free JSON-RPC method registry and dispatcher.
- ``tik.sidecar.server``: HTTP transport on 127.0.0.1 with a bearer token.
- ``tik.sidecar.discovery``: the per-user discovery file.
- ``tik.sidecar.serve``: the ``run(argv)`` entrypoint.
- ``tik.sidecar.client``: a small Python client.

The protocol is documented in ``docs/sidecar-protocol.md``.
"""
