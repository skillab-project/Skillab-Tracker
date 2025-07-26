from typing import List, Tuple
from datetime import datetime
import logging
import atexit
import time
import re

from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from django.conf import settings
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC


from api.tasks._helpers import get_skills_from_iterable
from api.models import Course, CourseSkill


class CssClasses:
    PAGE_NUMBER = "css-11d41ak"
    PROJECTS = "css-1g1tbr5"
    FIRST_PROJECT = "css-1msstcr"
    COURSE_CONTAINER = "css-13o7eu2"
    SINGULAR_COURSE_CONTAINER = "css-1a9bgoh"
    COURSE_TITLE = "css-1jlkav3"
    SINGULAR_COURSE_TITLE = "css-vl0zfv"
    COURSE_DESCRIPTION = "css-1hhvpuc"
    MULTIPLE_COURSE_DIV = "css-1fmx7jm"
    SINGULAR_COURSE_DESCRIPTION = "css-8kqdt8"
    LESSON_TITLE = "css-22ztlu"
    LESSON_DESCRIPTION = "css-1c479hg"
    BUTTON = "css-k06ye8"
    PRICE = "css-yv94dx"
    LAST_UPDATED_ELEMENT = "p.chakra-text.css-1vs1lpm"
    RATING_ELEMENT = (
        "//div[contains(@class, 'css-1mpg011')]//div[contains(@aria-label, 'Rated')]"
    )


logger = logging.getLogger(__name__)
SOURCE = "Udacity"

# <----------Finding the page number------------>


def _get_max_page(driver: WebDriver) -> int:
    return max(
        [
            int(p.text)
            for p in driver.find_elements(By.CLASS_NAME, CssClasses.PAGE_NUMBER)
            if p.text.isdigit()
        ]
    )


def _is_multiple_course(driver: WebDriver) -> bool:
    courses_divs = driver.find_elements(By.CLASS_NAME, CssClasses.MULTIPLE_COURSE_DIV)
    found = False
    for course_div in courses_divs:
        header = course_div.find_elements(By.TAG_NAME, "header")

        if len(header) > 0:
            found = True
            break

    return found


def _get_course_containers(
    driver: WebDriver, multiple_course: bool
) -> List[WebElement]:
    if multiple_course:
        try:
            button = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located((By.CLASS_NAME, CssClasses.BUTTON))
            )

            if button:
                driver.execute_script("arguments[0].click();", button)
                time.sleep(2)  # Allow time for new courses to load
        except:
            pass
        finally:
            course_containers = WebDriverWait(driver, 10).until(
                EC.presence_of_all_elements_located(
                    (By.CLASS_NAME, CssClasses.COURSE_CONTAINER)
                ),
            )
            return [
                course_container
                for course_container in course_containers
                if not any(
                    keyword
                    in course_container.find_element(
                        By.CLASS_NAME, CssClasses.COURSE_TITLE
                    ).text.lower()
                    for keyword in ["welcome", "congratulations"]
                )
            ]
    else:
        return WebDriverWait(driver, 10).until(
            EC.presence_of_all_elements_located(
                (By.CLASS_NAME, CssClasses.SINGULAR_COURSE_CONTAINER)
            )
        )


def _get_project_urls(driver: WebDriver) -> List[str]:
    return [
        project_a.get_attribute("href")
        for project_a in WebDriverWait(driver, 10).until(
            EC.presence_of_all_elements_located(
                (
                    By.CSS_SELECTOR,
                    f".{CssClasses.FIRST_PROJECT}, .{CssClasses.PROJECTS}",
                )
            )
        )
    ]


def _get_title_description(
    driver: WebDriver, multiple_course: bool, course_container: WebElement
) -> Tuple[WebElement, WebElement]:
    if multiple_course:
        title = course_container.find_element(By.CLASS_NAME, CssClasses.COURSE_TITLE)

        description = course_container.find_element(
            By.CLASS_NAME, CssClasses.COURSE_DESCRIPTION
        )
    else:
        title = driver.find_element(By.CLASS_NAME, CssClasses.SINGULAR_COURSE_TITLE)

        description = driver.find_element(
            By.CLASS_NAME, CssClasses.SINGULAR_COURSE_DESCRIPTION
        )

    return title, description


