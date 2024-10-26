# Skillab Tracker

<img src="media/logo.png">

---

A **configurable** and **extensible** tracker that **fetches**, **preprocesses**, **stores** and **serves** data from different sources for skill related entities such as Courses, Job Listings, Employee Profiles, Organizational Profiles and more.

## How install for development

## How to install for production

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

If the file `deployment/storage/dump.bin` exists docker will use it automatically to restore the database.
So you can move the dump file to a server and then start the docker container.
