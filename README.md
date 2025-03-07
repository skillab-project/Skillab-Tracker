# Skillab Tracker

<img src="media/logo.png">

---

A **configurable** and **extensible** tracker that **fetches**, **preprocesses**, **stores** and **serves** data from different sources for skill related entities such as Courses, Job Listings, Employee Profiles, Organizational Profiles and more.

## How install for development

Prerequisites:

1. A postgresql database up and running with the `pg_trgm` extension enabled.
2. Docker for running selenium, to avoid installing all the weird binaries.

```bash
  # Installing the dependencies for the server and the cronjob queue
  pip install -r deployment/requirements.txt

  # Running selenium
  docker run -d -p 4444:4444 -p 7900:7900 --shm-size="2g" selenium/standalone-chrome:latest

  # Building and running translator (optional)
  cd deployment/translator
  docker build -t translator . 
  docker run -it -p 6000:6000 translator

  # Running translator (without using docker) (optional)
  pip install libretranslate
  libretranslate --port 6000

  # Running skill extractor
  pip install esco-skill-extractor
  python -m esco_skill_extractor --port 5000

  # Initializing the database
  python manage.py migrate
  python manage.py initdb
  # Optional: python manage.py populatedb

  # Running the server
  python manage.py runserver

  # Running the cronjob queue
  python manage.py qcluster

  # Visit http://localhost:8000
```

## How to install for production

```bash
cd deployment
cp .env.example.prod .env # configure the .env file
chmod +x ./web_server/fake-certs.sh && ./web_server/fake-certs.sh  # or use actual certificates
# Optional: cp your-dump-file deployment/storage/dump.bin

touch tasks.log # logs from tasks will be stored here
docker compose up -d
# Visit http://localhost
```

## How to create a dump and how to use it for restoring.

To create a dump:

```bash
cd deployment
source .env
cd storage
chmod +x dump.sh
./dump.sh
```

To restore a dump:

```bash
cd deployment
source .env
cd storage
chmod +x restore.sh
./restore.sh
```

If the file `deployment/storage/dump.bin` exists, docker upon creation will use it automatically to restore the database.
