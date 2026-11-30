#
# This file is licensed under the Affero General Public License (AGPL) version 3.
#
# Copyright (C) 2026 Beeper
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# See the GNU Affero General Public License for more details:
# <https://www.gnu.org/licenses/agpl-3.0.html>.
#

import logging
from typing import TYPE_CHECKING

from twisted.web.server import Request

from synapse.http.server import HttpServer
from synapse.replication.http._base import ReplicationEndpoint
from synapse.types import JsonDict, UserID

if TYPE_CHECKING:
    from synapse.server import HomeServer

logger = logging.getLogger(__name__)


class ReplicationJoinReadReceiptRestServlet(ReplicationEndpoint):
    """Write a local user's read receipt on their own invite or join event, on
    the receipts writer.

    Request format:

        POST /_synapse/replication/join_read_receipt/:room_id/:user_id

        {
            "event_ids": ["$invite", "$join"],
        }

    """

    NAME = "join_read_receipt"
    PATH_ARGS = ("room_id", "user_id")
    CACHE = False

    def __init__(self, hs: "HomeServer"):
        super().__init__(hs)

        self.handler = hs.get_receipts_handler()

    @staticmethod
    async def _serialize_payload(  # type: ignore[override]
        room_id: str, user_id: str, event_ids: list[str]
    ) -> JsonDict:
        return {"event_ids": event_ids}

    async def _handle_request(  # type: ignore[override]
        self, request: Request, content: JsonDict, room_id: str, user_id: str
    ) -> tuple[int, JsonDict]:
        await self.handler.add_join_read_receipt(
            room_id, UserID.from_string(user_id), content["event_ids"]
        )
        return 200, {}


def register_servlets(hs: "HomeServer", http_server: HttpServer) -> None:
    ReplicationJoinReadReceiptRestServlet(hs).register(http_server)
