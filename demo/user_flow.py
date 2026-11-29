"""User management flow: create -> list -> read -> update -> deactivate -> verify.

Run against a started system, from the repository root:

    python demo/user_flow.py

With a terminal, the script pauses for ENTER before sending each request and
after showing each response, so each step can be explained while presenting.
Without a terminal, it continues on its own and the same steps appear in the log.
"""

import json
import os
import sys
import time

import requests

BASE_URL = os.environ.get("BASE_URL", "https://localhost:8443")
CA_CERT = "certs/ca.crt"
ADMIN = ("admin@tmc.com", "password")

LINE = "=" * 64
failed = []
email = f"demo-{int(time.time())}@tmc.com"
body = {"email": email, "password": "password", "role": "USER", "name": "Demo User"}


def heading(title):
    print(f"\n{LINE}\n{title}\n{LINE}")


def print_banner():
    heading("USER MANAGEMENT FLOW - the admin manages employee accounts")
    print("create -> list -> read -> update -> deactivate -> verify the soft delete")


def clear_screen():
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")
    print_banner()


def pause():
    try:
        input("\nPress ENTER to continue...")
    except EOFError:
        print("\n(No terminal connected - continuing automatically)")


def send(step, method, path, note, expected, **kwargs):
    clear_screen()
    heading(f"STEP {step}: {method} {path}")
    print(note + "\n")
    print(f"Method : {method}")
    print(f"URL    : {BASE_URL}{path}")
    if kwargs.get("auth"):
        print(f"Auth   : basic, {kwargs['auth'][0]} / {kwargs['auth'][1]}")
    if kwargs.get("json"):
        print("Body   : " + json.dumps(kwargs["json"], indent=2, ensure_ascii=False))
    pause()
    try:
        response = requests.request(method, f"{BASE_URL}{path}", verify=CA_CERT, timeout=15, **kwargs)
    except requests.exceptions.RequestException as e:
        print(f"\nRequest error: {e}")
        failed.append(f"{method} {path}")
        return None

    print()
    print(f"Status : {response.status_code} {response.reason}")
    if "json" in response.headers.get("Content-Type", ""):
        print("Body   : " + json.dumps(response.json(), indent=2, ensure_ascii=False))
    else:
        print(f"Body   : {response.text}")

    ok = response.status_code == expected
    print(f"\n[{'PASS' if ok else 'FAIL'}] {method} {path}: expected HTTP {expected}, got {response.status_code}")
    if not ok:
        failed.append(f"{method} {path}")
    pause()
    return response


def main():
    user_id = None

    response = send(1, "POST", "/users",
                    "The admin creates an employee account. The role decides what the\n"
                    "account may call later.",
                    expected=200, auth=ADMIN, json=body)
    if response is not None and response.status_code == 200:
        user_id = response.json().get("id")

    response = send(2, "GET", "/users",
                    "The admin lists every account, including the one just created.",
                    expected=200, auth=ADMIN)

    path = f"/users/{user_id}"
    response = send(3, "GET", path,
                    "The admin reads one account by its id.",
                    expected=200, auth=ADMIN)

    response = send(4, "PUT", path,
                    "The admin updates the account. Fields left out of the body keep\n"
                    "their old values, so only the name changes here.",
                    expected=200, auth=ADMIN, json={"name": "Demo User Renamed"})

    response = send(5, "DELETE", path,
                    "The admin deactivates the account. This is a soft delete: the row\n"
                    "stays, only the active flag flips to false.",
                    expected=200, auth=ADMIN)

    response = send(6, "GET", path,
                    "Reading the same account again shows it still exists, with\n"
                    "active = false. A deactivated user can no longer log in or get\n"
                    "a QR code.",
                    expected=200, auth=ADMIN)
    if response is not None and response.status_code == 200:
        active = response.json().get("active")
        ok = active is False
        print(f"[{'PASS' if ok else 'FAIL'}] the account is deactivated (active = {active})")
        if not ok:
            failed.append("soft delete")
        pause()

    clear_screen()
    heading("RESULT")
    if failed:
        print("Failed steps: " + ", ".join(failed))
        print("The flow did NOT complete.")
        sys.exit(1)
    print("All steps passed: the account was created, read, updated and deactivated.")
    sys.exit(0)


if __name__ == "__main__":
    main()