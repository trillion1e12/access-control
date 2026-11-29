"""Main flow: login -> get a QR code -> the kiosk scans it -> Kafka -> attendance is recorded.

Run against a started system, from the repository root:

    python demo/main_flow.py

With a terminal, the script pauses for ENTER before sending each request and
after showing each response, so each step can be explained while presenting.
Without a terminal, it continues on its own and the same steps appear in the log.
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

import cv2
import requests

BASE_URL = os.environ.get("BASE_URL", "https://localhost:8443")
CA_CERT = "certs/ca.crt"
KIOSK_CERT = ("certs/kiosk.crt", "certs/kiosk.key")  # the mTLS identity of a kiosk
ADMIN = ("admin@tmc.com", "password")

LINE = "=" * 64
failed = []


def heading(title):
    print(f"\n{LINE}\n{title}\n{LINE}")


def print_banner():
    heading("MAIN FLOW - an employee passes the gate")
    print("login -> get a QR code -> the kiosk scans it -> Kafka -> attendance is recorded")


def clear_screen():
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")
    print_banner()


def pause():
    try:
        input("\nPress ENTER to continue...")
    except EOFError:
        print("\n(No terminal connected - continuing automatically)")


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def preview(value):
    return value if len(value) <= 60 else value[:57] + "..."


def send(step, method, path, note, expected, **kwargs):
    clear_screen()
    heading(f"STEP {step}: {method} {path}")
    print(note + "\n")
    print(f"Method : {method}")
    print(f"URL    : {BASE_URL}{path}")
    if kwargs.get("auth"):
        print(f"Auth   : basic, {kwargs['auth'][0]} / {kwargs['auth'][1]}")
    if kwargs.get("headers"):
        print("Headers: " + json.dumps({k: preview(str(v)) for k, v in kwargs["headers"].items()}, indent=2))
    if kwargs.get("json"):
        print("Body   : " + json.dumps(kwargs["json"], indent=2, ensure_ascii=False))
    if kwargs.get("cert"):
        print(f"TLS    : client certificate {kwargs['cert'][0]}")
    pause()
    try:
        response = requests.request(method, f"{BASE_URL}{path}", verify=CA_CERT, timeout=15, **kwargs)
    except requests.exceptions.RequestException as e:
        print(f"\nRequest error: {e}")
        failed.append(f"{method} {path}")
        return None

    print()
    print(f"Status : {response.status_code} {response.reason}")
    ctype = response.headers.get("Content-Type", "-")
    print(f"Type   : {ctype}")
    if "json" in ctype:
        print("Body   : " + json.dumps(response.json(), indent=2, ensure_ascii=False))
    elif "image" in ctype:
        print(f"Body   : <binary image, {len(response.content)} bytes>")
    else:
        print(f"Body   : {response.text}")

    ok = response.status_code == expected
    print(f"\n[{'PASS' if ok else 'FAIL'}] {method} {path}: expected HTTP {expected}, got {response.status_code}")
    if not ok:
        failed.append(f"{method} {path}")
    pause()
    return response


def main():
    # Step 1: login
    response = send(1, "POST", "/users/token",
                    "The employee logs in with email and password. The service returns\n"
                    "a JWT that every later request carries as a Bearer token.",
                    expected=200, auth=ADMIN)
    if response is None:
        finish()
        return
    token = response.text.strip().strip('"')
    headers = {"Authorization": f"Bearer {token}"}

    # Step 2: get a QR code
    response = send(2, "GET", "/qr-codes",
                    "The employee asks for a QR code. It is dynamic: valid for 60\n"
                    "seconds, single use, and carries only a random string.",
                    expected=200, headers=headers)
    if response is None:
        finish()
        return
    with open("qr.png", "wb") as file:
        file.write(response.content)
    content, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread("qr.png"))
    print(f"\nSaved the image to qr.png. Decoded the code a kiosk would read: {preview(content)}")
    pause()
    if not content:
        print("[FAIL] could not decode the QR image")
        failed.append("decode QR")
        finish()
        return

    # Step 3: the kiosk scans
    scanned_at = datetime.now(timezone.utc)
    response = send(3, "POST", "/qr-codes",
                    "The kiosk reads the code and posts what it read. Only a kiosk can\n"
                    "call this: the request must carry the kiosk client certificate,\n"
                    "checked by the gateway, otherwise it is turned away with 403.",
                    expected=200, cert=KIOSK_CERT, json={"content": content, "event": "CHECK_IN"})
    if response is None:
        finish()
        return

    # Step 4: Kafka (no HTTP call, just the story between steps)
    clear_screen()
    heading("STEP 4: Kafka - the event travels to the attendance service")
    print("The scan was stored in the outbox table and sent through Kafka; the\n"
          "attendance service records it asynchronously. Polling GET /attendances\n"
          "in the window since the scan until the record shows up.")
    pause()
    response = None
    for attempt in range(1, 11):
        try:
            response = requests.get(f"{BASE_URL}/attendances", headers=headers, verify=CA_CERT,
                                    timeout=15, params={"start": iso(scanned_at),
                                                        "end": iso(datetime.now(timezone.utc))})
            records = response.json() if response.status_code == 200 else []
        except (requests.exceptions.RequestException, ValueError):
            records = []
        fresh = [a for a in records if a.get("event") == "CHECK_IN"]
        print(f"  poll {attempt}/10 -> {len(fresh)} CHECK_IN record(s) in the window")
        if fresh:
            break
        time.sleep(1)
    pause()

    # Step 5: the attendance record
    clear_screen()
    heading(f"STEP 5: GET /attendances (poll result)")
    if response is None or response.status_code != 200:
        print(f"Status : {response.status_code if response else 'no response'}")
        print("[FAIL] the attendance record never appeared")
        failed.append("GET /attendances")
    else:
        print(f"Status : {response.status_code} {response.reason}")
        print("Body   : " + json.dumps(response.json(), indent=2, ensure_ascii=False))
        ok = any(a.get("event") == "CHECK_IN" for a in response.json())
        print(f"\n[{'PASS' if ok else 'FAIL'}] the scan became an attendance record")
        if not ok:
            failed.append("attendance record")
    pause()

    finish()


def finish():
    clear_screen()
    heading("RESULT")
    if failed:
        print("Failed steps: " + ", ".join(failed))
        print("The flow did NOT complete.")
        sys.exit(1)
    print("All steps passed: login, QR issued, scan granted, attendance recorded.")
    sys.exit(0)


if __name__ == "__main__":
    main()