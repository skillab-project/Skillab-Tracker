# Skillab Tracker

<img src="media/logo.png">

---

A **configurable** and **extensible** tracker that **fetches**, **preprocesses**, **stores** and **serves** data from different sources for skill related entities such as Courses, Job Listings, Employee Profiles, Organizational Profiles and more.

## How to install for development

```bash
createdb skillab
cp .env.example .env # fill credentials
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py loaddata fixtures/*
python manage.py qcluster & python manage.py runserver
```

## Known Issues

-   [ ] The [ojd-daps-skills](https://github.com/nestauk/ojd_daps_skills) is really inefficient and has huge dependencies. It should be replaced with a more efficient and lightweight solution, possibly [esco-skill-extractor](https://github.com/KonstantinosPetrakis/esco-skill-extractor).
