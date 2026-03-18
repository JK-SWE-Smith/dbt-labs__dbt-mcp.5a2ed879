import inspect
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any, TypeVar, cast

R = TypeVar("R")


class AdaptError(TypeError): ...


def adapt_with_mapper(func: Callable[..., R], mapper: Callable[..., Any]
    ) ->Callable[..., R]:
    """
    Transform a function to accept a different input type by using a mapper function.

    Instead of calling `greet(user_id)`, you can call `greet(context)` where the
    `user_id` gets automatically extracted from the `context`.
    """
    @wraps(func)
    def adapted(*args: Any, **kwargs: Any) -> R:
        mapped = mapper(*args, **kwargs)
        if isinstance(mapped, tuple):
            return func(*mapped)
        return func(mapped)
    return adapted


def adapt_with_mappers[R](
    func: Callable[..., R],
    mappers: Iterable[Callable[..., Any]],
) -> Callable[..., R]:
    for mapper in mappers:
        func = adapt_with_mapper(func, mapper)
    return func
