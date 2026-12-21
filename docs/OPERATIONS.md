# Operations: start, stop and check the Azure database

The database runs on Azure Database for PostgreSQL Flexible Server. Stop it between demos to save cost; Azure starts a stopped server again automatically after 7 days.

Values come from the git-ignored `.azure.env` file (`RG`, `PG`, `AZ_APP_ID`, `AZ_APP_SECRET`, `AZ_TENANT`).

```bash
source .azure.env
az login --service-principal -u "$AZ_APP_ID" -p "$AZ_APP_SECRET" --tenant "$AZ_TENANT" -o none

# start (about 10 minutes before a demo)
az postgres flexible-server start -g "$RG" -n "$PG"

# stop
az postgres flexible-server stop -g "$RG" -n "$PG"

# check status: Ready, Stopped, Starting or Stopping
az postgres flexible-server show -g "$RG" -n "$PG" --query state -o tsv
```

The Container App needs no action: it scales to zero when idle. The first request after idle can take 10 to 30 seconds.

[← Back to README](../README.md)
