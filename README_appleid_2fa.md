# Apple ID 2FA Bulk Checker (Local, Playwright)

This kit helps you *locally* test whether each Apple ID in a CSV requires Two-Factor Authentication (2FA).  
It automates the sign-in flow on `appleid.apple.com` and records whether a verification step is requested.

## Files
- `check_appleid_2fa.py` — the main script.
- `accounts.csv` — put your accounts here (one per line).
- `requirements.txt` — Python dependency list.

## Setup
1. Install Python 3.9+.
2. Create a virtual environment (recommended).
3. Install deps and Playwright browsers:
   ```bash
   pip install -r requirements.txt
   python -m playwright install
   ```

## Prepare your CSV
Open `accounts.csv` and fill:
```csv
apple_id,password
me@example.com,MyStr0ngPass!
second@icloud.com,Another#Pass
```

> Keep this file in a safe place. Delete it after use if you wish.

## Run
```bash
python check_appleid_2fa.py --csv accounts.csv
```
Options:
- `--headless` to run without a visible browser (less reliable for Apple).
- `--slowmo 200` to slow down steps (helpful to pass anti-bot).
- `--max 10` process only the first 10 rows for testing.

Results will be written to `appleid_2fa_artifacts/results_YYYYMMDD_HHMMSS.csv` with a status per account:
- `2FA_REQUIRED` — verification code/approval was requested after password.
- `NO_2FA_LOGIN_SUCCESS` — logged in without 2FA prompt (rare nowadays).
- `WRONG_PASSWORD_OR_BLOCKED` — wrong password, account locked, or other rejection before 2FA.
- `UNKNOWN` — not enough signals to decide (check the screenshot and note).

Screenshots for each account attempt are saved in `appleid_2fa_artifacts/screens_.../`.

## Tips & Safety
- Avoid running too fast. Apple may lock accounts for too many attempts.
- Prefer running in **non-headless** mode. If a CAPTCHA appears, solve it manually.
- Consider splitting your list and running across different times of day.
- If your UI is Chinese, you may switch the Playwright context locale to `"zh-CN"` in the script.
- The script never uploads your data anywhere — it runs only on your computer.

## Uninstall
Just remove the folder and your virtual environment.
