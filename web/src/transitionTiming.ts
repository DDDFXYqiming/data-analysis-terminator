export function reverseOffset(timing: Pick<ComputedEffectTiming, "localTime" | "delay" | "duration"> | undefined) {
  if (!timing || typeof timing.localTime !== "number" || typeof timing.duration !== "number" || timing.duration <= 0) {
    return 0;
  }
  const elapsed = (timing.localTime - (timing.delay ?? 0)) / timing.duration;
  return Math.min(1, Math.max(0, 1 - elapsed));
}
