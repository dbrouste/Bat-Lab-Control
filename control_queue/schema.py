"""Strict JSON schema validation using only the standard library."""
import hashlib
import json
import re

TASKS = {"control-tests", "lab-tests", "ai-review"}
IDENTIFIER = r"[a-z0-9][a-z0-9_-]{0,79}"


def strict_json(raw):
    if len(raw) > 16384:
        raise ValueError("request exceeds 16 KiB")

    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError("duplicate JSON key")
            result[k] = v
        return result

    def constant(_):
        raise ValueError("non-finite JSON number")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def validate(raw):
    data = strict_json(raw)
    fields = {"schema_version", "request_id", "idempotency_key", "task", "parameters", "observation"}
    if type(data) is not dict or set(data) != fields:
        raise ValueError("request fields must match schema v2 exactly")
    if type(data["schema_version"]) is not int or data["schema_version"] != 2:
        raise ValueError("unsupported schema version")
    for name in ("request_id", "idempotency_key"):
        if type(data[name]) is not str or not re.fullmatch(IDENTIFIER, data[name]):
            raise ValueError("invalid identifier")
    if type(data["task"]) is not str or data["task"] not in TASKS:
        raise ValueError("task is not allowlisted")
    if type(data["observation"]) is not bool or type(data["parameters"]) is not dict:
        raise ValueError("invalid observation or parameters type")
    params = data["parameters"]
    if data["task"] == "lab-tests":
        if set(params) != {"suite"} or type(params["suite"]) is not str or params["suite"] not in ("smoke", "geometry", "all"):
            raise ValueError("unsupported test suite")
    elif params:
        raise ValueError("task accepts no parameters")
    return data


def digest(data):
    # request_id identifies the submission; key identifies the intended effect.
    effect = {k: v for k, v in data.items() if k != "request_id"}
    return hashlib.sha256(json.dumps(effect, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
