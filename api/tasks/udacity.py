"""
Udacity has a real weird structure for their site.

There are projects (courses containers) that follow a totally different structure from others.
We categorize these projects as modern or legacy based on their UI.
Furthermore, projects apart from their UI can be categorized as ones that contain multiple courses or not.

Case 1: Modern Project with Single Course
Example: Cannot find an example.

Case 2: Modern Project with Multiple Courses
Example: https://www.udacity.com/course/ai-for-business-leaders--nd054

Case 3: Legacy Project with Single Course
Example: https://www.udacity.com/course/introduction-to-data-analytics-for-business--cd0022

Case 4: Legacy Project with Multiple Courses
Example: https://www.udacity.com/course/business-analytics-with-power-bi--nd0981

Warning: Cases are not always concisest, but most likely. Maybe it's from what server the page is served.

At this point it's not working, but it could be fixed if someone gave a lot of time to it. 
"""

from typing import List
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


SELECTOR_TIMEOUT = 2.5


class Selectors:
    PAGE_NUMBER = (
        "section > *:last-child > *:last-child > *:last-child > *:nth-last-child(2)"
    )
    PROJECTS = "article a"
    SINGLE_COURSE_LEGACY_TITLE = "h1"
    SINGLE_COURSE_LEGACY_CARDS = "article"
    SINGLE_COURSE_LEGACY_PRICE = "main > div:nth-child(2) > div:last-child > div > div:last-child > div:first-of-type"
    SINGLE_COURSE_MODERN_PRICE = "main > div:nth-child(2) > div:nth-child(2) > div:nth-child(2) div:nth-child(2) > div:nth-child(2)"
    SINGLE_COURSE_LEGACY_LAST_UPDATED = "main section[data-testid='program-metadata-section'] > div > div > div:first-child span:last-child"
    MULTIPLE_COURSE_MODERN_LAST_UPDATED = "ul.chakra-card > li:last-child"
    MULTIPLE_COURSE_MODERN_TITLE = (
        "main .chakra-accordion__button > span > span:last-child"
    )
    MULTIPLE_COURSE_MODERN_ACCORDION_BUTTON = "main .chakra-accordion__button"
    MULTIPLE_COURSE_LEGACY_TITLE = "header h3"
    MULTIPLE_COURSE_LEGACY_CARDS = ".swiper-wrapper"
    MULTIPLE_COURSE_MODERN_RATING = "main ul b"
    MULTIPLE_COURSE_MODERN_LISTS = ".chakra-accordion__item ol"


logger = logging.getLogger(__name__)
SOURCE = "Udacity"


def _get_max_page(driver: WebDriver) -> int:
    return int(
        WebDriverWait(driver, SELECTOR_TIMEOUT)
        .until(EC.presence_of_element_located((By.CSS_SELECTOR, Selectors.PAGE_NUMBER)))
        .text
    )


def _get_project_urls(driver: WebDriver) -> List[str]:
    return [
        project.get_attribute("href")
        for project in WebDriverWait(driver, SELECTOR_TIMEOUT).until(
            EC.presence_of_all_elements_located(
                (
                    By.CSS_SELECTOR,
                    Selectors.PROJECTS,
                )
            )
        )
    ]


def _is_multiple_course(driver: WebDriver) -> bool:
    html_content = driver.find_element(By.TAG_NAME, "html").text.lower()
    return (
        "program outline" in html_content or "courses in this program" in html_content
    )


def _get_rating(driver: WebDriver) -> float | None:
    try:
        return float(
            WebDriverWait(driver, SELECTOR_TIMEOUT)
            .until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, Selectors.MULTIPLE_COURSE_MODERN_RATING)
                )
            )
            .text
        )
    except Exception:
        return None


def _get_price(driver: WebDriver) -> float | None:
    selectors = [
        Selectors.SINGLE_COURSE_MODERN_PRICE,
        Selectors.SINGLE_COURSE_LEGACY_PRICE,
    ]

    for selector in selectors:
        try:
            element = WebDriverWait(driver, SELECTOR_TIMEOUT * 10).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, selector))
            )
            print(element.text)
            match = re.search(r"\d+", element.text)
            if match:
                return float(match.group())
        except Exception:
            continue

    return None


