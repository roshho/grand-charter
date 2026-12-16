MAX_DEPTH = 5
MAX_FIELDS = 40
MAX_ARRAY_ITEMS = 25
MAX_NODES = 250

JSON_TYPES = {type(None): "null", bool: "boolean", int: "number", float: "number",
              str: "string", list: "array", dict: "object"}


def _observe(variants, value, depth, budget):
    kind = JSON_TYPES[type(value)]
    variant = variants.setdefault(kind, {"type": kind, "observed": 0})
    variant["observed"] += 1
    if kind not in ("object", "array"):
        return
    if depth == MAX_DEPTH:
        variant["truncated"] = True
        return
    if kind == "array":
        items = variant.setdefault("items", {})
        if len(value) > MAX_ARRAY_ITEMS:
            variant["truncated"] = True
        for item in value[:MAX_ARRAY_ITEMS]:
            _observe(items, item, depth + 1, budget)
        return
    fields = variant.setdefault("properties", {})
    for name, item in value.items():
        if name not in fields:
            if len(fields) >= MAX_FIELDS or budget["remaining"] == 0:
                variant["truncated"] = True
                continue
            budget["remaining"] -= 1
            fields[name] = {}
        _observe(fields[name], item, depth + 1, budget)


def _shape(variants):
    shape = []
    for kind, variant in sorted(variants.items()):
        result = {"type": kind}
        if variant.get("truncated"):
            result["truncated"] = True
        if "items" in variant:
            result["items"] = _shape(variant["items"])
        if "properties" in variant:
            result["properties"] = [
                {"name": name, "optional": sum(value["observed"] for value in field.values()) < variant["observed"],
                 "variants": _shape(field)}
                for name, field in sorted(variant["properties"].items(), key=lambda pair: pair[0].casefold())
            ]
        shape.append(result)
    return shape


def infer_shape(values):
    variants = {}
    budget = {"remaining": MAX_NODES}
    for value in values:
        _observe(variants, value, 0, budget)
    return _shape(variants)
