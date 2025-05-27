#!/bin/bash

sudo docker exec postgres sh -c 'pg_dump -U $DB_USER -d $DB_NAME -Fc > /tmp/dump.bin'
sudo docker cp postgres:/tmp/dump.bin ./dump.bin
sudo docker exec postgres sh -c 'rm /tmp/dump.bin'
