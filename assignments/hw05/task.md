Connecting the repository to the DB using EF:
- Ensure there is no trace of the file anywhere in the code.
- Ensure the models are located under `entities` and that the namespace matches (and does not contain any additional segments).
- Ensure the DB and `DbContext` have logical names.
- Ensure it is correctly injected.
- Ensure all functions use `async`/`await`.
