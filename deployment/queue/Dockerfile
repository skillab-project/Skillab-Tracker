FROM python:3.10

WORKDIR /app
COPY ./deployment/requirements.txt /app/requirements.txt
COPY ./api /app/api
COPY ./skillab /app/skillab
COPY ./manage.py /app/manage.py

RUN apt-get update && apt-get install -y netcat-traditional

RUN pip install -r requirements.txt
CMD while ! nc -z selenium 4444 || ! nc -z postgres 5432; do sleep 1; done && python manage.py qcluster
