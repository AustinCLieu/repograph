from typing import Literal

from pydantic import BaseModel, ConfigDict

RepositoryStatus = Literal["pending", "parsing", "ready", "failed"]


class RepositoryCreate(BaseModel):
    github_url: str


class RepositoryCreated(BaseModel):
    id: int
    status: RepositoryStatus


class RepositoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    github_url: str
    owner: str
    name: str
    commit_hash: str
    status: RepositoryStatus
    files_parsed: int
    files_total: int
    error: str | None
