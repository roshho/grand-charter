from collections import defaultdict

from ..common import json_bytes


def reference(item):
    return {field: item[field] for field in ("schema", "name")}


def review_schema(snapshot, matching_indexes):
    findings = []

    def add(code, title, objects, evidence, action):
        findings.append(dict(code=code, title=title, objects=objects, evidence=evidence, action=action))

    by_label_set = defaultdict(list)
    for enum in snapshot["types"]:
        if enum["kind"] != "enum":
            continue
        objects = [reference(enum)]
        if enum["enumDependents"] == 0 and not enum.get("extension"):
            add("enum-without-dependents", "Enum has no recorded dependents", objects,
                ["PostgreSQL records no dependencies on the enum or its array type."],
                "Check application source, migrations, and queries for this type before planning its removal.")
        by_label = defaultdict(list)
        for label in enum["labels"]:
            by_label[label.strip().lower()].append(label)
        collisions = [", ".join(json_bytes(label).decode() for label in labels)
                      for labels in by_label.values() if len(labels) > 1]
        if collisions:
            add("similar-enum-labels", "Enum labels differ only by case or spacing", objects, collisions,
                "Confirm which spellings represent the same state, then map stored values and application inputs to the chosen label.")
        if enum["labels"]:
            by_label_set[tuple(sorted(enum["labels"]))].append(enum)

    for group in by_label_set.values():
        if len(group) < 2:
            continue
        evidence = []
        for enum in group:
            summary = (f'{enum["schema"]}.{enum["name"]} · {json_bytes(enum["labels"]).decode()}'
                       f' · {enum["enumDependents"]} catalog dependents')
            if enum.get("extension"):
                summary += f' · extension {enum["extension"]}'
            evidence.append(summary)
        add("matching-enum-labels", "Enum types share the same labels", list(map(reference, group)), evidence,
            "Confirm the types represent the same business state and check their comparison order and dependencies before consolidating them.")

    for index in matching_indexes:
        schema, table, names = (index[key] for key in ("schema", "table", "names"))
        add("matching-indexes", "Matching B-tree indexes", [dict(schema=schema, name=name, table=table) for name in names],
            [f"{schema}.{table} has {len(names)} matching non-unique indexes."],
            "Review index usage and query plans before choosing which index to keep.")

    for relation in snapshot["relations"]:
        for index in relation["indexes"]:
            if index.get("valid") is False:
                add("invalid-index", "Invalid index",
                    [dict(schema=relation["schema"], name=index["name"], table=relation["name"])],
                    [index["definition"]], "Check for an active build or rebuild before planning repair.")
    return findings
