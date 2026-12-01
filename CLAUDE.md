# electronicsComponents (component DB + KiCad libraries)

- `list_of_components.csv` is the source of truth; scripts build KiCad libs into `build/`.
- Run via `./run.sh` or `pipenv run python <script>.py`.
- `api_keys.txt` holds distributor API keys: NEVER read or print it. TODO: move keys to env vars.
