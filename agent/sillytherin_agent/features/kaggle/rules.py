"""Pure decisions for Kaggle picker downloads."""

from sillytherin_agent.features.kaggle.schemas import KaggleDownloadRejected


def reject_import(code: str, message: str) -> KaggleDownloadRejected:
    return {"state": "error", "error": {"code": code, "message": message}}
