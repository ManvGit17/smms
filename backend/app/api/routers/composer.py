"""AI-assisted composer endpoints: turns a transcript into editable per-platform drafts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter

from backend.app.api.deps import require
from backend.app.core.ai_adapter import AIAdapterError, get_ai_adapter
from backend.app.core.errors import ServiceUnavailable
from backend.app.core.permissions import Permission
from backend.app.core.platform_rules import validate_variant
from backend.app.core.principal import Principal
from backend.app.schemas.common import error_responses
from backend.app.schemas.composer import AdaptRequest, AdaptResponse, PlatformVariantOut

router = APIRouter(prefix="/composer", tags=["composer"])

Editor = Annotated[Principal, require(Permission.EDIT_POSTS)]


@router.post(
    "/adapt",
    response_model=AdaptResponse,
    summary="Adapt spoken or written text into editable per-platform drafts",
    description=(
        "Returns AI-generated draft variants checked against each platform's rules. "
        "Variants are never auto-published and any variant breaking a rule has "
        "`ready_to_schedule=false`."
    ),
    responses=error_responses(401, 403, 422, 503),
)
async def adapt_for_platforms(body: AdaptRequest, _: Editor) -> AdaptResponse:
    try:
        adapter = get_ai_adapter()
    except AIAdapterError as e:
        raise ServiceUnavailable(str(e)) from e

    # Deduplicate while keeping order.
    unique_platforms = list(dict.fromkeys(body.platforms))
    adapted = await adapter.adapt(body.transcript, unique_platforms, body.media_count)

    variants: list[PlatformVariantOut] = []
    for platform in unique_platforms:
        text = adapted.get(platform, body.transcript)
        issues = validate_variant(platform, text, body.media_count)
        variants.append(
            PlatformVariantOut(
                platform=platform,
                content=text,
                ai_generated=True,
                ready_to_schedule=len(issues) == 0,
                rule_issues=issues,
            )
        )
    return AdaptResponse(variants=variants, auto_published=False)
