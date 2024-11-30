FROM python:3.10

WORKDIR /app
COPY ./deployment/requirements.txt /app/requirements.txt
COPY ./api /app/api
COPY ./skillab /app/skillab
COPY ./manage.py /app/manage.py

RUN pip install -r requirements.txt

RUN apt-get update && apt-get install -y netcat-traditional

CMD while ! nc -z postgres 5432; do sleep 1; done && python manage.py migrate && gunicorn -w 4 --timeout 600 skillab.wsgi:application -b 0.0.0.0:8000
