# keycloak/ — realm import directory

This directory is mounted into the Keycloak container at
`/opt/keycloak/data/import` and consumed by `start-dev --import-realm`.

**Step 03 scaffold:** it is empty of realm files on purpose. Keycloak still boots
healthy with nothing to import. The `acme` realm export (three roles —
`sales_user`, `support_user`, `admin` — plus test users and the `acme-app` client)
is authored in **step 04** and dropped here as `acme-realm.json`.
