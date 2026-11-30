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

from twisted.internet.testing import MemoryReactor

import synapse.rest.admin
from synapse.api.constants import EventTypes, HistoryVisibility, ReceiptTypes
from synapse.rest.client import login, receipts, room
from synapse.server import HomeServer
from synapse.util.clock import Clock

from tests import unittest
from tests.replication._base import BaseMultiWorkerStreamTestCase
from tests.test_utils.event_builders import make_test_pdu_event
from tests.unittest import FederatingHomeserverTestCase


class JoinReadReceiptTestCase(unittest.HomeserverTestCase):
    servlets = [
        login.register_servlets,
        receipts.register_servlets,
        synapse.rest.admin.register_servlets,
        room.register_servlets,
    ]

    def default_config(self) -> dict:
        config = super().default_config()
        config["experimental_features"] = {"beeper_join_read_receipt_enabled": True}
        return config

    def prepare(self, reactor: MemoryReactor, clock: Clock, hs: HomeServer) -> None:
        self.store = hs.get_datastores().main

        self.creator = self.register_user("creator", "pass")
        self.creator_tok = self.login("creator", "pass")
        self.room_id = self.helper.create_room_as(self.creator, tok=self.creator_tok)
        self.helper.send(self.room_id, body="Before the join", tok=self.creator_tok)

        self.joiner = self.register_user("joiner", "pass")
        self.joiner_tok = self.login("joiner", "pass")

    def _read_receipt(self, user_id: str) -> str | None:
        return self.get_success(
            self.store.get_receipts_for_user(user_id, [ReceiptTypes.READ])
        ).get(self.room_id)

    def _member_event_id(self, user_id: str) -> str | None:
        _, event_id = self.get_success(
            self.store.get_local_current_membership_for_user_in_room(
                user_id, self.room_id
            )
        )
        return event_id

    def test_join_marks_join_event_read(self) -> None:
        self.helper.join(self.room_id, self.joiner, tok=self.joiner_tok)

        self.assertEqual(
            self._read_receipt(self.joiner), self._member_event_id(self.joiner)
        )

    def _join_after_invite(self) -> str | None:
        """Invites, sends a message, then joins; returns the invite event ID."""
        self.helper.invite(
            self.room_id, self.creator, self.joiner, tok=self.creator_tok
        )
        invite_event_id = self._member_event_id(self.joiner)
        self.helper.send(self.room_id, body="Before the join", tok=self.creator_tok)
        self.assertIsNone(self._read_receipt(self.joiner))

        self.helper.join(self.room_id, self.joiner, tok=self.joiner_tok)
        self.assertNotEqual(self._member_event_id(self.joiner), invite_event_id)
        return invite_event_id

    def test_join_after_invite_marks_invite_read(self) -> None:
        invite_event_id = self._join_after_invite()

        self.assertEqual(self._read_receipt(self.joiner), invite_event_id)

    def test_join_after_invite_with_joined_history_marks_join_read(self) -> None:
        self.helper.send_state(
            self.room_id,
            EventTypes.RoomHistoryVisibility,
            {"history_visibility": HistoryVisibility.JOINED},
            tok=self.creator_tok,
        )

        self._join_after_invite()

        self.assertEqual(
            self._read_receipt(self.joiner), self._member_event_id(self.joiner)
        )

    def test_profile_change_keeps_read_receipt(self) -> None:
        self.helper.join(self.room_id, self.joiner, tok=self.joiner_tok)
        join_event_id = self._member_event_id(self.joiner)
        message_id = self.helper.send(
            self.room_id, body="Read this", tok=self.creator_tok
        )["event_id"]
        self.helper.send_read_receipt(self.room_id, message_id, tok=self.joiner_tok)

        self.helper.change_membership(
            self.room_id,
            self.joiner,
            self.joiner,
            "join",
            extra_data={"displayname": "Renamed"},
            tok=self.joiner_tok,
        )

        self.assertNotEqual(self._member_event_id(self.joiner), join_event_id)
        self.assertEqual(self._read_receipt(self.joiner), message_id)

    def test_room_creator_gets_no_join_receipt(self) -> None:
        self.assertIsNone(self._read_receipt(self.creator))


