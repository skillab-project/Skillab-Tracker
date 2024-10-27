#!/bin/bash

export PGPASSWORD=$DB_PASSWORD
psql -U $DB_USER -d $DB_NAME -c "CREATE EXTENSION pg_trgm;"