# Secrets of deploy/compose/compose.yaml

This folder holds two files that are NOT in git (see .gitignore here): `camunda_client_secret` and `payment_api_token`, one value each, no newline needed.
Make them readable for user 10001 only: `install -m 0400 -o 10001 -g 10001 /dev/null camunda_client_secret`, then write the value into it.
