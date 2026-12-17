"""固定根阶段可逆摘要视图与提示版本，不改变业务角色版本。"""

from typing import Final, Literal

SummaryInputPolicy = Literal["summary-projection-v1"]
SUMMARY_INPUT_POLICY: Final[SummaryInputPolicy] = "summary-projection-v1"
ProjectionPromptVersion = Literal[
    "open-hypothesis-synthesis-projection-v1",
    "follow-up-synthesis-projection-v1",
    "third-round-synthesis-projection-v1",
    "hypothesis-review-projection-v1",
    "follow-up-review-projection-v1",
    "third-round-review-projection-v1",
]
PROJECTION_PROMPTS: Final[dict[str, ProjectionPromptVersion]] = {
    "dynamic-synthesis-v1": "open-hypothesis-synthesis-projection-v1",
    "dynamic-follow-up-synthesis-v1": "follow-up-synthesis-projection-v1",
    "dynamic-third-round-synthesis-v1": "third-round-synthesis-projection-v1",
    "independent-review-v1": "hypothesis-review-projection-v1",
    "independent-follow-up-review-v1": "follow-up-review-projection-v1",
    "independent-third-round-review-v1": "third-round-review-projection-v1",
}
