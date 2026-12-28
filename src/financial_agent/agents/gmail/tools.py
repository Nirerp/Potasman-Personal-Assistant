from ...store import Store
from ..registry import REGISTRY
from .context import active


def guard(db: Store, version: str, name: str) -> None:
    session = active.get(None)
    if session:
        REGISTRY.resolve("gmail", name)
        if session.db is not db:
            raise PermissionError("Different request scope")
        # bearer checks the live grant before and after refreshing credentials.
        session.scope.verify(db, version)
