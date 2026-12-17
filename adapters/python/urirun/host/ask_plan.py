# Author: Tom Sapletta · https://tom.sapletta.com
# Part of the ifURI solution.
"""Plan one declared read route for ``host ask`` without running it.

The mesh routes stay the only registry. A local model may pick one of the
admitted URIs or refuse. Arguments come from the operator and the decision to
execute stays with ``--execute``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from urirun.node.flow import normalize_flow
from urirun.node.routing import effect_of_route, safe_route

MAX_CHOICES = 8  # the limit of apifit.read_choice
MAX_PROMPT = 256
_READ_EFFECTS = {"query", "read"}
_CONTROLS = ("execute", "dryRun", "dry_run")
_NEGATION = re.compile(r"\b(?:nie|bez|not|never|without|don't|dont)\b")


class AskPlanError(ValueError):
    """A refusal with a stable code; ``where`` names the argument or route."""

    def __init__(self, code: str, where: str = "") -> None:
        super().__init__(f"{code}: {where}" if where else code)
        self.code = code
        self.where = where


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFD", text.casefold().replace("ł", "l"))
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).split()).rstrip(" .?!")


def _label(route: dict) -> str:
    text = " ".join(str(route.get("title") or route["uri"]).split())
    return "".join(c for c in text if c.isprintable())[:256] or route["uri"]


def read_routes(routes: Iterable[dict], nodes: Iterable[str] = (), allow: Iterable[str] = ()) -> dict[str, dict]:
    """Admit concrete read routes, optionally narrowed to nodes and exact URIs."""
    nodes, allow = set(nodes or ()), list(allow or ())
    admitted: dict[str, dict] = {}
    for route in routes:
        uri = str(route.get("uri") or "")
        if "{" in uri or not safe_route(route) or effect_of_route(route, uri) not in _READ_EFFECTS:
            continue
        if nodes and route.get("node") not in nodes:
            continue
        admitted[uri] = route
    for uri in allow:
        if uri not in admitted:
            raise AskPlanError("unknown_operation", uri)
    if allow:
        admitted = {uri: admitted[uri] for uri in allow}
    if not admitted:
        raise AskPlanError("no_allowed_operation")
    return admitted


def _model_choice(prompt: str, labels: Mapping[str, str]) -> str:
    """Ask the loopback d1 model for one identifier from a closed list."""
    try:
        from apifit import Incompatible
        from apifit.read_choice import choose_read_operation
    except ImportError:
        raise AskPlanError("apifit_unavailable") from None
    try:
        return choose_read_operation(prompt, labels)
    except Incompatible as exc:
        raise AskPlanError(exc.code) from None


def _select(prompt: str, admitted: dict[str, dict], use_llm: bool,
            choose: Callable[[str, Mapping[str, str]], Any]) -> tuple[str, str]:
    """Return the route URI and who chose it: the declared title or the model."""
    wanted = _fold(prompt)
    if _NEGATION.search(wanted):
        raise AskPlanError("unsupported_request")
    exact = [uri for uri, route in admitted.items() if wanted in (_fold(_label(route)), _fold(uri))]
    if len(exact) == 1:
        return exact[0], "declared"
    if exact:
        raise AskPlanError("ambiguous_operation")
    if not use_llm:
        raise AskPlanError("unknown_intent")
    if len(admitted) > MAX_CHOICES:
        raise AskPlanError("too_many_operations", f"{len(admitted)} > {MAX_CHOICES}; narrow with --node or --allow")
    choice = choose(prompt, {uri: _label(route) for uri, route in admitted.items()})
    if not isinstance(choice, str) or choice not in admitted:
        raise AskPlanError("unknown_operation")
    return choice, "apifit"


def refuse_controls(flow: dict, routes: Iterable[dict]) -> dict:
    """Refuse an execution flag in a payload unless the route declares that argument."""
    schemas = {route.get("uri"): route.get("inputSchema") or {} for route in routes}
    for step in flow.get("steps") or []:
        declared = schemas.get(step.get("uri"), {}).get("properties") or {}
        for name in _CONTROLS:
            if name in (step.get("payload") or {}) and name not in declared:
                raise AskPlanError("execution_flag_refused", f"{step.get('uri')} {name}")
    return flow


def parse_payload(text: str | None) -> dict:
    """Read the operator's ``--payload``; only a JSON object names arguments."""
    try:
        payload = json.loads(text) if text is not None else {}
    except ValueError:
        raise AskPlanError("invalid_argument", "payload") from None
    if not isinstance(payload, dict):
        raise AskPlanError("invalid_argument", "payload")
    return payload


def _check_arguments(payload: dict, route: dict) -> None:
    import jsonschema

    schema = route.get("inputSchema") or {"type": "object"}
    for name in schema.get("required") or []:
        if name not in payload:
            raise AskPlanError("missing_argument", name)
    for name in payload:
        if name not in (schema.get("properties") or {}):
            raise AskPlanError("invalid_argument", name)
    for error in jsonschema.Draft202012Validator(schema).iter_errors(payload):
        raise AskPlanError("invalid_argument", ".".join(map(str, error.absolute_path)))


def plan_declared_read(prompt: str, mesh: dict, *, selected_nodes: Iterable[str] = (), allow: Iterable[str] = (),
                       payload: dict | None = None, use_llm: bool = True,
                       choose: Callable[[str, Mapping[str, str]], Any] = _model_choice) -> tuple[dict, dict]:
    """Return an ordinary one-step URI flow and its generator record."""
    if not prompt.strip() or len(prompt) > MAX_PROMPT or not prompt.isprintable():
        raise AskPlanError("invalid_prompt")
    payload = payload or {}
    admitted = read_routes(mesh["routes"], selected_nodes, allow)
    uri, source = _select(prompt, admitted, use_llm, choose)
    _check_arguments(payload, admitted[uri])
    flow = normalize_flow(
        {"task": {"title": _label(admitted[uri]), "source": source}, "steps": [{"uri": uri, "payload": payload}]},
        {uri}, routes=[admitted[uri]],
    )
    if [(step["uri"], step["payload"]) for step in flow["steps"]] != [(uri, payload)]:
        raise AskPlanError("conflicting_plan", uri)
    return flow, {"provider": source, "fallback": False, "operation": uri, "admitted": len(admitted)}
