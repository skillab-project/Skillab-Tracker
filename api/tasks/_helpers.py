from typing import List

import pandas as pd
from esco_skill_extractor import SkillExtractor


skill_extractor = None


def _get_skill_extractor() -> SkillExtractor:
    """
    This function lazy-loads the SkillExtractor object and returns it.

    Returns:
        SkillExtractor: _description_
    """

    global skill_extractor
    if skill_extractor is None:
        skill_extractor = SkillExtractor()
    return skill_extractor


def get_skills_from_dataframe(df: pd.DataFrame, columns: List[str]) -> List[List[str]]:
    """
    This function receives a dataframe and a list of columns and returns a list of lists of skills.

    Args:
        df (pd.DataFrame): The dataframe to extract the skills from.
        columns (List[str]): The columns to extract the skills from (they will be concatenated).

    Returns:
        List[List[str]]: A list of lists of skills, where each element of the outer list corresponds to a row in the dataframe.
    """

    extractor = _get_skill_extractor()

    return [
        [f"http://data.europa.eu/esco/skill/{skill['id']}" for skill in skills]
        for skills in extractor.get_skills(
            list(df[columns].apply(lambda x: " ".join(x), axis=1))
        )
    ]
