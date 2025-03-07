#!/bin/bash

openssl req -x509 -newkey rsa:2048 -keyout PrivateKey.pem -out Cert.pem -days 365 -nodes
