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

# ANSI color codes (automatically disabled when not running in an interactive terminal)
USE_COLOR = sys.stdout.isatty()
if USE_COLOR and os.name == "nt":
    os.system("")  # Enable ANSI color support on Windows CMD/PowerShell

RESET = "\033[0m" if USE_COLOR else ""
BOLD = "\033[1m" if USE_COLOR else ""
CYAN = "\033[96m" if USE_COLOR else ""
GREEN = "\033[92m" if USE_COLOR else ""
YELLOW = "\033[93m" if USE_COLOR else ""
RED = "\033[91m" if USE_COLOR else ""


def style(text, *codes):
    return f"{''.join(codes)}{text}{RESET}" if USE_COLOR else str(text)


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

    # Request details (Cyan / Yellow)
    print(f"{style('Method :', BOLD, CYAN)} {style(method, BOLD, YELLOW)}")
    print(f"{style('URL    :', BOLD, CYAN)} {style(f'{BASE_URL}{path}', CYAN)}")
    if kwargs.get("auth"):
        auth_val = f"basic, {kwargs['auth'][0]} / {kwargs['auth'][1]}"
        print(f"{style('Auth   :', BOLD, CYAN)} {style(auth_val, YELLOW)}")
    if kwargs.get("headers"):
        headers_str = json.dumps({k: preview(str(v)) for k, v in kwargs["headers"].items()}, indent=2)
        print(f"{style('Headers:', BOLD, CYAN)} {style(headers_str, CYAN)}")
    if kwargs.get("json"):
        body_str = json.dumps(kwargs["json"], indent=2, ensure_ascii=False)
        print(f"{style('Body   :', BOLD, CYAN)} {style(body_str, YELLOW)}")
    if kwargs.get("cert"):
        cert_val = f"client certificate {kwargs['cert'][0]}"
        print(f"{style('TLS    :', BOLD, CYAN)} {style(cert_val, YELLOW)}")
    pause()

    try:
        response = requests.request(method, f"{BASE_URL}{path}", verify=CA_CERT, timeout=15, **kwargs)
    except requests.exceptions.RequestException as e:
        print(f"\n{style(f'Request error: {e}', BOLD, RED)}")
        failed.append(f"{method} {path}")
        return None

    # Response details (Green on success, Red on failure)
    ok = response.status_code == expected
    res_color = GREEN if ok else RED

    print()
    status_val = f"{response.status_code} {response.reason}".strip()
    print(f"{style('Status :', BOLD, res_color)} {style(status_val, BOLD, res_color)}")
    ctype = response.headers.get("Content-Type", "-")
    print(f"{style('Type   :', BOLD, res_color)} {style(ctype, res_color)}")
    if "json" in ctype:
        res_body = json.dumps(response.json(), indent=2, ensure_ascii=False)
        print(f"{style('Body   :', BOLD, res_color)} {style(res_body, res_color)}")
    elif "image" in ctype:
        img_info = f"<binary image, {len(response.content)} bytes>"
        print(f"{style('Body   :', BOLD, res_color)} {style(img_info, res_color)}")
    else:
        print(f"{style('Body   :', BOLD, res_color)} {style(response.text, res_color)}")

    tag = style("[PASS]", BOLD, GREEN) if ok else style("[FAIL]", BOLD, RED)
    print(f"\n{tag} {method} {path}: expected HTTP {expected}, got {response.status_code}")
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
    print(f"\nSaved the image to qr.png. Decoded the code a kiosk would read: {style(preview(content), BOLD, YELLOW)}")
    pause()
    if not content:
        print(f"{style('[FAIL]', BOLD, RED)} could not decode the QR image")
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
        status_err = response.status_code if response else 'no response'
        print(f"{style('Status :', BOLD, RED)} {style(status_err, BOLD, RED)}")
        print(f"{style('[FAIL]', BOLD, RED)} the attendance record never appeared")
        failed.append("GET /attendances")
    else:
        status_val = f"{response.status_code} {response.reason}".strip()
        res_body = json.dumps(response.json(), indent=2, ensure_ascii=False)
        print(f"{style('Status :', BOLD, GREEN)} {style(status_val, BOLD, GREEN)}")
        print(f"{style('Body   :', BOLD, GREEN)} {style(res_body, GREEN)}")
        ok = any(a.get("event") == "CHECK_IN" for a in response.json())
        tag = style("[PASS]", BOLD, GREEN) if ok else style("[FAIL]", BOLD, RED)
        print(f"\n{tag} the scan became an attendance record")
        if not ok:
            failed.append("attendance record")
    pause()

    finish()


def finish():
    clear_screen()
    heading("RESULT")
    if failed:
        print(style("Failed steps: " + ", ".join(failed), BOLD, RED))
        print("The flow did NOT complete.")
        sys.exit(1)
    print(style("All steps passed: login, QR issued, scan granted, attendance recorded.", BOLD, GREEN))
    sys.exit(0)


if __name__ == "__main__":
    main()