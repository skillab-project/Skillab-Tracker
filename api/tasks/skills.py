from collections import defaultdict
from typing import Dict, List

import pandas as pd

from api.models import EscoSkill


def _find_ancestors(
    skill: str, parents: Dict[str, List[str]], parents_to_pillar: Dict[str, str]
) -> Dict[str, List[str]]:
    """
    This function finds all the ancestors of a skill.
    It essentially performs DFS on the reversed graph of the skills
    (not from parent to child, but from child to parent).

    Args:
        skill (str): The skill for which to find the ancestors
        parents (Dict[str, List[str]]): A mapping from a skill to its parents
        parents_to_pillar (Dict[str, str]): A mapping from a skill to its pillar

    Returns:
        Dict[str, List[str]]: A dict from a pillar to a list of lists (ancestors) of skills
        E.g {"K": [["K1", "K2"], ["K1", "K3"]], "L": [["L1", "L2"]], "S": [["S1"]], "T": [["T1", "T2", "T3"]]}
    """

    def dfs(node: str, path: List[str]):
        # path = child, parent, grandparent, ..., root
        path.append(node)

        # -- We reached the root of the tree --
        if node not in parents:
            # Roots don't have ancestors
            if len(path) < 2:
                return

            # If a skill is on level deeper than 4, we transfer it to 4th level
            # Just get the last 3 elements of the path (top in the hierarchy)
            # Don't include the child node (:1 part), to avoid duplicates, just the top 3 ancestor levels (-3: part)
            rest_path = path[1:][-3:]

            # Place the path in the correct pillar, only if it's not there already (different paths could have common top 3 levels)
            root = parents_to_pillar[rest_path[-1]]
            existing_paths = ancestors.get(root, [])

            if rest_path not in existing_paths:
                ancestors[root] = existing_paths + [rest_path]

        # -- We reached a normal node --
        else:
            for parent in parents[node]:
                dfs(parent, path)

        path.pop()

    ancestors = {}
    dfs(skill, [])
    return ancestors


def _levels_from_ancestors(
    ancestors: List[List[str]],
) -> List[int]:
    """
    This function finds the levels of a skill based on its ancestors and the wanted pillar.

    Args:
        ancestors (List[List[str]]): A list of ancestors of a skill
    Returns:
        List[int]: A list of levels of the skill based on the wanted pillar
    """

    # + 1 because we want to include the skill itself while not in the path
    return [len(path) + 1 for path in ancestors]


def insert_skills():
    """
    Use the esco files `skills_en.csv`, `skillGroups_en.csv` and `broaderRelationsSkillPillar_en.csv`
    to insert the skills into the database.
    """

    skills = pd.concat(
        [
            pd.read_csv(
                "api/tasks/data/skills_en.csv",
                usecols=["conceptUri", "preferredLabel", "altLabels", "description"],
            ),
            pd.read_csv(
                "api/tasks/data/skillGroups_en.csv",
                usecols=["conceptUri", "preferredLabel", "altLabels", "description"],
            ),
        ]
    )

    # We only care about codes for the pillars (K, L, S, T)
    parents_to_pillar = {
        row["conceptUri"]: row["code"]
        for _, row in pd.read_csv(
            "api/tasks/data/skillGroups_en.csv",
            usecols=["conceptUri", "code"],
        ).iterrows()
    }

    skills["altLabels"] = skills["altLabels"].fillna("").astype(str).str.split("\n")
    skills["description"] = skills["description"].fillna("")

    relationships = pd.read_csv(
        "api/tasks/data/broaderRelationsSkillPillar_en.csv",
        usecols=["conceptUri", "broaderUri"],
    )

    # parents of a skill
    parents = relationships.groupby("conceptUri")["broaderUri"].apply(list).to_dict()

    # Ancestors (Dicts - per pillar of lists of lists that go like [parent, grandparent, root]
    ancestors: pd.Series[Dict[str, List[str]]] = skills["conceptUri"].map(
        lambda x: _find_ancestors(x, parents, parents_to_pillar)
    )

    # Find children from Ancestors
    children = defaultdict(set)
    for i, id in enumerate(skills["conceptUri"]):
        for pillar_paths in ancestors.iloc[i].values():
            for path in pillar_paths:
                children[path[0]].add(id)

    skills["children"] = skills["conceptUri"].map(lambda x: list(children[x]))

    # Ancestors per pillar
    skills["knowledge_ancestors"] = ancestors.map(lambda x: x.get("K", []))
    skills["language_ancestors"] = ancestors.map(lambda x: x.get("L", []))
    skills["skill_ancestors"] = ancestors.map(lambda x: x.get("S", []))
    skills["traversal_ancestors"] = ancestors.map(lambda x: x.get("T", []))

    # Levels per pillar
    skills["knowledge_levels"] = skills["knowledge_ancestors"].map(
        _levels_from_ancestors
    )
    skills["language_levels"] = skills["language_ancestors"].map(_levels_from_ancestors)
    skills["skill_levels"] = skills["skill_ancestors"].map(_levels_from_ancestors)
    skills["traversal_levels"] = skills["traversal_ancestors"].map(
        _levels_from_ancestors
    )

    skills = [
        EscoSkill(
            id=row["conceptUri"],
            label=row["preferredLabel"],
            alternative_labels=row["altLabels"],
            description=row["description"],
            knowledge_ancestors=row["knowledge_ancestors"],
            language_ancestors=row["language_ancestors"],
            skill_ancestors=row["skill_ancestors"],
            traversal_ancestors=row["traversal_ancestors"],
            knowledge_levels=row["knowledge_levels"],
            language_levels=row["language_levels"],
            skill_levels=row["skill_levels"],
            traversal_levels=row["traversal_levels"],
            children=row["children"],
        )
        for _, row in skills.iterrows()
    ]

    EscoSkill.objects.bulk_create(skills)
