/** Authoritative per-platform limits (synced with backend/app/core/platform_rules.py). */
export interface PlatformRules {
  name: string;
  maxChars: number;
  maxMedia: number;
  mediaNote: string;
  needsMedia?: boolean;
}

export const PLATFORM_RULES: Record<string, PlatformRules> = {
  Facebook: { name: "Facebook", maxChars: 63206, maxMedia: 10, mediaNote: "Up to 10 images or 1 video." },
  Instagram: { name: "Instagram", maxChars: 2200, maxMedia: 10, mediaNote: "Needs at least one image or video.", needsMedia: true },
  Twitter: { name: "X / Twitter", maxChars: 280, maxMedia: 4, mediaNote: "Up to 4 images or 1 video." },
  LinkedIn: { name: "LinkedIn", maxChars: 3000, maxMedia: 9, mediaNote: "Up to 9 images or 1 video." },
  Mastodon: { name: "Mastodon", maxChars: 500, maxMedia: 4, mediaNote: "Up to 4 images or 1 video." },
  Bluesky: { name: "Bluesky", maxChars: 300, maxMedia: 4, mediaNote: "Up to 4 images." },
};

export type PlatformName = "Facebook" | "Twitter" | "Instagram" | "LinkedIn" | "Mastodon" | "Bluesky";
export const PLATFORMS = Object.keys(PLATFORM_RULES) as PlatformName[];

export function rulesFor(platform: string): PlatformRules {
  return PLATFORM_RULES[platform] ?? { name: platform, maxChars: 5000, maxMedia: 10, mediaNote: "" };
}

export interface Problem {
  level: "error" | "warning";
  text: string;
}

/** Live checks for one platform as the person types. */
export function checkPost(platform: string, content: string, mediaCount: number): Problem[] {
  const r = rulesFor(platform);
  const out: Problem[] = [];
  if (content.length > r.maxChars) out.push({ level: "error", text: `${content.length - r.maxChars} characters over the ${r.maxChars} limit.` });
  if (mediaCount > r.maxMedia) out.push({ level: "error", text: `${r.name} allows ${r.maxMedia} files; you have ${mediaCount}.` });
  if (r.needsMedia && mediaCount === 0) out.push({ level: "error", text: `${r.name} posts need an image or video.` });
  return out;
}
