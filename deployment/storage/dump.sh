#!/bin/bash

export PGPASSWORD=$DB_PASSWORD
pg_dump -F c -h $DB_HOST -p $DB_PORT -U $DB_USER $DB_NAME > dump.bin