def _get_last_updated(driver: WebDriver) -> datetime | None:
    selectors = [
        Selectors.MULTIPLE_COURSE_MODERN_LAST_UPDATED,
        Selectors.SINGLE_COURSE_LEGACY_LAST_UPDATED,
    ]

    for selector in selectors:
        try:
            return datetime.strptime(
                WebDriverWait(driver, SELECTOR_TIMEOUT * 3)
                .until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
                .text.lower()
                .replace("updated:", "")
                .strip(),
                "%B %d, %Y",
            )
        except Exception:
            continue

    return None


def _get_title_single_course(driver: WebDriver) -> str:
    return (
        WebDriverWait(driver, SELECTOR_TIMEOUT)
        .until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, Selectors.SINGLE_COURSE_LEGACY_TITLE)
            )
        )
        .text.strip()
    )


def _get_description_single_course(driver: WebDriver) -> str:
    return "\n".join(
        [
            article.text
            for article in WebDriverWait(driver, SELECTOR_TIMEOUT).until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, Selectors.SINGLE_COURSE_LEGACY_CARDS)
                )
            )
            if "project" not in article.text.lower()
        ]
    )


def _get_titles_multiple_courses(driver: WebDriver) -> List[str]:
    selectors = [
        Selectors.MULTIPLE_COURSE_LEGACY_TITLE,
        Selectors.MULTIPLE_COURSE_MODERN_TITLE,
    ]

    for selector in selectors:
        try:
            return [
                title.text.strip()
                for title in WebDriverWait(driver, SELECTOR_TIMEOUT).until(
                    EC.presence_of_all_elements_located((By.CSS_SELECTOR, selector))
                )
            ]
        except Exception:
            continue

    return []


def _get_descriptions_multiple_courses(driver: WebDriver) -> List[str]:
    try:
        buttons = WebDriverWait(driver, SELECTOR_TIMEOUT).until(
            EC.presence_of_all_elements_located(
                (By.CSS_SELECTOR, Selectors.MULTIPLE_COURSE_MODERN_ACCORDION_BUTTON)
            )
        )

        # CLick the accordion, buttons and wait for the content to load
        for button in buttons:
            driver.execute_script("arguments[0].click();", button)
            time.sleep(SELECTOR_TIMEOUT / 3)

        time.sleep(SELECTOR_TIMEOUT)

        return [
            lst.text
            for lst in WebDriverWait(driver, SELECTOR_TIMEOUT).until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, Selectors.MULTIPLE_COURSE_MODERN_LISTS)
                )
            )
        ]
    except Exception:
        return [
            card.text
            for card in WebDriverWait(driver, SELECTOR_TIMEOUT).until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, Selectors.MULTIPLE_COURSE_LEGACY_CARDS)
                )
            )[:-1]
            if "project" not in card.text.lower()
        ]


def get_courses():
    driver = webdriver.Remote(settings.CONFIG["SELENIUM_URL"], options=Options())
    atexit.register(driver.quit)

    driver.get("https://www.udacity.com/catalog?sort=recently-updated")

    max_page = _get_max_page(driver)
    time.sleep(SELECTOR_TIMEOUT)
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
                titles = (
                    [_get_title_single_course(driver)]
                    if not multiple_course
                    else _get_titles_multiple_courses(driver)
                )
                descriptions = (
                    [_get_description_single_course(driver)]
                    if not multiple_course
                    else _get_descriptions_multiple_courses(driver)
                )
                price = _get_price(driver)
                rating = _get_rating(driver)
                last_updated = _get_last_updated(driver)

                print(
                    f"{project_url=} {multiple_course=}, {titles=}, {descriptions=}, {price=}, {rating=}, {last_updated=}"
                )

                input("Press Enter to continue...")

                for i in range(len(titles)):
                    title = titles[i]
                    if "welcome" in title.lower():
                        continue

                    courses.append(
                        Course(
                            title=title,
                            description=descriptions[i],
                            rating=rating,
                            price=price / len(titles) if price else None,
                            last_updated=last_updated,
                            url=project_url,
                            source=SOURCE,
                            source_id=f"{project_url}_{title.lower().strip().replace(' ', '_')}",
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
                f"Sleeping for 5 minutes because of exception (most likely network issue) \n\n Exception: {e} \n\n",
                exc_info=True,
            )

            time.sleep(60 * 5)
