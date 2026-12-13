"""BLE GATT peripheral for the phone relay (Raspberry Pi, BlueZ).

UNTESTED SCAFFOLD: needs real hardware and the ``bless`` package (``pip install bless``).
It exposes the same message protocol as the TCP dev link in ``sync.RelayServer``:

* the phone subscribes to TX (notify) and writes to RX (write-with-response);
* each GATT value is one chunk from ``relay_protocol.encode``.

Exposes ``request(msg)`` with the same contract as ``RelayServer`` so ``PhoneRelayTransport``
can use either.
"""
from __future__ import annotations

import asyncio
import queue
import threading

from . import relay_protocol as rp
from .sync import Unavailable


class BlePeripheral:
    def __init__(self, name: str = "ALPR-Dash", mtu_payload: int = 180):
        self.name, self.mtu = name, mtu_payload
        self._inbox: "queue.Queue[dict]" = queue.Queue()
        self._ra = rp.Reassembler()
        self._subscribed = False
        self._msg_id = 0
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        asyncio.run_coroutine_threadsafe(self._start(), self._loop).result(timeout=20)

    async def _start(self):
        from bless import (BlessServer, GATTAttributePermissions,  # type: ignore
                           GATTCharacteristicProperties)

        self.server = BlessServer(name=self.name, loop=self._loop)
        self.server.write_request_func = self._on_write
        self.server.read_request_func = lambda *_: b""
        await self.server.add_new_service(rp.SERVICE_UUID)
        await self.server.add_new_characteristic(
            rp.SERVICE_UUID, rp.TX_CHAR_UUID, GATTCharacteristicProperties.notify, None,
            GATTAttributePermissions.readable)
        await self.server.add_new_characteristic(
            rp.SERVICE_UUID, rp.RX_CHAR_UUID, GATTCharacteristicProperties.write, None,
            GATTAttributePermissions.writeable)
        await self.server.start()

    def _on_write(self, characteristic, value: bytearray, **_):
        self._subscribed = True
        msg = self._ra.feed(bytes(value))
        if msg is not None:
            self._inbox.put(msg)

    @property
    def connected(self) -> bool:
        return self._subscribed

    def request(self, msg: dict, timeout: float = 60.0) -> dict:
        if not self._subscribed:
            raise Unavailable("no phone subscribed")
        self._msg_id += 1
        for chunk in rp.encode(msg, self._msg_id, self.mtu):
            self.server.get_characteristic(rp.TX_CHAR_UUID).value = chunk
            self.server.update_value(rp.SERVICE_UUID, rp.TX_CHAR_UUID)
        try:
            return self._inbox.get(timeout=timeout)
        except queue.Empty:
            self._subscribed = False
            raise Unavailable("phone did not answer")
