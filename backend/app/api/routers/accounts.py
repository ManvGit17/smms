"""Connected social accounts."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from backend.app.api.deps import SessionDep, require
from backend.app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.schemas.accounts import (
    AccountCreate,
    AccountOut,
    BlueskyConnectIn,
    BulkAccountCreate,
    BulkAccountResult,
    OAuthStartOut,
    SkippedAccount,
)
from backend.app.schemas.common import Page, Platform, error_responses
from backend.app.services import account_service, oauth_service

router = APIRouter(prefix="/accounts", tags=["accounts"])


@router.get(
    "",
    response_model=Page[AccountOut],
    summary="Connected accounts",
    responses=error_responses(401, 403, 422),
)
async def list_accounts(
    principal: Annotated[Principal, require(Permission.VIEW_WORKSPACE)],
    session: SessionDep,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[AccountOut]:
    page = await account_service.accounts_page(session, principal.workspace_id, cursor, limit)
    return Page[AccountOut](
        items=[AccountOut.model_validate(a) for a in page.items], next_cursor=page.next_cursor
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountOut,
    summary="Connect an account",
    description="The platform's OAuth step is simulated for Facebook, Instagram, X and LinkedIn.",
    responses=error_responses(401, 403, 409, 422),
)
async def connect_account(
    body: AccountCreate,
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    session: SessionDep,
) -> AccountOut:
    account = await account_service.connect_account(
        session, principal.workspace_id, principal.user_id, body.platform, body.account_id,
        body.display_name,
    )  # fmt: skip
    return AccountOut.model_validate(account)


@router.post(
    "/bulk",
    response_model=BulkAccountResult,
    summary="Connect several accounts of one platform",
    description="Each account succeeds or is skipped on its own; the response lists both.",
    responses=error_responses(401, 403, 422),
)
async def connect_accounts_bulk(
    body: BulkAccountCreate,
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    session: SessionDep,
) -> BulkAccountResult:
    connected, skipped = await account_service.connect_many(
        session, principal.workspace_id, principal.user_id, body.platform, body.account_ids
    )
    return BulkAccountResult(
        connected=[AccountOut.model_validate(a) for a in connected],
        skipped=[SkippedAccount(**s) for s in skipped],
    )


@router.delete(
    "/{account_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Disconnect an account",
    responses=error_responses(401, 403, 404),
)
async def disconnect_account(
    account_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    session: SessionDep,
) -> Response:
    await account_service.disconnect_account(
        session, principal.workspace_id, principal.user_id, account_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/connect/{platform}",
    response_model=OAuthStartOut,
    summary="Start OAuth 2.0 + PKCE connection for a platform",
    responses=error_responses(401, 403, 422, 503),
)
async def start_oauth_connect(
    platform: Platform,
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    instance_url: Annotated[str | None, Query(max_length=255)] = None,
) -> OAuthStartOut:
    url, state = await oauth_service.start_oauth(
        platform=platform,
        workspace_id=principal.workspace_id,
        user_id=principal.user_id,
        instance_url=instance_url,
    )
    return OAuthStartOut(authorize_url=url, state=state)


@router.get(
    "/callback/{platform}",
    response_model=AccountOut,
    summary="Complete OAuth 2.0 + PKCE callback and store encrypted tokens",
    responses=error_responses(401, 403, 422, 503),
)
async def oauth_callback(
    platform: Platform,
    state: Annotated[str, Query(min_length=8, max_length=256)],
    code: Annotated[str, Query(min_length=1, max_length=512)],
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    session: SessionDep,
) -> AccountOut:
    account = await oauth_service.finish_oauth(
        session,
        platform=platform,
        state=state,
        code=code,
        expected_workspace_id=principal.workspace_id,
    )
    return AccountOut.model_validate(account)


@router.post(
    "/bluesky",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountOut,
    summary="Connect a Bluesky account via handle and App Password",
    responses=error_responses(401, 403, 422),
)
async def connect_bluesky_account(
    body: BlueskyConnectIn,
    principal: Annotated[Principal, require(Permission.MANAGE_ACCOUNTS)],
    session: SessionDep,
) -> AccountOut:
    account = await oauth_service.connect_bluesky(
        session,
        workspace_id=principal.workspace_id,
        user_id=principal.user_id,
        handle=body.handle,
        app_password=body.app_password,
        pds_url=body.pds_url,
    )
    return AccountOut.model_validate(account)
