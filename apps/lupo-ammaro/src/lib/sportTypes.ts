export const SPORT_META = {
  ride: { label: "Strada", short: "STR", color: "var(--c-blue)", cycling: true },
  mtb: { label: "MTB", short: "MTB", color: "var(--c-green)", cycling: true },
  gravel: { label: "Gravel", short: "GRV", color: "var(--c-yellow)", cycling: true },
  virtual_ride: { label: "Indoor", short: "IND", color: "var(--c-purple)", cycling: true },
  ebike: { label: "E-bike", short: "E", color: "var(--c-cyan)", cycling: true },
  run: { label: "Corsa", short: "RUN", color: "var(--c-orange)", cycling: false },
  trail_run: { label: "Trail", short: "TRL", color: "var(--c-orange)", cycling: false },
  walk: { label: "Camminata", short: "WALK", color: "var(--c-grey)", cycling: false },
  hike: { label: "Escursione", short: "HIK", color: "var(--c-stone)", cycling: false },
  swim: { label: "Nuoto", short: "SWM", color: "var(--c-sky)", cycling: false },
  strength: { label: "Forza", short: "GYM", color: "var(--c-pink)", cycling: false },
  other: { label: "Altro", short: "ALT", color: "var(--c-grey)", cycling: false },
};

const STRAVA_MAP = {
  Ride: "ride",
  MountainBikeRide: "mtb",
  GravelRide: "gravel",
  VirtualRide: "virtual_ride",
  EBikeRide: "ebike",
  EMountainBikeRide: "ebike",
  Run: "run",
  TrailRun: "trail_run",
  VirtualRun: "run",
  Walk: "walk",
  Hike: "hike",
  Swim: "swim",
  WeightTraining: "strength",
  Workout: "strength",
};

export function sportFromStrava(sportType: string | undefined): string {
  if (!sportType) return "other";
  return (STRAVA_MAP as Record<string, string>)[sportType] ?? "other";
}

export function isCycling(sport?: string): boolean {
  if (!sport) return true;
  return (SPORT_META as Record<string, { cycling: boolean }>)[sport]?.cycling ?? false;
}

export function sportLabel(sport?: string): string {
  return (SPORT_META as Record<string, { label: string }>)[sport ?? ""]?.label ?? "Bici";
}

export function sportColor(sport?: string): string {
  return (SPORT_META as Record<string, { color: string }>)[sport ?? ""]?.color ?? "var(--c-blue)";
}
