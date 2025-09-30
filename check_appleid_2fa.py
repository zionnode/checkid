#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_appleid_2fa.py
--------------------------------
Batch-check whether a list of Apple IDs require Two-Factor Authentication (2FA).
It attempts a real sign-in on appleid.apple.com and observes whether a 2FA prompt appears.
This script runs LOCALLY on your machine. It does not send your credentials anywhere else.

⚠️ Important caveats:
- Apple may trigger bot-detection, CAPTCHA, or login throttling when automating sign-in.
- Use at your own risk; too many rapid attempts can lock accounts temporarily.
- Run in headed (non-headless) mode for best reliability, and be prepared to solve any CAPTCHA manually.
- If a trusted device prompts you for approval, Playwright will still detect that 2FA is required.

Outputs:
- results.csv with columns: apple_id, status, note, screenshot_path

Statuses:
- 2FA_REQUIRED: A verification code/approval was requested after password.
- NO_2FA_LOGIN_SUCCESS: Logged in without 2FA prompt (rare nowadays).
- WRONG_PASSWORD_OR_BLOCKED: Password error, account locked, or unexpected rejection before 2FA.
- UNKNOWN: Could not confidently determine (see note and screenshot).

Usage:
1) pip install -r requirements.txt
2) python -m playwright install
3) python check_appleid_2fa.py --csv accounts.csv
   (Optionally: --headless to run headless, --slowmo 200 to slow steps, --max 10 to limit accounts)
