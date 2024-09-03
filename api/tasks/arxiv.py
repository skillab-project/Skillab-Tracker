import os

from django.conf import settings
import pandas as pd

from api.models import Article


SOURCE = "arxiv"


def get_arxiv_papers():
    """
    The dataset is monthly updated and contains 1.7M papers.
    The insertion on the database is done in chunks of 100k papers and takes around 10 minutes.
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
        chunksize=100000,
    )

    for papers in papers_chucks:
        papers = papers[["id", "title", "abstract", "update_date", "authors", "doi"]]

        # Could drop papers included in db here from the same source

        papers["source"] = SOURCE
        papers["url"] = "https://arxiv.org/abs/" + papers["id"]

        papers.rename(
            columns={
                "id": "source_id",
                "abstract": "summary",
                "update_date": "publication_date",
            },
            inplace=True,
        )

        papers.to_csv(
            "arxiv_papers.csv",
            mode="a",
            sep="~",
            index=False,
            header=not os.path.exists("arxiv_papers.csv"),
        )

    Article.objects.from_csv("arxiv_papers.csv", delimiter="~")
    os.remove("arxiv_papers.csv")
    os.remove("arxiv-metadata-oai-snapshot.json")
