"""``GET /api/get_param_values``: every value a Quick Stats parameter can take.

Reference: ``docs/upstream/api.md``, resource 2, which documents ``param`` alone. Beside it
the recorded filters, each a column without an operator, narrow the list to the values of
the records that match them, the empty list where none does (``docs/upstream/OBSERVED.md``,
"Filters narrow a list of values"); neither a filter with an operator nor a list of values
was recorded, and each is sent as given. The payload is keyed by the parameter name:
``{"sector_desc": ["ANIMALS & PRODUCTS", "CROPS", ...]}``. An unknown parameter
(HTTP 400 ``{"<param>": ["no value"]}``) is mapped in ``_client.classify``. The client
keeps an answer for a day (``_client.config.cache``), so the wrapper reads through
``AsyncClient.get_answer``, which parses the payload before the cache stores it and says
when the answer was retrieved: on a cache hit the time it was stored (sdk-core ADR-0037,
decision 5; conventions §4 and §6).
"""

from xippios.core import Answer, ValidationError

from xippios.usda.nass._client import SOURCE, client
from xippios.usda.nass.models import Filters

__all__ = ["get_param_values"]


async def get_param_values(param: str, filters: Filters | None = None) -> Answer[list[str]]:
    """Call ``get_param_values`` for one Quick Stats parameter.

    Args:
        param: A column's name, as ``list_columns`` answers it, e.g. ``"sector_desc"``.
        filters: Column names, optionally suffixed with an operator, mapped to values, sent
            after ``param``, e.g. ``{"commodity_desc": "CATTLE"}``, a list as the parameter
            given once for each value; ``None`` sends ``param`` alone.

    Returns:
        The values, in upstream order, e.g. ``["ANIMALS & PRODUCTS", "CROPS"]``, the empty
        list for filters that match no record, with
        ``retrieved_at``, timezone-aware UTC: on a cache hit the time the answer was
        stored, else the time it arrived; a task's ``ResultMeta.retrieved_at``.

    Raises:
        InvalidRequestError: Quick Stats answered HTTP 400 ``no value`` for a name that no
            column of the packaged table holds, its refusal of the call as given.
        NotFoundError: Quick Stats answered HTTP 400 ``no value`` for a column of the
            packaged table.
        ValidationError: The answer is no mapping of names to lists of texts, which the
            cache does not keep, so the next call asks again; or it holds no list under
            the parameter's name.
    """
    answer = await client.get_answer(
        "/get_param_values/",
        params={"param": param, **(filters or {})},
        parse=dict[str, list[str]],
        endpoint="get_param_values",
    )
    if param not in answer.payload:
        raise ValidationError(
            f"{SOURCE}: get_param_values answered without a {param!r} key",
            raw=answer.payload,
            source=SOURCE,
        )
    return Answer(answer.payload[param], answer.retrieved_at)