def _get_rating(driver: WebDriver) -> float | None:
    try:
        rating_element = driver.find_element(
            By.XPATH,
            CssClasses.RATING_ELEMENT,
        )
        return (
            float(
                re.search(
                    r"(\d+\.\d+)", rating_element.get_attribute("aria-label")
                ).group(1)
            )
            * 2
        )
    except:
        return None


def _get_price(driver: WebDriver, course_containers: List[WebElement]) -> float | None:
    try:
        price_text = driver.find_element(By.CLASS_NAME, CssClasses.PRICE).text
        return float(re.search(r"\d+", price_text).group()) / len(course_containers)
    except:
        return None


def _get_last_updated_at(driver: WebDriver) -> datetime | None:
    last_updated_elements = driver.find_elements(
        By.CSS_SELECTOR, CssClasses.LAST_UPDATED_ELEMENT
    )

    for last_updated_element in last_updated_elements:
        if "last updated" in last_updated_element.text.lower():
            return datetime.strptime(
                last_updated_element.text.lower().split("last updated ")[1].strip(),
                "%B %d, %Y",
            )

    return None


def get_courses():
    driver = webdriver.Remote(settings.CONFIG["SELENIUM_URL"], options=Options())
    atexit.register(driver.quit)

    # I sort by recently updated so I can get the new results easier every time I run it
    driver.get("https://www.udacity.com/catalog?sort=recently-updated")

    max_page = _get_max_page(driver)

    logger.info(f"Starting to fetch courses from {max_page} pages.")

    for page in range(1, max_page + 1):
        existing_courses_count = Course._base_manager.filter(source=SOURCE).count()
        courses = []

        try:
            driver.get(
                f"https://www.udacity.com/catalog?sort=recently-updated&page=page-{page}"
            )

            project_urls = _get_project_urls(driver)

            for project_url in project_urls:
                driver.get(project_url)

                multiple_course = _is_multiple_course(driver)
                course_containers = _get_course_containers(driver, multiple_course)

                for course_container in course_containers:
                    title, description = _get_title_description(
                        driver, multiple_course, course_container
                    )
                    lesson_titles = course_container.find_elements(
                        By.CLASS_NAME, CssClasses.LESSON_TITLE
                    )
                    lesson_descriptions = course_container.find_elements(
                        By.CLASS_NAME, CssClasses.LESSON_DESCRIPTION
                    )

                    courses.append(
                        Course(
                            title=title.text,
                            description=description.text
                            + " ".join(
                                [
                                    lesson_titles[i].text
                                    + "\n"
                                    + lesson_descriptions[i].text
                                    + "\n"
                                    for i in range(len(lesson_titles) - 1)
                                ]
                            ),
                            rating=_get_rating(driver),
                            price=_get_price(driver, course_containers),
                            last_updated=_get_last_updated_at(driver),
                            url=project_url,
                            source=SOURCE,
                            source_id=f"{project_url}_{title.text.lower().strip().replace(" ", "_")}",
                        )
                    )

            inserted_courses = Course.objects.bulk_create(
                courses,
                update_conflicts=True,
                update_fields=[
                    "title",
                    "description",
                    "last_updated",
                    "rating",
                    "price",
                    "url",
                ],
                unique_fields=["source", "source_id"],
            )

            skills = get_skills_from_iterable(
                inserted_courses, ["title", "description"]
            )

            CourseSkill.objects.bulk_create(
                [
                    CourseSkill(course_id=inserted_courses[i].id, skill_id=skill_id)
                    for i in range(len(inserted_courses))
                    for skill_id in skills[i]
                ],
                ignore_conflicts=True,
            )

            logger.info(
                f"{len(inserted_courses)} courses and their skills have been inserted from page {page}."
            )

            new_courses_count = Course._base_manager.filter(source=SOURCE).count()
            if new_courses_count != existing_courses_count + len(inserted_courses):
                logger.info(
                    f"Early stopping at page {page} because some courses in that page already existed."
                )
                exit()

        except Exception as e:
            logger.error(
                f"Sleeping for 10 minutes because of excpetion (most likely network issue) \n\n Exception: {e} \n\n",
                exc_info=True,
            )

            time.sleep(60 * 10)
