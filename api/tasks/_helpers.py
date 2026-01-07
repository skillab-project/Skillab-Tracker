from typing import List, Iterable, Dict, Union, Tuple, Any, Coroutine, Set
from io import BytesIO
import requests
import asyncio
import zipfile
import os

from django.conf import settings
from bs4 import BeautifulSoup as soup
from django.db import models
import requests as req
import pandas as pd
from PyPDF2 import PdfReader
from summa.summarizer import summarize
from googletrans import Translator

from api.models import KeyValue, Job, Organization


translator = Translator()


class DatabaseDict:
    def __init__(self):
        self.data = dict(list(KeyValue.objects.all().values_list("key", "value")))

    def __getitem__(self, key):
        data = self.data.get(key)
        try:
            return int(data)
        except ValueError:
            try:
                return float(data)
            except ValueError:
                return data

    def __setitem__(self, key, value):
        self.data[key] = str(value)
        KeyValue.objects.update_or_create(key=key, defaults={"value": str(value)})

    def get(self, key, default=None):
        if key not in self.data:
            self.__setitem__(key, default)

        return self.__getitem__(key)


def async_to_sync(awaitable: Coroutine) -> Any:
    loop = asyncio.get_event_loop()
    return loop.run_until_complete(awaitable)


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

    texts = list(df[columns].apply(lambda x: " ".join(x), axis=1))

    res = req.post(
        f"{settings.CONFIG['SKILL_EXTRACTOR_URL']}/extract-skills", json=texts
    )
    return res.json()


def get_skills_from_iterable(
    iterable: Iterable[object | Dict | None], fields: List[str]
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

    none_obj = {k: "" for k in fields}
    if not isinstance(iterable[0], dict):
        iterable = [vars(obj) if obj is not None else none_obj for obj in iterable]

    df = pd.DataFrame(iterable)
    return get_skills_from_dataframe(df, fields)


def get_occupations_from_dataframe(
    df: pd.DataFrame, columns: List[str]
) -> List[List[str]]:
    """
    This function receives a dataframe and a list of columns and returns a list of lists of occupations.

    Args:
        df (pd.DataFrame): The dataframe to extract the occupations from.
        columns (List[str]): The columns to extract the occupations from (they will be concatenated).

    Returns:
        List[List[str]]: A list of lists of occupations, where each element of the outer list corresponds to a row in the dataframe.
    """

    # An expression below gets messed up for dataframes without any rows, so do that check first
    if len(df) == 0:
        return []

    texts = list(df[columns].apply(lambda x: " ".join(x), axis=1))

    res = req.post(
        f"{settings.CONFIG['SKILL_EXTRACTOR_URL']}/extract-occupations", json=texts
    )
    return res.json()


def get_occupations_from_iterable(
    iterable: Iterable[object | Dict], fields: List[str]
) -> List[List[str]]:
    """
    This function receives an iterable and a list of fields and returns a list of lists of occupations.

    Args:
        iterable (Iterable[object | Dict]): The iterable to extract the occupations from.
        fields (List[str]): The fields to extract the occupations from (they will be concatenated).

    Returns:
        List[List[str]]: A list of lists of occupations, where each element of the outer list corresponds to an element in the iterable.
    """

    if len(iterable) == 0:
        return []

    if not isinstance(iterable[0], dict):
        iterable = [vars(obj) for obj in iterable]

    df = pd.DataFrame(iterable)
    return get_occupations_from_dataframe(df, fields)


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


def url_to_text(url: Union[str, None], max_words=300) -> str:
    """
    This function receives a URL and returns the text from the page.

    Args:
        url (str): The URL of the page to get the file containing the text from.

    Returns:
        str: The text from the file contained in the URL.
    """

    if not url:
        return ""

    try:
        res = req.get(url, timeout=30)
    except Exception:
        return ""
    if not res.ok:
        return ""

    if "pdf" in url.lower():
        mem_pdf = BytesIO(res.content)
        try:
            pdf_file = PdfReader(mem_pdf)
            text = " ".join([page.extract_text() for page in pdf_file.pages]).strip()
        except Exception:
            text = ""

    elif "html" in url.lower():
        text = soup(res.text, "html.parser").get_text().strip()
    else:
        return ""

    # Processing more than 10k words takes a lot of memory, we still get around 20 pages.
    words = text.split()[:10_000]
    text = " ".join(words)
    if not text:
        return ""

    try:
        summary = summarize(text, words=max_words)
    except Exception:
        summary = ""
    return summary.strip() or text


def translate_texts(texts: List[str]) -> List[str]:
    print("translating texts...")
    res = req.post(
        f"{settings.CONFIG['TRANSLATOR_URL']}/translate",
        json={"q": texts, "source": "auto", "target": "en", "format": "text"},
    )
    return res.json()["translatedText"]


def translate_texts_fast(texts: List[str]) -> List[str]:
    return [
        translation.text for translation in async_to_sync(translator.translate(texts))
    ]


def filter_unskilled_jobs(
    jobs: List[Job],
    organizations: List[Organization | None],
    skills: List[List[str]],
) -> Tuple[List[Job], List[List[str]]]:
    filtered_jobs: List[Job] = []
    filtered_organizations: List[Organization] = []
    filtered_skills: List[List[str]] = []

    for i, job_skills in enumerate(skills):
        if job_skills:
            filtered_jobs.append(jobs[i])
            filtered_organizations.append(organizations[i])
            filtered_skills.append(job_skills)

    return filtered_jobs, filtered_organizations, filtered_skills


def filter_unskilled_jobs_without_orgs(
    jobs: List[Job],
    skills: List[List[str]],
) -> Tuple[List[Job], List[List[str]]]:
    filtered_jobs: List[Job] = []
    filtered_skills: List[List[str]] = []

    for i, job_skills in enumerate(skills):
        if job_skills:
            filtered_jobs.append(jobs[i])
            filtered_skills.append(job_skills)

    return filtered_jobs, filtered_skills


def get_descendants(id: str, map: Dict[str, List[str]], visited: Set[str]):
    if id in map:
        for child in map[id]:
            if child not in visited:
                visited.add(child)
                get_descendants(child, map, visited)
