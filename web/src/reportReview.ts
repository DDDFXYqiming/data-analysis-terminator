import type { components } from "./api-types.gen";

type FindingReview = components["schemas"]["FindingReview"];

export function contentNeedsReview(review?: FindingReview | null) {
  return Boolean(review?.checks?.length || review?.artifactChecks?.some(check => check.status !== "verified"));
}
