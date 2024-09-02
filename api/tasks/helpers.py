from typing import List, Dict, Literal, Union
import zipfile
import os

import pandas as pd
import requests
from ojd_daps_skills.extract_skills.extract_skills import SkillsExtractor


skill_extractor = None  # Will be lazy loaded when needed to avoid long loading times


def download_file(url: str) -> str:
    """
    This function downloads a file from a given.

    Args:
        url (str): The URL of the file to download.

    Returns:
        str: The filename of the downloaded file.
    """

    with requests.get(url) as r:
        filename = url.split("/")[-1]
        with open(filename, "wb") as f:
            f.write(r.content)
        return filename


def decompress_file(filename: str, exclude: List[str] = []) -> str:
    """
    This function decompresses a file and returns the directory where the files are stored.

    Args:
        filename (str): The filename of the compressed file.
        exclude (List[str], optional): A list of files to exclude from the decompression. Defaults to [].

    Returns:
        str: The directory where the files are stored.
    """

    directory = filename.split(".")[0]
    with zipfile.ZipFile(filename, "r") as z:
        for name in z.namelist():
            if name not in exclude:
                z.extract(name, directory)
        os.remove(filename)
        return directory


def treat_na_dates(df: pd.DataFrame, date_columns: List[str]) -> pd.DataFrame:
    """
    This function makes na values None in a date column of a dataframe so that it can be inserted into the database.

    Args:
        df (pd.DataFrame): The dataframe to treat.
        date_columns (List[str]): the name of the date columns to treat.

    Returns:
        pd.DataFrame: The treated dataframe.
    """

    for column in date_columns:
        df.loc[df[column].isna(), column] = None

    return df


def extract_skills_nesta(
    texts: Union[str, List[str]]
) -> List[Union[Dict[Literal["ids"], Literal["skills"]], List[str]]]:
    """
    This function extracts skills from a given text or list of texts.

    Args:
        texts (Union[str, List[str]]: The text or list of texts to extract skills from.

    Returns:
      List[Union[Dict[Literal["ids"], Literal["skills"]], List[str]]]: A list of dictionaries containing the extracted skills and their IDs for each text.
    """

    global skill_extractor
    if skill_extractor is None:
        skill_extractor = SkillsExtractor(taxonomy_name="esco")

    data = []
    for document in skill_extractor(texts):
        mapped_skills = document._.mapped_skills
        skills = []
        ids = []
        for skill in mapped_skills:
            skills.append(skill["match_skill"])
            ids.append(skill["match_id"])
        data.append({"skills": skills, "ids": ids})

    return data
