"""Per-platform limits and validation shared across API and AI composer."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformRule:
    name: str
    max_chars: int
    max_media: int
    needs_media: bool = False


PLATFORM_RULES: dict[str, PlatformRule] = {
    "Facebook": PlatformRule(name="Facebook", max_chars=63206, max_media=10),
    "Twitter": PlatformRule(name="X / Twitter", max_chars=280, max_media=4),
    "Instagram": PlatformRule(name="Instagram", max_chars=2200, max_media=10, needs_media=True),
    "LinkedIn": PlatformRule(name="LinkedIn", max_chars=3000, max_media=9),
    "Mastodon": PlatformRule(name="Mastodon", max_chars=500, max_media=4),
    "Bluesky": PlatformRule(name="Bluesky", max_chars=300, max_media=4),
}


def validate_variant(
    platform: str, content: str, media_count: int = 0, *, allow_empty_text: bool = False
) -> list[str]:
    """Return a list of human-readable rule violations for one platform variant."""
    rule = PLATFORM_RULES.get(platform)
    if rule is None:
        return [f"Unknown platform {platform!r}."]
    issues: list[str] = []
    if not allow_empty_text and not content.strip():
        issues.append(f"{rule.name} draft cannot be empty.")
    if len(content) > rule.max_chars:
        issues.append(
            f"{len(content) - rule.max_chars} characters over the {rule.max_chars} limit."
        )
    if media_count > rule.max_media:
        issues.append(f"{rule.name} allows at most {rule.max_media} media files.")
    if rule.needs_media and media_count == 0:
        issues.append(f"{rule.name} posts require at least one image or video.")
    return issues
