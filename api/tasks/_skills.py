from typing import Dict, List, Literal

import pandas as pd

from api.models import EscoSkill


def _find_ancestors(skill: str, parents: Dict[str, List[str]]) -> List[List[str]]:
    """
    This function finds all the ancestors of a skill.
    It essentially performs DFS on the reversed graph of the skills
    (not from parent to child, but from child to parent).

    Args:
        skill (str): The skill for which to find the ancestors
        parents (Dict[str, List[str]]): A mapping from a skill to its parents

    Returns:
        List[List[str]]: A list of all the ancestors of the skill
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
    dfs(skill, [])
    return ancestors


def _levels_from_ancestors(
    ancestors: List[List[str]],
    parents_to_pillar: Dict[str, str],
    pillar: Literal["K", "L", "S", "T"],
) -> List[int]:
    """
    This function finds the levels of a skill based on its ancestors and the wanted pillar.

    Args:
        ancestors (List[List[str]]): A list of ancestors of a skill
        parents_to_pillar (Dict[str, str]): A mapping from a skill to its pillar
        pillar (Literal["K", "L", "S", "T"]): The pillar for which to find the levels

    Returns:
        List[int]: A list of levels of the skill based on the wanted pillar
    """

    return [len(path) for path in ancestors if parents_to_pillar[path[-1]] == pillar]


def insert_skills():
    """
    Use the esco files `skills_en.csv`, `skillGroups_en.csv` and `broaderRelationsSkillPillar_en.csv`
    to insert the skills into the database.
    """

    EscoSkill.objects.all().delete()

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

    parents_to_pillar = {
        row["conceptUri"]: row["code"]
        for _, row in pd.read_csv(
            "api/tasks/data/skillGroups_en.csv",
            usecols=["conceptUri", "code"],
        ).iterrows()
    }

    skills["altLabels"] = skills["altLabels"].astype(str).str.split("\n")

    relationships = pd.read_csv(
        "api/tasks/data/broaderRelationsSkillPillar_en.csv",
        usecols=["conceptUri", "broaderUri"],
    )

    # parents of a skill
    parents = relationships.groupby("conceptUri")["broaderUri"].apply(list).to_dict()

    skills["ancestors"] = skills["conceptUri"].map(
        lambda x: _find_ancestors(x, parents)
    )

    skills["knowledge_levels"] = skills["ancestors"].map(
        lambda ancestors: _levels_from_ancestors(ancestors, parents_to_pillar, "K")
    )

    skills["language_levels"] = skills["ancestors"].map(
        lambda ancestors: _levels_from_ancestors(ancestors, parents_to_pillar, "L")
    )

    skills["skill_levels"] = skills["ancestors"].map(
        lambda ancestors: _levels_from_ancestors(ancestors, parents_to_pillar, "S")
    )

    skills["traversal_levels"] = skills["ancestors"].map(
        lambda ancestors: _levels_from_ancestors(ancestors, parents_to_pillar, "T")
    )

    skills = [
        EscoSkill(
            id=row["conceptUri"],
            label=row["preferredLabel"],
            alternative_labels=row["altLabels"],
            description=row["description"],
            ancestors=row["ancestors"],
            knowledge_levels=row["knowledge_levels"],
            language_levels=row["language_levels"],
            skill_levels=row["skill_levels"],
            traversal_levels=row["traversal_levels"],
        )
        for _, row in skills.iterrows()
    ]

    EscoSkill.objects.bulk_create(skills)


if __name__ == "__main__":
    insert_skills()
