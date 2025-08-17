"""
Currently this script lacks maintenance. If ran, it crashes with some selector not found error.
Probably because of changes in the StackExchange website layout or Bot Detection mechanisms.
It isn't actively in use right now, but might be maintainable.
"""

from typing import Callable
from io import StringIO
import logging
import atexit
import time
import json

from selenium import webdriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from django.conf import settings
import pandas as pd

from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from api.models import Profile, ProfileSkill
from api.tasks._helpers import DatabaseDict, get_skills_from_iterable


logger = logging.getLogger(__name__)


class Browser(webdriver.Remote):
    def __init__(self, max_wait_time: float = 360):
        self.max_wait_time = max_wait_time
        super().__init__(settings.CONFIG["SELENIUM_URL"], options=Options())
        self.implicitly_wait(max_wait_time)
        atexit.register(self.quit)  # make sure no hanging sessions left

    def captcha_check(self):
        if "captcha" in self.current_url:
            raise Exception("Captcha detected")

    def wait_until_page_url_startswith(self, text: str):
        def check_driver(driver):
            self.captcha_check()
            return driver.current_url.startswith(text)

        WebDriverWait(self, self.max_wait_time).until(check_driver)

        return WebDriverWait(self, self.max_wait_time).until(check_driver)

    def wait_for_element_attr_val(
        self, by: str, value: str, attr: str, val_check: Callable
    ) -> WebElement:
        def check_driver(driver):
            self.captcha_check()
            elem = driver.find_element(by, value)
            if not elem or not val_check(elem.get_attribute(attr)):
                return None
            return elem

        return WebDriverWait(self, self.max_wait_time).until(check_driver)


def login() -> Browser:
    LOGIN_URL = "https://data.stackexchange.com/account/login?returnurl=/"

    email = settings.CONFIG.get("STACKOVERFLOW_EMAIL", None)
    password = settings.CONFIG.get("STACKOVERFLOW_PASSWORD", None)

    if not email or not password:
        raise ValueError(
            "STACKOVERFLOW_EMAIL and STACKOVERFLOW_PASSWORD must be set in the environment"
        )

    browser = Browser()

    browser.get(LOGIN_URL)

    stack_overflow_button = browser.find_element(
        By.CSS_SELECTOR, ".preferred-login:nth-child(2)"
    )
    stack_overflow_button.click()

    email_field = browser.find_element(By.ID, "email")
    email_field.send_keys(email)

    password_field = browser.find_element(By.ID, "password")
    password_field.send_keys(password)

    submit_button = browser.find_element(By.ID, "submit-button")

    # Sometimes banners get on top of the button
    browser.execute_script("arguments[0].click();", submit_button)
    browser.wait_until_page_url_startswith("https://data.stackexchange.com")

    return browser


def execute_query(browser: Browser, site: str, query: str) -> pd.DataFrame:
    CREATE_QUERY_URL = f"https://data.stackexchange.com/{site}/query/new"

    browser.get(CREATE_QUERY_URL)

    # Writing to the editor is a bit tricky
    # check: https://stackoverflow.com/a/34339696/11718554
    editor = browser.find_element(By.CLASS_NAME, "CodeMirror")
    browser.execute_script(
        "arguments[0].CodeMirror.setValue(arguments[1]);", editor, query
    )

    submit_button = browser.find_element(By.ID, "submit-query")
    submit_button.click()

    results_button = browser.wait_for_element_attr_val(
        By.ID,
        "resultSetsButton",
        "href",
        lambda v: not ":" in v.replace("https://", ""),
    )

    # Fetch the data via JS and return it
    # The most hacky way to get the data,
    # but stack-exchange won't return it when using requests, maybe it tracks the session.
    href = results_button.get_attribute("href")
    data = browser.execute_async_script(
        """
            const url = arguments[0];
            const done = arguments[1];
            fetch(url)
                .then(response => response.blob())
                .then(blob => {
                    const reader = new FileReader();
                    reader.onload = () => done(reader.result);
                    reader.readAsText(blob);
                })
                .catch(error => done("DATA_ERROR"));
        """,
        href,
    )

    if data == "DATA_ERROR":
        raise Exception("Data couldn't be fetched")

    return pd.read_csv(StringIO(data))


def get_profiles():
    """
    This function uses selenium to login into stack exchange data explorer and extract profiles from the database.
    It could make more operations in the db, but don't wanna risk getting timed out.

    This routine shouldn't be called too often, it could result to captcha.

    ## Performance considerations
    * The tags result to different embedding each, so the batch size needs to be small and it takes a lot of time.
    * It takes around 1m to get 100 profiles, running on CPU. On a 3060Ti it takes around 30s to get 1000 profiles.
    * On batch size = 500 it takes around 5G of RAM or VRAM.
    * Quick math for CPU: 14 sites * 500 profiles per batch * 5 batches per call we get 35_000 profiles in 350 minutes or 6 hours.
    * Quick math for GPU: 14 sites * 500 profiles per batch * 5 batches per call we get 35_000 profiles in 17 minutes.
    """

    logger.info("Starting to fetch profiles from stack exchange data explorer.")

    database_dict = DatabaseDict()

    BATCH_SIZE = database_dict.get("STACK_BATCH_SIZE", GENERAL_BATCH_SIZE)
    BATCHES_PER_CALL = database_dict.get("STACK_BATCHES_PER_CALL", 3)

    offset = database_dict.get("STACK_CURRENT_OFFSET", 0)

    with open("api/tasks/data/stack.json", "r") as f:
        sites = json.load(f)["interesting_stacks"]

    with open("api/tasks/data/stack_query.sql", "r") as f:
        query_base = f.read()

    existing_profiles = set(Profile.objects.values_list("source", "source_id"))

    browser = login()

    for _ in range(BATCHES_PER_CALL):
        for site in sites:
            try:
                query = query_base.replace("@offset", str(offset)).replace(
                    "@next", str(BATCH_SIZE)
                )

                profiles = execute_query(browser, site, query)

                profiles.rename(
                    columns={
                        "UserId": "source_id",
                        "DisplayName": "full_name",
                        "Location": "location",
                    },
                    inplace=True,
                )

                profiles["source_id"] = profiles["source_id"].astype(str)
                profiles["content"] = profiles["AboutMe"] + profiles["Tags"]
                profiles["source"] = f"stack-{site}"

                profiles.drop(columns=["AboutMe", "Tags"], inplace=True)
                profiles.dropna(subset=["content"], inplace=True)

                inserted_profiles = Profile.objects.bulk_create(
                    [
                        Profile(**profile)
                        for profile in profiles.to_dict(orient="records")
                        if (profile["source"], profile["source_id"])
                        not in existing_profiles
                    ]
                )

                skills = get_skills_from_iterable(inserted_profiles, ["content"])

                ProfileSkill.objects.bulk_create(
                    [
                        ProfileSkill(profile_id=profile.id, skill_id=skill_id)
                        for i, profile in enumerate(inserted_profiles)
                        for skill_id in skills[i]
                    ]
                )

                existing_profiles.update(
                    [(p.source, p.source_id) for p in inserted_profiles]
                )

                logger.info(
                    f"Inserted {len(inserted_profiles)} new profiles and their skills from {site}."
                )
            except Exception as e:
                logger.error(
                    f"Exception occurred while fetching profiles from {site} with offset {offset}."
                )
                logger.error(e, exc_info=True)
                # Wait 5 minutes before retrying in case of network error
                time.sleep(60 * 5)

        offset += BATCH_SIZE
        database_dict["STACK_CURRENT_OFFSET"] = offset
