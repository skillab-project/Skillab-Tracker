#!/bin/bash


set -a
source ../.env
set +a

sudo docker exec postgres sh -c 'pg_dump -U $DB_USER -d $DB_NAME -F c > /tmp/dump.bin'
sudo docker cp postgres:/tmp/dump.bin ./new_dump.bin
sudo docker exec postgres sh -c 'rm -rf /tmp.dump.bin'

