import os, re, time, ast
import logging
import pandas as pd
import urllib.parse
import requests as req
from googlesearch import search
from api.models import Profile, ProfileSkill
from api.tasks._helpers import get_skills_from_iterable
from django.db import transaction


SOURCE = "linkedin"


def google_search_for_urls():
    # --- GOOGLE SEARCH FOR URLS ---
    keywords = [
        "tech",
        "management",
        "art",
        "programming",
        "chemistry",
        "safety",
        "financial",
        "automation",
        "writing",
        "education",
        "physics",
        "music",
        "security",
        "health",
    ]

    countries = [
        "Greece",
        "Italy",
        "France",
        "Germany",
        "Spain",
        "Portugal",
        "Belgium",
        "Netherlands",
        "Sweden",
        "Norway",
        "Finland",
        "Denmark",
        "Ireland",
    ]

    url_file = "profile_urls.txt"

    for keyword in keywords:
        query = f"site:linkedin.com/in/ {keyword} {' OR '.join(countries)}"
        urls = search(query, num_results=2000)

        with open(url_file, mode="a", encoding="utf-8") as file:
            file.write("\n".join(urls) + "\n")


def remove_duplicates():
    # --- STEP 1 REMOVE DUPLICATES ---
    with open("profile_urls.txt", "r", encoding="utf-8") as file:
        text = file.read()

    urls = re.findall(r"https?://\S+", text)
    df = pd.DataFrame({"url": urls}).drop_duplicates()
    df.to_csv("unique_urls.csv", index=False)
    print("Done! Saved to unique_urls.csv")


def get_data_from_operia():
    # --- PART 2 GET THE DATA FROM OPERIA ---
    INPUT_CSV = "unique_urls.csv"
    OUTPUT_CSV = "output_data.csv"
    KEY = "ab1e22388adced99"
    BATCH_SIZE = 50
    SLEEP_BETWEEN_REQUESTS = 0.5

    df = pd.read_csv(INPUT_CSV, header=None, names=["url"])
    urls = df["url"].tolist()

    batch = []
    for i, url in enumerate(urls, start=1):
        try:
            encoded_url = urllib.parse.quote(url)
            full_url = f"https://run.operia.io/{KEY}/?url={encoded_url}"
            print(f"[{i}/{len(urls)}] Requesting: {full_url}")

            res = req.get(full_url)
            res.raise_for_status()
            data = res.json()
            data["original_url"] = url

            batch.append(data)

        except Exception as e:
            print(f" Failed to process URL: {url}\n{e}")
            continue

        if i % BATCH_SIZE == 0 or i == len(urls):
            df_out = pd.DataFrame(batch)
            if os.path.exists(OUTPUT_CSV):
                df_out.to_csv(OUTPUT_CSV, mode="a", header=False, index=False)
            else:
                df_out.to_csv(OUTPUT_CSV, index=False)
            print(f"Saved batch of {len(batch)} rows to {OUTPUT_CSV}")
            batch = []

        time.sleep(SLEEP_BETWEEN_REQUESTS)


def create_cleaned_data_csv():
    # --- PART 3 CREATE CLEANED DATA CSV ---
    df = pd.read_csv("output_data.csv")
    df["Data"] = df["Data"].apply(ast.literal_eval)
    data_df = pd.json_normalize(df["Data"])

    meta_cols = ["success", "original_url"]
    if all(col in df.columns for col in meta_cols):
        final_df = pd.concat([df[meta_cols], data_df], axis=1)
    else:
        final_df = data_df

    final_df.to_csv("cleaned_data.csv", index=False)


def insert_profiles():
    logger = logging.getLogger(__name__)
    CSV_FILE_PATH = "api/tasks/data/cleaned_data.csv"
    BATCH_SIZE = 100

    logger.info("Starting profile import from CSV...")

    try:
        # Load CSV and clean
        df = pd.read_csv(
            CSV_FILE_PATH,
            usecols=[
                "profile_id",
                "full_name",
                "about_me",
                "position",
                "original_url",
                "location",
            ],
            dtype={
                "profile_id": str,
                "full_name": str,
                "about_me": str,
                "position": str,
                "original_url": str,
                "location": str,
            },
        )

        # # Drop unnamed columns (e.g., index columns)
        # df = df.loc[:, ~df.columns.str.contains('^Unnamed')]

        # Drop completely empty rows
        df.dropna(how="all", inplace=True)

        # Rename columns
        df.rename(
            columns={
                "profile_id": "source_id",
                "full_name": "full_name",
                "about_me": "content",
                "position": "occupation",
                "original_url": "url",
                "location": "location",
            },
            inplace=True,
        )

        # Fill in values
        df["source_id"] = df["source_id"]
        df["source"] = SOURCE

        # Convert NaN to empty string
        df = df.where(pd.notnull(df), "")

        # Deduplication set
        records = df.to_dict(orient="records")
        total_inserted = 0

        for i in range(0, len(records), BATCH_SIZE):
            batch = records[i : i + BATCH_SIZE]

            profiles_to_create = [Profile(**row) for row in batch]

            Profile.objects.bulk_create(profiles_to_create, ignore_conflicts=True)

            inserted_profiles = Profile.objects.filter(
                source=SOURCE, source_id__in=[p.source_id for p in profiles_to_create]
            )

            # Create their skills
            skills = get_skills_from_iterable(inserted_profiles, ["content"])

            ProfileSkill.objects.bulk_create(
                [
                    ProfileSkill(profile_id=profile.id, skill_id=skill_id)
                    for i, profile in enumerate(inserted_profiles)
                    for skill_id in skills[i]
                ],
                ignore_conflicts=True,
            )

            total_inserted += len(profiles_to_create)

            logger.info(
                f"Inserted abatch of at most {len(profiles_to_create)} profiles."
            )

        logger.info(f"Finished importing. Total new profiles: {total_inserted}")

    except Exception as e:
        logger.exception("Error during profile import")
        print(f"Error: {e}")
