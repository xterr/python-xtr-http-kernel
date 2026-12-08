"""The paths an application has mounted, by the endpoint function answering at them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xtr_http_kernel._route_contexts import route_contexts

if TYPE_CHECKING:
    from collections.abc import Sequence

    from starlette.routing import BaseRoute

__all__ = ["paths_by_endpoint"]


def paths_by_endpoint(routes: Sequence[BaseRoute]) -> dict[object, str]:
    """Return the effective path of every mounted route, keyed by its endpoint.

    A route is found by the function it calls rather than by its name, so a
    routes file that moved a package's routes under a prefix, or renamed them,
    still has them found where they now are. Prefixes are applied; walked in
    reverse, so the first route of an endpoint mounted at two paths wins; a
    route calling no endpoint — a mount — is left out.
    """
    paths: dict[object, str] = {}
    for view in reversed(route_contexts(routes)):
        if view.endpoint is not None and view.path is not None:
            paths[view.endpoint] = view.path
    return paths
