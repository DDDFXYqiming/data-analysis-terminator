import { useLayoutEffect, useState } from "react";
import { readDesign, storeDesign, type PlanReviewState } from "./planDraft";

export function usePlanReview(profile: string) {
  const [owner, setOwner] = useState(profile);
  const [review, setReview] = useState<PlanReviewState | null>(() => readDesign(profile));
  const [unavailable, setUnavailable] = useState(false);

  if (owner !== profile) {
    setOwner(profile);
    setReview(readDesign(profile));
    setUnavailable(false);
  }

  useLayoutEffect(() => {
    if (review?.restored || profile !== owner) return;
    setUnavailable(!storeDesign(profile, review));
  }, [profile, owner, review]);

  return { planReview: review, setPlanReview: setReview, unavailable };
}