class JoinReadReceiptDisabledTestCase(unittest.HomeserverTestCase):
    servlets = JoinReadReceiptTestCase.servlets

    def test_join_without_receipt(self) -> None:
        creator = self.register_user("creator", "pass")
        creator_tok = self.login("creator", "pass")
        room_id = self.helper.create_room_as(creator, tok=creator_tok)
        joiner = self.register_user("joiner", "pass")
        joiner_tok = self.login("joiner", "pass")

        self.helper.join(room_id, joiner, tok=joiner_tok)

        receipts = self.get_success(
            self.hs.get_datastores().main.get_receipts_for_user(
                joiner, [ReceiptTypes.READ]
            )
        )
        self.assertNotIn(room_id, receipts)


class JoinReadReceiptWorkerTestCase(BaseMultiWorkerStreamTestCase):
    servlets = [
        synapse.rest.admin.register_servlets_for_client_rest_resource,
        room.register_servlets,
        login.register_servlets,
        receipts.register_servlets,
    ]

    def default_config(self) -> dict:
        config = super().default_config()
        config["experimental_features"] = {"beeper_join_read_receipt_enabled": True}
        config["stream_writers"] = {"receipts": ["worker1"]}
        config["instance_map"] = {
            "main": {"host": "testserv", "port": 8765},
            "worker1": {"host": "testserv", "port": 1001},
        }
        return config

    def test_join_off_the_receipts_writer(self) -> None:
        self.make_worker_hs("synapse.app.generic_worker", {"worker_name": "worker1"})
        store = self.hs.get_datastores().main

        creator = self.register_user("creator", "pass")
        creator_tok = self.login("creator", "pass")
        room_id = self.helper.create_room_as(creator, tok=creator_tok)
        joiner = self.register_user("joiner", "pass")
        joiner_tok = self.login("joiner", "pass")

        self.helper.join(room_id, joiner, tok=joiner_tok)
        self.replicate()

        _, join_event_id = self.get_success(
            store.get_local_current_membership_for_user_in_room(joiner, room_id)
        )
        receipts = self.get_success(
            store.get_receipts_for_user(joiner, [ReceiptTypes.READ])
        )
        self.assertEqual(receipts.get(room_id), join_event_id)


class JoinReadReceiptRemoteInviteTestCase(FederatingHomeserverTestCase):
    servlets = JoinReadReceiptTestCase.servlets

    def default_config(self) -> dict:
        config = super().default_config()
        config["experimental_features"] = {"beeper_join_read_receipt_enabled": True}
        return config

    def test_out_of_band_invite_falls_back_to_join(self) -> None:
        store = self.hs.get_datastores().main
        creator = self.register_user("creator", "pass")
        creator_tok = self.login("creator", "pass")
        room_id = self.helper.create_room_as(creator, is_public=True, tok=creator_tok)
        joiner = self.register_user("joiner", "pass")
        joiner_tok = self.login("joiner", "pass")

        remote_user = "@inviter:" + self.OTHER_SERVER_NAME
        invite_event = make_test_pdu_event(
            {
                "type": EventTypes.Member,
                "content": {"membership": "invite"},
                "room_id": room_id,
                "sender": remote_user,
                "state_key": joiner,
                "depth": 32,
                "prev_events": [],
                "auth_events": [],
                "origin_server_ts": self.clock.time_msec(),
            },
            self.get_success(store.get_room_version(room_id)),
        )
        self.get_success(
            self.hs.get_federation_handler().on_invite_request(
                origin=self.OTHER_SERVER_NAME,
                event=invite_event,
                room_version=invite_event.room_version,
            )
        )

        self.helper.join(room_id, joiner, tok=joiner_tok)

        _, join_event_id = self.get_success(
            store.get_local_current_membership_for_user_in_room(joiner, room_id)
        )
        receipts = self.get_success(
            store.get_receipts_for_user(joiner, [ReceiptTypes.READ])
        )
        self.assertEqual(receipts.get(room_id), join_event_id)
