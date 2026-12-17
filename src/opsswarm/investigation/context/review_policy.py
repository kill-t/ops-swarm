"""调查启动时可选的审查输入策略。"""

from typing import Final, Literal

from opsswarm.investigation.context.deployment_evidence_view import (
    DEPLOYMENT_VIEW_POLICIES,
    DeploymentViewPolicy,
)

ReviewSummaryFactsVersion = Literal["review-summary-facts-v1"]
REVIEW_SUMMARY_FACTS: Final[ReviewSummaryFactsVersion] = "review-summary-facts-v1"
ReviewClaimCitationsVersion = Literal["review-claim-citations-v1"]
REVIEW_CLAIM_CITATIONS: Final[ReviewClaimCitationsVersion] = "review-claim-citations-v1"
ReviewEvidencePolicy = (
    DeploymentViewPolicy | ReviewSummaryFactsVersion | ReviewClaimCitationsVersion
)
REVIEW_EVIDENCE_POLICIES = (*DEPLOYMENT_VIEW_POLICIES, REVIEW_SUMMARY_FACTS, REVIEW_CLAIM_CITATIONS)