"""

import argparse
import csv
import random
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError

APPLE_SIGNIN_URL = "https://appleid.apple.com/sign-in"  # direct sign-in route
DEFAULT_TIMEOUT_MS = 30000

def human_sleep(a=0.7, b=1.8):
    time.sleep(random.uniform(a, b))

def write_result(writer, apple_id, status, note, screenshot_path):
    writer.writerow({
        "apple_id": apple_id,
        "status": status,
        "note": note,
        "screenshot_path": str(screenshot_path) if screenshot_path else ""
    })

def ensure_dir(p: Path):
    p.mkdir(parents=True, exist_ok=True)
    return p

def locate_auth_iframe(page):
    """Apple wraps auth in an iframe named/ID like 'aid-auth-widget-iFrame'.
    Return a FrameLocator if present, else None."""
    try:
        # Try common patterns
        fl = page.frame_locator("iframe[name='aid-auth-widget-iFrame']")
        # Assert the frame exists by waiting for it to attach briefly
        fl.locator("input").first.wait_for(timeout=5000)
        return fl
    except Exception:
        try:
            fl = page.frame_locator("iframe#aid-auth-widget-iFrame")
            fl.locator("input").first.wait_for(timeout=5000)
            return fl
        except Exception:
            return None

def fill_apple_id_and_password(page, apple_id, password):
    """Fill Apple ID, then continue, then fill password. Returns a tuple (frame, note)."""
    note_parts = []
    # Wait for the auth iframe or fall back to page
    fl = locate_auth_iframe(page)
    target = fl if fl is not None else page

    # 1) Apple ID field
    # Try multiple selectors for robustness (English/Chinese/localized)
    selectors_id = [
        "#account_name_text_field",
        "input[name='accountName']",
        "input#aid-auth-widget-iFrame-account-name",
        "input[autocomplete='username']",
        "input[placeholder*='Apple ID']",
        "input[placeholder*='Apple ID']",
        "input[aria-label*='Apple ID']",
        "input[aria-label*='Apple\u00A0ID']",
        "input[placeholder*='Apple 账户']",
        "input[placeholder*='Apple 帐号']",
        "input[placeholder*='电子邮件']",
    ]
    filled_id = False
    for sel in selectors_id:
        try:
            target.locator(sel).fill(apple_id, timeout=8000)
            filled_id = True
            break
        except Exception:
            continue
    if not filled_id:
        # Try using label
        try:
            target.get_by_label("Apple ID").fill(apple_id, timeout=8000)
            filled_id = True
        except Exception:
            pass

    if not filled_id:
        raise RuntimeError("Could not find Apple ID input field. UI changed or blocked.")

    human_sleep()

    # Click Continue / Arrow button
    selectors_continue = [
        "button#sign-in",
        "button[type='submit']",
        "button:has-text('Continue')",
        "button:has-text('继续')",
        "button:has-text('登录')",
        "button:has-text('Sign in')",
        "button:has-text('下一步')",
        "[data-testid='sign-in']",
    ]
    clicked_continue = False
    for sel in selectors_continue:
        try:
            target.locator(sel).click(timeout=8000)
            clicked_continue = True
            break
        except Exception:
            continue
    if not clicked_continue:
        # Try press Enter on the ID field
        try:
            target.locator(selectors_id[0]).press("Enter", timeout=5000)
            clicked_continue = True
        except Exception:
            pass

    if not clicked_continue:
        raise RuntimeError("Could not click Continue/Sign-in after Apple ID.")

    human_sleep(1.0, 2.0)

    # 2) Password
    selectors_pwd = [
        "#password_text_field",
        "input[name='password']",
        "input[autocomplete='current-password']",
        "input[type='password']"
    ]
    filled_pwd = False
    # Password may appear in the same iframe or a new re-rendered one
    fl2 = locate_auth_iframe(page)
    target2 = fl2 if fl2 is not None else page

    for sel in selectors_pwd:
        try:
            target2.locator(sel).fill(password, timeout=10000)
            filled_pwd = True
            break
        except Exception:
            continue

    if not filled_pwd:
        # Try label-based lookup
        try:
            target2.get_by_label("Password").fill(password, timeout=8000)
            filled_pwd = True
        except Exception:
            pass

    if not filled_pwd:
        raise RuntimeError("Could not find Password field. UI changed or blocked.")

    human_sleep()

    # Submit password
    submitted = False
    for sel in selectors_continue:
        try:
            target2.locator(sel).click(timeout=8000)
            submitted = True
            break
        except Exception:
            continue
    if not submitted:
        try:
            target2.locator(selectors_pwd[0]).press("Enter", timeout=5000)
            submitted = True
        except Exception:
            pass

    if not submitted:
        raise RuntimeError("Could not submit password.")

    human_sleep(1.0, 2.0)

    return target2, "; ".join(note_parts)

def detect_outcome(page):
    """
    After submitting password, determine whether 2FA is required.
    Heuristics:
    - Look for texts like "Verification code", "Enter the verification code", "验证码".
    - Presence of code input boxes (typically 6 inputs).
    - If redirected to account.apple.com or appleid.apple.com/manage without 2FA, consider NO_2FA_LOGIN_SUCCESS.
    - Detect password error messages.
    """
    # Allow a short window for the next screen to load
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PWTimeoutError:
        pass

    # Check for 2FA indicators (in page or iframe)
    texts_2fa = [
        "Verification code",
        "Enter the verification code",
        "Two-Factor Authentication",
        "Two‑Factor Authentication",
        "双重认证",
        "验证码",
        "输入验证码",
        "输入六位数验证码",
    ]
    inputs_six = ["input[name='digit{}']".format(i) for i in range(1,7)]

    # Look inside iframe too
    fl = locate_auth_iframe(page)
    targets = [page] + ([fl] if fl is not None else [])

    for target in targets:
        try:
            # Obvious text markers
            for txt in texts_2fa:
                if target.locator(f"text={txt}").first.is_visible(timeout=2000):
                    return "2FA_REQUIRED", f"Found text marker: {txt}"
        except Exception:
            pass

        # 6 code boxes heuristic
        try:
            cnt = 0
            for sel in inputs_six:
                if target.locator(sel).count() > 0:
                    cnt += target.locator(sel).count()
            if cnt >= 6:
                return "2FA_REQUIRED", "Detected 6-digit verification code inputs"
        except Exception:
            pass

    # Password error?
    error_markers = [
        "Your Apple ID or password was entered incorrectly",
        "Incorrect Apple ID or password",
        "Apple ID 或密码不正确",
        "密码不正确",
        "此 Apple ID 已被锁定",
        "locked for security reasons",
        "We\u2019ve locked your account",
        "Too many attempts",
    ]
    for target in targets:
        for txt in error_markers:
            try:
                if target.locator(f"text={txt}").first.is_visible(timeout=2000):
                    return "WRONG_PASSWORD_OR_BLOCKED", txt
            except Exception:
                continue

    # Logged in without 2FA?
    # Look for account management UI markers
    logged_in_markers = [
        "Security",
        "Two-Factor Authentication",
        "Personal Information",
        "Sign Out",
        "Password & Security",
        "双重认证",
        "密码与安全性",
        "退出登录",
    ]
    try:
        # If we see "Manage your Apple ID" sections, assume success without 2FA.
        for txt in logged_in_markers:
            if page.locator(f"text={txt}").first.is_visible(timeout=2000):
                return "NO_2FA_LOGIN_SUCCESS", f"Found account UI marker: {txt}"
    except Exception:
        pass

    return "UNKNOWN", "No clear 2FA or error markers found"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, help="Path to accounts.csv (columns: apple_id,password)")
    parser.add_argument("--headless", action="store_true", help="Run in headless mode (less reliable)")
    parser.add_argument("--slowmo", type=int, default=0, help="Slow down automation steps in ms")
    parser.add_argument("--max", type=int, default=0, help="Max number of accounts to process (0 = all)")
    args = parser.parse_args()

    csv_path = Path(args.csv).expanduser().resolve()
    assert csv_path.exists(), f"{csv_path} not found"

    out_dir = ensure_dir(Path("appleid_2fa_artifacts"))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshots_dir = ensure_dir(out_dir / f"screens_{ts}")
    results_path = out_dir / f"results_{ts}.csv"

    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = list(csv.DictReader(f))
    if args.max and args.max > 0:
        reader = reader[:args.max]

    with open(results_path, "w", newline="", encoding="utf-8") as out_f:
        writer = csv.DictWriter(out_f, fieldnames=["apple_id", "status", "note", "screenshot_path"])
        writer.writeheader()

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=args.headless, slow_mo=args.slowmo)
            context = browser.new_context(locale="en-US")  # locale can be changed if your UI is Chinese
            page = context.new_page()

            for i, row in enumerate(reader, 1):
                apple_id = (row.get("apple_id") or "").strip()
                password = (row.get("password") or "").strip()
                if not apple_id or not password:
                    write_result(writer, apple_id, "UNKNOWN", "Missing apple_id or password", "")
                    continue

                # New clean context per account reduces cross-account mixing
                try:
                    context.close()
                except Exception:
                    pass
                context = browser.new_context(locale="en-US")
                page = context.new_page()

                try:
                    page.goto(APPLE_SIGNIN_URL, timeout=DEFAULT_TIMEOUT_MS)
                except Exception as e:
                    # Try fallback to home page then click sign-in
                    try:
                        page.goto("https://appleid.apple.com/", timeout=DEFAULT_TIMEOUT_MS)
                        # Find a sign-in button/link
                        page.get_by_role("link", name="Sign in").click(timeout=10000)
                    except Exception as e2:
                        shot = screenshots_dir / f"{i:03d}_{apple_id}_load_failed.png"
                        try:
                            page.screenshot(path=str(shot), full_page=True)
                        except Exception:
                            shot = ""
                        write_result(writer, apple_id, "UNKNOWN", f"Failed to load sign-in: {e2}", shot)
                        continue

                human_sleep(1.0, 2.0)

                status = "UNKNOWN"
                note = ""

                try:
                    _, note0 = fill_apple_id_and_password(page, apple_id, password)
                    st, note1 = detect_outcome(page)
                    status = st
                    note = "; ".join([n for n in [note0, note1] if n])
                except PWTimeoutError as e:
                    status = "UNKNOWN"
                    note = f"Timeout waiting for UI: {e}"
                except Exception as e:
                    status = "UNKNOWN"
                    note = f"Exception: {repr(e)}"

                # Screenshot per account for audit
                shot_path = screenshots_dir / f"{i:03d}_{apple_id}_{status}.png"
                try:
                    page.screenshot(path=str(shot_path), full_page=True)
                except Exception:
                    shot_path = ""

                write_result(writer, apple_id, status, note, shot_path)
                # polite delay between accounts
                human_sleep(2.0, 4.0)

            try:
                context.close()
                browser.close()
            except Exception:
                pass

    print(f"Done. Results written to: {results_path}")
    print(f"Screenshots saved under: {screenshots_dir}")
    print("Statuses: 2FA_REQUIRED | NO_2FA_LOGIN_SUCCESS | WRONG_PASSWORD_OR_BLOCKED | UNKNOWN")

if __name__ == "__main__":
    main()