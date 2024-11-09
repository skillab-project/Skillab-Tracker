from typing import Dict, List

import pandas as pd

from api.models import IscoOccupation


def _find_ancestors(occupation: str, parents: Dict[str, List[str]]) -> List[List[str]]:
    """
    This function finds all the ancestors of an occupation.
    It essentially performs DFS on the reversed graph of the occupations
    (not from parent to child, but from child to parent).

    Args:
        occupation (str): The occupation for which to find the ancestors
        parents (Dict[str, List[str]]): A mapping from an occupation to its parents

    Returns:
        List[List[str]]: A list of all the ancestors of the occupation
        E.g [['A', 'B', 'C'], ['A', 'B', 'D'], ['A', 'E']]
    """

    def dfs(node: str, path: List[str]):
        path.append(node)

        if node not in parents:
            if len(path) > 1:
                ancestors.append(path[1:])
        else:
            for parent in parents[node]:
                dfs(parent, path)

        path.pop()

    ancestors = []
    dfs(occupation, [])
    return ancestors


def insert_occupations():
    """
    Use the esco files `occupations_en.csv`, `ISCOGroups_en.csv` and `broaderRelationsOccPillar_en.csv`
    to insert the occupations into the database.
    """

    occupations = pd.concat(
        [
            pd.read_csv(
                "api/tasks/data/occupations_en.csv",
                usecols=["conceptUri", "preferredLabel", "altLabels", "description"],
            ),
            pd.read_csv(
                "api/tasks/data/ISCOGroups_en.csv",
                usecols=["conceptUri", "preferredLabel", "altLabels", "description"],
            ),
        ]
    )

    occupations["altLabels"] = (
        occupations["altLabels"].fillna("").astype(str).str.split("\n")
    )
    occupations["description"] = occupations["description"].fillna("")

    relationships = pd.read_csv(
        "api/tasks/data/broaderRelationsOccPillar_en.csv",
        usecols=["conceptUri", "broaderUri"],
    )

    # Parents and children of an occupation
    parents = relationships.groupby("conceptUri")["broaderUri"].apply(list).to_dict()
    children = relationships.groupby("broaderUri")["conceptUri"].apply(list).to_dict()

    # Ancestors, children and level of an occupation
    occupations["ancestors"] = occupations["conceptUri"].map(
        lambda x: _find_ancestors(x, parents)
    )

    occupations["children"] = occupations["conceptUri"].map(
        lambda x: children.get(x, [])
    )

    occupations["levels"] = occupations["ancestors"].map(
        lambda ancestors: [len(ancestor) for ancestor in ancestors]
    )

    occupations = [
        IscoOccupation(
            id=row["conceptUri"],
            label=row["preferredLabel"],
            alternative_labels=row["altLabels"],
            description=row["description"],
            ancestors=row["ancestors"],
            levels=row["levels"],
            children=row["children"],
        )
        for _, row in occupations.iterrows()
    ]

    IscoOccupation.objects.bulk_create(occupations)
