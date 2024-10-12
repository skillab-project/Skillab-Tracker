from typing import List, Iterable, Dict, Union
import requests
import zipfile
import os

import torch
from esco_skill_extractor import SkillExtractor
from django.db import models
import pandas as pd


torch.set_num_threads(os.cpu_count())
skill_extractor = None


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


def _get_skill_extractor() -> SkillExtractor:
    """
    This function lazy-loads the SkillExtractor object and returns it.

    Returns:
        SkillExtractor: The skill-extractor to use.
    """

    global skill_extractor
    if skill_extractor is None:
        skill_extractor = SkillExtractor(device="cuda")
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

    # An expression below gets messed up for dataframes without any rows, so do that check first
    if len(df) == 0:
        return []

    extractor = _get_skill_extractor()
    return extractor.get_skills(list(df[columns].apply(lambda x: " ".join(x), axis=1)))


def get_skills_from_iterable(
    iterable: Iterable[object | Dict], fields: List[str]
) -> List[List[str]]:
    """
    This function receives an iterable and a list of fields and returns a list of lists of skills.

    Args:
        iterable (Iterable[object | Dict]): The iterable to extract the skills from.
        fields (List[str]): The fields to extract the skills from (they will be concatenated).

    Returns:
        List[List[str]]: A list of lists of skills, where each element of the outer list corresponds to an element in the iterable.
    """

    if len(iterable) == 0:
        return []

    if not isinstance(iterable[0], dict):
        iterable = [vars(obj) for obj in iterable]

    df = pd.DataFrame(iterable)
    return get_skills_from_dataframe(df, fields)


def source_id_to_db_id(
    source_ids: pd.Series, model: models.Model, source: str
) -> pd.Series:
    """
    This function receives a series of source_ids, a model and a source and returns the corresponding database ids.

    Args:
        source_ids (pd.Series): The series of source_ids to convert to database ids.
        model (models.Model): The model to get the database ids from.
        source (str): The source of the data.

    Returns:
        pd.Series: A series of database ids.
    """

    mapper = dict(
        model.objects.filter(source=source, source_id__in=source_ids).values_list(
            "source_id", "id"
        )
    )

    return source_ids.map(mapper).astype("Int64")


def source_id_to_db_iterable(
    source_ids: Iterable, model: models.Model, source: str
) -> List:
    """
    This function receives an iterable of source_ids, a model and a source and returns the corresponding database ids.

    Args:
        source_ids (Iterable): The iterable of source_ids to convert to database ids.
        model (models.Model): The model to get the database ids from.
        source (str): The source of the data.

    Returns:
        List: A list of database ids.
    """

    mapper = dict(
        model.objects.filter(source=source, source_id__in=source_ids).values_list(
            "source_id", "id"
        )
    )

    return list(map(lambda x: mapper[x], source_ids))
