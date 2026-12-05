# kaggle

The user's Kaggle account: connect, disconnect and short-lived access tokens for downloads, plus the "My Kaggle datasets" picker. The downloads themselves live in `datasets/clients/kaggle.py`.

| File                      | Holds                                                   |
| ------------------------- | ------------------------------------------------------- |
| `models.py`, `schemas.py` | account, listing and download data; browser payloads    |
| `service.py`              | connect, disconnect, tokens                             |
| `repository.py`           | the saved sign-in, one owner-only JSON file             |
| `clients/oauth.py`        | Kaggle's OAuth protocol (PKCE, tokens, refresh, revoke) |
| `clients/callback.py`     | one-shot listener on 127.0.0.1 for the redirect         |
| `clients/my_datasets.py`  | the datasets the account owns                           |

**Uses:** projects. **Tests:** `tests/features/kaggle/`.
