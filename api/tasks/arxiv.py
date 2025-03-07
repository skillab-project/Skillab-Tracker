import logging
import os

from django.conf import settings
import pandas as pd

from api.models import Article, ArticleSkill
from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from api.tasks._helpers import DatabaseDict, get_skills_from_dataframe


logger = logging.getLogger(__name__)
SOURCE = "arxiv"


def get_arxiv_papers():
    """
    ## Performance notes
    The dataset is monthly updated and contains 2.6M papers.
    The script (with empty db) takes roughly 1m for 1000 papers, so 2.7M papers will take 2600m, or 43h in my machine.
    On a bad machine, this can take up to 3 days.
    Using cuda on a Nvidia 3060Ti GPU for skill extraction, the script takes around 1.5m for 10k papers. So, 2.7m papers will take around 8h.
    To use cuda, configure the device parameter in `_helpers.py`.
    """

    logger.info("Starting to get arxiv papers")

    try:
        os.environ["KAGGLE_USERNAME"] = settings.CONFIG["KAGGLE_USERNAME"]
        os.environ["KAGGLE_KEY"] = settings.CONFIG["KAGGLE_KEY"]
        import kaggle
    except KeyError:
        raise ValueError("Kaggle username and key not found in settings config")

    DATASET_SIZE = 2_601_564  # This will keep getting bigger

    CHUNK_SIZE = DatabaseDict().get("ARXIV_CHUNK_SIZE", GENERAL_BATCH_SIZE)

    kaggle.api.dataset_download_files("Cornell-University/arxiv", unzip=True)

    papers_chucks = pd.read_json(
        "arxiv-metadata-oai-snapshot.json",
        dtype=str,
        lines=True,
        chunksize=CHUNK_SIZE,
    )

    existing_article_ids = set(
        Article.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )

    for i, papers in enumerate(papers_chucks):
        try:
            papers = papers[~papers["id"].isin(existing_article_ids)]
            papers = papers.drop_duplicates(subset=["id"])
            papers = papers[
                ["id", "title", "abstract", "update_date", "authors", "doi"]
            ]

            papers["source"] = SOURCE
            papers["url"] = "https://arxiv.org/abs/" + papers["id"]

            papers["db_id"] = [
                article.id
                for article in Article.objects.bulk_create(
                    [
                        Article(
                            title=row["title"],
                            summary=row["abstract"],
                            publication_date=row["update_date"],
                            authors=row["authors"],
                            doi=row["doi"],
                            url=row["url"],
                            source=SOURCE,
                            source_id=row["id"],
                        )
                        for _, row in papers.iterrows()
                    ]
                )
            ]

            existing_article_ids.update(papers["id"])

            papers["skills"] = get_skills_from_dataframe(papers, ["title", "abstract"])

            ArticleSkill.objects.bulk_create(
                [
                    ArticleSkill(
                        skill_id=skill,
                        article_id=row["db_id"],
                    )
                    for _, row in papers.iterrows()
                    for skill in row["skills"]
                ]
            )

            if i % 10 == 0:
                logger.info(f"Chuck {i} of ~{DATASET_SIZE/CHUNK_SIZE} done.")
        except Exception as e:
            logger.error(
                f"Error on chuck {i}: {e}. Skipping to next chuck.", exc_info=True
            )

    os.remove("arxiv-metadata-oai-snapshot.json")
