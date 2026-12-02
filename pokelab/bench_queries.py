"""Visible native query presets adapted to the Pokémon schema."""

import json

FILTER = {"region": "Kanto", "level": {"$gte": 50}}
PROJECT = {"_id": 0, "id": 1, "nickname": 1, "level": 1, "region": 1}
WHERE = " WHERE region='Kanto' AND level>=50"


def expression(method, *args):
    return "db.captures." + method + "(" + ", ".join(json.dumps(a) for a in args) + ")"


QUERIES = [
    {
        "id": "find_all",
        "title": "Find · ohne Filter",
        "kind": "read",
        "sql": "SELECT * FROM captures;",
        "mongo": expression("find", {}),
    },
    {
        "id": "find_filter",
        "title": "Find · mit Filter",
        "kind": "read",
        "sql": "SELECT * FROM captures" + WHERE + ";",
        "mongo": expression("find", FILTER),
    },
    {
        "id": "find_projection",
        "title": "Find · Filter & Projektion",
        "kind": "read",
        "sql": "SELECT id,nickname,level,region FROM captures" + WHERE + ";",
        "mongo": expression("find", FILTER, PROJECT),
    },
    {
        "id": "find_sorted",
        "title": "Find · Filter, Projektion & Sortierung",
        "kind": "read",
        "sql": "SELECT id,nickname,level,region FROM captures"
        + WHERE
        + " ORDER BY level DESC,id ASC;",
        "mongo": expression("find", FILTER, PROJECT) + ".sort({level: -1, id: 1})",
    },
    {
        "id": "find_related",
        "title": "Find · Spezies und Attackenanzahl",
        "kind": "read",
        "sql": "SELECT c.id,c.nickname,s.name AS species_name,COUNT(cm.move_id) AS move_count FROM captures c JOIN species s ON c.species_id=s.id LEFT JOIN capture_moves cm ON cm.capture_id=c.id GROUP BY c.id ORDER BY c.id;",
        "mongo": expression(
            "aggregate",
            [
                {
                    "$project": {
                        "_id": 0,
                        "id": 1,
                        "nickname": 1,
                        "species_name": "$species.name",
                        "move_count": {"$size": "$moves"},
                    }
                },
                {"$sort": {"id": 1}},
            ],
        ),
        "mongoRef": expression(
            "aggregate",
            [
                {
                    "$lookup": {
                        "from": "species",
                        "localField": "species_id",
                        "foreignField": "_id",
                        "as": "species",
                    }
                },
                {"$unwind": "$species"},
                {
                    "$project": {
                        "_id": 0,
                        "id": 1,
                        "nickname": 1,
                        "species_name": "$species.name",
                        "move_count": {"$size": "$move_ids"},
                    }
                },
                {"$sort": {"id": 1}},
            ],
        ),
    },
    {
        "id": "aggregate",
        "title": "Aggregation · Anzahl und Levelsumme je Typ",
        "kind": "read",
        "sql": "SELECT s.type,COUNT(*) AS count,SUM(c.level) AS level_sum FROM captures c JOIN species s ON c.species_id=s.id GROUP BY s.type ORDER BY s.type;",
        "mongo": expression(
            "aggregate",
            [
                {
                    "$group": {
                        "_id": "$species.type",
                        "count": {"$sum": 1},
                        "level_sum": {"$sum": "$level"},
                    }
                },
                {"$project": {"_id": 0, "type": "$_id", "count": 1, "level_sum": 1}},
                {"$sort": {"type": 1}},
            ],
        ),
    },
    {
        "id": "update_filter",
        "title": "Update · mit Filter",
        "kind": "write",
        "sql": "UPDATE captures SET favorite=1" + WHERE + ";",
        "mongo": expression("updateMany", FILTER, {"$set": {"favorite": True}}),
    },
    {
        "id": "update_all",
        "title": "Update · ohne Filter",
        "kind": "write",
        "sql": "UPDATE captures SET reviewed=1;",
        "mongo": expression("updateMany", {}, {"$set": {"reviewed": True}}),
    },
    {
        "id": "delete_filter",
        "title": "Delete · mit Filter",
        "kind": "write",
        "sql": "DELETE FROM captures" + WHERE + ";",
        "mongo": expression("deleteMany", FILTER),
    },
    {
        "id": "duplicate_id",
        "title": "Constraint-Test · doppelte ID",
        "kind": "constraint",
        "sql": "INSERT INTO moves(id,name,power) VALUES(2000000000,'Constraint A',1),(2000000000,'Constraint B',1);",
        "mongo": 'db.moves.insertMany([{_id: 2000000000, name: "Constraint A"}, {_id: 2000000000, name: "Constraint B"}])',
    },
]
aggregate_query = next(q for q in QUERIES if q["id"] == "aggregate")
pipeline = json.loads(aggregate_query["mongo"].split("aggregate(", 1)[1][:-1])
aggregate_query["mongoRef"] = expression(
    "aggregate",
    [
        {
            "$lookup": {
                "from": "species",
                "localField": "species_id",
                "foreignField": "_id",
                "as": "species",
            }
        },
        {"$unwind": "$species"},
        *pipeline,
    ],
)
BY_ID = {q["id"]: q for q in QUERIES}
