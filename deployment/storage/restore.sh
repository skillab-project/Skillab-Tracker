#!/bin/bash

if [ -f dump.bin ]; then
    sudo docker cp ./dump.bin postgres:/dump.bin
    sudo docker exec postgres sh -c 'pg_restore -U $DB_USER -d $DB_NAME -c /dump.bin'
    sudo docker exec postgres rm /dump.bin
else
    echo "dump.bin does not exist."
fi
