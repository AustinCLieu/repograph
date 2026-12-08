from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_QUESTION_LENGTH = 1000


class AskRequest(BaseModel):
    question: str = Field(..., max_length=MAX_QUESTION_LENGTH)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("Ask a question of at least 3 characters.")
        return v


class SourceReference(BaseModel):
    id: str  # excerpt id the answer cites, e.g. "S1"
    node_id: int
    file_node_id: int  # graph node of the file, so the UI can select it
    kind: Literal["file", "class", "function"]
    name: str
    path: str
    start_line: int
    end_line: int
    url: str  # GitHub permalink at the analyzed commit
    cited: bool  # the answer cites this excerpt


class AskOut(BaseModel):
    question: str
    answer: str  # plain text with [S#] markers that refer to `sources`
    answerable: bool  # false when the retrieved code was not enough to answer
    sources: list[SourceReference]  # every excerpt the model was shown, in order; cited ones flagged
    model: str
