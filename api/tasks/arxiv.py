import os

from django.conf import settings
import pandas as pd

from api.models import Article, ArticleSkill
from api.tasks._helpers import get_skills_from_dataframe


SOURCE = "arxiv"


def get_arxiv_papers():
    """
    The dataset is monthly updated and contains 1.7M papers.
    The insertion on the database is done in chunks of 100k papers and takes around 10 minutes.
    The script takes roughly 1m for 1000 papers, so 1.7M papers will take 1700m, or 28h in my machine.
    On a bad machine, this can take up to 3 days.
    """

    try:
        os.environ["KAGGLE_USERNAME"] = settings.CONFIG["KAGGLE_USERNAME"]
        os.environ["KAGGLE_KEY"] = settings.CONFIG["KAGGLE_KEY"]
        import kaggle
    except KeyError:
        raise ValueError("Kaggle username and key not found in settings config")

    kaggle.api.dataset_download_files("Cornell-University/arxiv", unzip=True)

    papers_chucks = pd.read_json(
        "arxiv-metadata-oai-snapshot.json",
        dtype=str,
        lines=True,
        chunksize=1000,
    )

    Article.objects.filter(source=SOURCE).delete()

    for papers in papers_chucks:
        papers = papers[["id", "title", "abstract", "update_date", "authors", "doi"]]

        papers["source"] = SOURCE
        papers["url"] = "https://arxiv.org/abs/" + papers["id"]

        papers["skills"] = get_skills_from_dataframe(papers, ["title", "abstract"])

        inserted_papers = Article.objects.bulk_create(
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

        ArticleSkill.objects.bulk_create(
            [
                ArticleSkill(article_id=inserted_papers[i].id, skill_id=skill)
                for i, row in papers.iterrows()
                for skill in row["skills"]
            ]
        )

    os.remove("arxiv-metadata-oai-snapshot.json")
