# Phone link

The device can reach the backend through a phone in two ways. Both upload to the same
contributor account.

## 1. Tethering (no app work needed)

Turn on the phone's WiFi hotspot (or Bluetooth PAN) and add it to the Pi as a known
network (`nmcli dev wifi connect <hotspot> password <pw>`). To the device it's just
another network, so `HttpTransport` uploads directly over HTTPS with the device's own key.
This is the simplest path and works today.

## 2. BLE relay to the companion app

For drivers who won't turn on a hotspot. The device is a BLE GATT peripheral; the app
connects in the background, takes batches and uploads them with **its own login for the
same contributor account**. The device's API key never crosses Bluetooth.

GATT service `6a1b0001-5c3e-4f7a-9c1e-0a1b2c3d4e5f`

| Characteristic | UUID | Properties | Direction |
|---|---|---|---|
| TX | `6a1b0002-…-0a1b2c3d4e5f` | notify | device → phone |
| RX | `6a1b0003-…-0a1b2c3d4e5f` | write | phone → device |

Each GATT value is one chunk: `[flags:1][msg_id:2 big-endian][JSON bytes…]`, `flags & 1` =
last chunk. Reassemble chunks by `msg_id`, then parse JSON. Chunks are at most 180 bytes
(fits a negotiated 185-byte ATT MTU; iOS and modern Android both negotiate higher).

Messages:

```jsonc
// device -> phone
{"type":"batch","batch_id":"b7","sightings":[
  {"client_report_id":"…uuid…","plate":"7ABC123","confidence":0.97,
   "observed_at":"2026-12-01T15:07:23Z","lat":30.26727,"lon":-97.74307,"jurisdiction":"TX"}]}

// phone -> device, after POST /v1/sightings with the app's X-API-Key
{"type":"results","batch_id":"b7","results":[{"index":0,"result":"accepted","sighting_id":"…"}]}

// or, if the phone can't upload right now
{"type":"error","batch_id":"b7","code":"offline"|"auth"|"server","message":"…"}
```

The app should pass the backend's per-item results through untouched. The device marks
each item sent/rejected from them, and anything not answered stays queued. Because every
sighting carries a `client_report_id`, re-sending after a dropped connection is safe.

Pairing: the app should show the device's `device_id` (BLE advertised name `ALPR-Dash`)
and the backend should link that device to the account at registration. Use LE Secure
Connections (numeric comparison) so a stranger in the next car can't pull batches.

`phone_companion/relay_sim.py` implements the phone side over TCP for development and
tests; `device/ble_peripheral.py` is an untested scaffold of the GATT side using `bless`.
