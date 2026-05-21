#!/usr/bin/env python3
"""
Refresh engine: scrapes Israeli credit card providers via Node.js subprocess.
Handles job lifecycle, OTP prompts, and Excel file generation.
"""
import os
import json
import subprocess
import threading
import time
import uuid
import shutil
from datetime import date, timedelta

import pandas as pd

# Paths
_DIR = os.path.dirname(os.path.abspath(__file__))
SCRAPER_JS = os.path.join(_DIR, 'scrapers', 'scraper.js')
CREDENTIALS_JSON = os.path.join(_DIR, 'credentials.json')
CREDIT_FILES_DIR = os.path.join(_DIR, 'credit_files')
BANK_TRANSACTIONS_DIR = os.path.join(_DIR, 'bank_transactions')

# Bank providers use a different data model (account txns vs credit card txns)
BANK_PROVIDERS = {'hapoalim'}

# Job store
JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_TTL = 600  # 10 minutes


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def start_job(target_month, providers, start_date=None, end_date=None):
    """Spawn background threads for each provider. Returns job_id."""
    _cleanup_old_jobs()
    job_id = str(uuid.uuid4())
    job = {
        'status': 'running',
        'target_month': target_month,
        'start_date': start_date,   # optional custom start date (YYYY-MM-DD)
        'end_date': end_date,       # optional custom end date (YYYY-MM-DD)
        'created_at': time.time(),
        'providers': {}
    }
    for provider in providers:
        job['providers'][provider] = {
            'status': 'pending',
            'message': '',
            'otp_event': threading.Event(),
            'otp_value': None,
            'process': None,
        }
    with JOBS_LOCK:
        JOBS[job_id] = job

    for provider in providers:
        t = threading.Thread(target=_run_provider, args=(job, provider), daemon=True)
        t.start()

    return job_id


def get_job_status(job_id):
    """Return serialisable job status dict, or None if not found."""
    _cleanup_old_jobs()
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        providers_status = {
            p: {'status': s['status'], 'message': s.get('message', '')}
            for p, s in job['providers'].items()
        }
        return {'status': job['status'], 'providers': providers_status}


def submit_otp(job_id, provider, otp):
    """Write OTP value and unblock the waiting background thread."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return False
        p_state = job['providers'].get(provider)
        if not p_state:
            return False
        p_state['otp_value'] = otp
        p_state['otp_event'].set()
    return True


def cancel_job(job_id):
    """Terminate all subprocesses for a job and mark it cancelled."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return False
        job['status'] = 'cancelled'
        for p_state in job['providers'].values():
            proc = p_state.get('process')
            if proc and proc.poll() is None:
                proc.terminate()
            p_state['otp_event'].set()  # unblock waiting thread
    return True


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _cleanup_old_jobs():
    now = time.time()
    with JOBS_LOCK:
        stale = [jid for jid, j in JOBS.items() if now - j.get('created_at', now) > JOB_TTL]
        for jid in stale:
            del JOBS[jid]


def _update_job_status(job):
    """Set overall job status to 'done' once every provider has finished."""
    with JOBS_LOCK:
        all_done = all(
            s['status'] in ('success', 'error')
            for s in job['providers'].values()
        )
        if all_done:
            job['status'] = 'done'


def _run_provider(job, provider):
    """Background thread: spawn Node scraper, read stdout, handle OTP."""
    p_state = job['providers'][provider]
    p_state['status'] = 'running'
    p_state['message'] = 'מתחיל...'

    try:
        # Load credentials
        with open(CREDENTIALS_JSON) as f:
            all_creds = json.load(f)
        credentials = all_creds.get(provider, {})

        target_month = job['target_month']
        custom_start_date = job.get('start_date')
        custom_end_date = job.get('end_date')
        end_dt = date.fromisoformat(custom_end_date) if custom_end_date else None

        if provider in BANK_PROVIDERS:
            # Bank scraping: go back up to 2 years (the maximum the API allows).
            # No billing-cycle logic needed — we just pull everything available.
            if custom_start_date:
                start_date = custom_start_date
            else:
                start_dt = date.today() - timedelta(days=730)
                start_date = start_dt.strftime('%Y-%m-%d')
            billing_cutoff_date = None
        elif custom_start_date:
            # User-supplied date: use exactly as given for both the scraper and our filter.
            start_date = custom_start_date
            billing_cutoff_date = date.fromisoformat(custom_start_date)
        else:
            year, month = target_month.split('-')
            # Israeli billing: each provider closes its billing cycle on a specific
            # day of the month (e.g. Isracard closes on the 10th, so new purchases
            # from the 11th onwards belong to the NEXT billing month).
            # billing_start_day is the first day of the billing window for the
            # target month, found in the previous calendar month.
            # Default: 10 (billing window runs from the 10th of the previous
            # month to the 9th of the target month).
            billing_start_day = int(credentials.get('billing_start_day', 10))
            y, m = int(year), int(month)
            m -= 1
            if m == 0:
                m = 12
                y -= 1
            # billing_cutoff_date: earliest local date accepted (1-day grace so
            # edge transactions like the 9th when billing starts on the 10th are
            # kept — these appear in the website's billing tab even though they're
            # technically one day before the nominal start).
            billing_start_date = date(y, m, billing_start_day)
            billing_cutoff_date = billing_start_date - timedelta(days=1)
            # billing_end_date: last day of the billing window (9th of
            # target month by default, i.e. billing_start_day - 1).
            billing_end_day = billing_start_day - 1 if billing_start_day > 1 else 28
            end_dt = date(int(year), int(month), billing_end_day)
            # startDate sent to scraper: 2 days before, so UTC-midnight Israel
            # transactions (stored as 22:00 UTC previous day) aren't excluded by
            # the library's own filter before we even see them.
            start_dt = billing_start_date - timedelta(days=2)
            start_date = start_dt.strftime('%Y-%m-%d')

        config = {
            'provider': provider,
            'credentials': credentials,
            'startDate': start_date,
        }

        node_bin = shutil.which('node') or 'node'
        p_state['message'] = f'מפעיל {node_bin} ...'

        stderr_log = os.path.join(_DIR, 'scraper_debug.log')
        stderr_fh = open(stderr_log, 'w')

        proc = subprocess.Popen(
            [node_bin, SCRAPER_JS],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_fh,
            text=True,
            bufsize=1,
        )
        p_state['process'] = proc
        p_state['message'] = f'תהליך {proc.pid} רץ, שולח הגדרות...'

        # Send config
        proc.stdin.write(json.dumps(config) + '\n')
        proc.stdin.flush()
        p_state['message'] = 'ממתין לתשובה מהדפדפן...'

        # Read stdout line by line
        got_response = False
        for raw_line in proc.stdout:
            if job['status'] == 'cancelled':
                proc.terminate()
                p_state['status'] = 'error'
                p_state['message'] = 'ביטול'
                break

            line = raw_line.strip()
            if not line:
                continue

            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                p_state['message'] = f'stdout (non-JSON): {line[:100]}'
                continue

            msg_type = msg.get('type')
            got_response = True

            if msg_type == 'NEED_OTP':
                p_state['status'] = 'waiting_otp'
                p_state['otp_event'].clear()
                p_state['otp_event'].wait()  # block until submit_otp() is called

                if job['status'] == 'cancelled':
                    proc.terminate()
                    p_state['status'] = 'error'
                    p_state['message'] = 'ביטול'
                    break

                otp = p_state['otp_value']
                p_state['otp_value'] = None
                p_state['status'] = 'running'
                proc.stdin.write(otp + '\n')
                proc.stdin.flush()

            elif msg_type == 'SUCCESS':
                accounts = msg.get('accounts', [])
                all_txns = [t for a in accounts for t in a.get('txns', [])]

                if provider in BANK_PROVIDERS:
                    saved = _save_bank_data(provider, all_txns)
                    # Read back total count from file
                    total_file = os.path.join(BANK_TRANSACTIONS_DIR, f'{provider}_transactions.json')
                    try:
                        with open(total_file) as _f:
                            total_stored = len(json.load(_f))
                    except Exception:
                        total_stored = len(all_txns)
                    p_state['status'] = 'success'
                    p_state['message'] = f"{len(all_txns)} תנועות נמשכו | {saved} חדשות | {total_stored} סה\"כ בקובץ"
                else:
                    pending_count = sum(1 for t in all_txns if t.get('status') == 'pending')
                    _save_scraped_data(provider, accounts, target_month, billing_cutoff_date, end_date=end_dt)
                    msg_parts = [f"{len(all_txns)} עסקאות"]
                    if pending_count:
                        msg_parts.append(f"מתוכן {pending_count} בקליטה")
                    p_state['status'] = 'success'
                    p_state['message'] = ' | '.join(msg_parts)
                break

            elif msg_type == 'ERROR':
                p_state['status'] = 'error'
                p_state['message'] = msg.get('error', 'שגיאה לא ידועה')
                break

        exit_code = proc.wait()
        stderr_fh.close()

        # If process exited without sending a valid response, report the error
        if not got_response and p_state['status'] == 'running':
            stderr_tail = ''
            try:
                with open(stderr_log) as _f:
                    lines = _f.readlines()
                    stderr_tail = ''.join(lines[-5:]).strip()
            except Exception:
                pass
            p_state['status'] = 'error'
            p_state['message'] = f'התהליך נסגר (קוד {exit_code}) ללא תשובה. stderr: {stderr_tail[:200]}'

    except FileNotFoundError as e:
        p_state['status'] = 'error'
        p_state['message'] = f"Node.js לא נמצא: {e}"
    except Exception as e:
        p_state['status'] = 'error'
        p_state['message'] = str(e)

    _update_job_status(job)


def _save_scraped_data(provider, accounts, target_month, billing_cutoff_date=None, end_date=None):
    """Convert scraped accounts to Excel and save to credit_files/month=YYYY-MM/."""
    year, month = target_month.split('-')
    folder = os.path.join(CREDIT_FILES_DIR, f'month={target_month}')
    os.makedirs(folder, exist_ok=True)

    # Collect all transactions
    all_txns = []
    for account in accounts:
        all_txns.extend(account.get('txns', []))

    # Drop transactions that fall before the billing window.
    # Pending transactions (עסקאות בקליטה) are always kept regardless of cutoff.
    # The scraper's startDate has a 2-day buffer, so it may return a few
    # transactions from the previous billing month; filter them out here.
    if billing_cutoff_date:
        all_txns = [t for t in all_txns
                    if t.get('status') == 'pending'
                    or (_txn_local_date(t.get('date', '')) or date.min) >= billing_cutoff_date]

    # Drop transactions after the user-supplied end date (if any).
    if end_date:
        all_txns = [t for t in all_txns
                    if (_txn_local_date(t.get('date', '')) or date.max) <= end_date]

    if not all_txns:
        return

    # Remove old file for this provider only when we have new data to replace it
    _remove_existing_provider_file(provider, folder)

    if provider == 'isracard':
        filename = f'isracart_scraped_{year}_{month}.xlsx'
        rows = []
        for txn in all_txns:
            orig = txn.get('originalAmount')
            charged = txn.get('chargedAmount', 0)
            rows.append({
                'תאריך רכישה': _fmt_date(txn.get('date', ''), '%d.%m.%y'),
                'שם בית עסק': txn.get('description', ''),
                'סכום עסקה': -(orig if orig is not None else charged),
                'סכום חיוב': -charged,
                'מטבע חיוב': txn.get('chargedCurrency', '₪'),
                'פירוט נוסף': _build_notes(txn),
            })
        df = pd.DataFrame(rows)

    elif provider == 'max':
        filename = f'max_scraped_{year}_{month}.xlsx'
        rows = []
        for txn in all_txns:
            orig = txn.get('originalAmount')
            charged = txn.get('chargedAmount', 0)
            rows.append({
                'תאריך עסקה': _fmt_date(txn.get('date', ''), '%d-%m-%Y'),
                'שם בית העסק': txn.get('description', ''),
                'סכום עסקה מקורי': -(orig if orig is not None else charged),
                'סכום חיוב': -charged,
                'מטבע חיוב': txn.get('chargedCurrency', '₪'),
                'קטגוריה': txn.get('category', ''),
                'סוג עסקה': txn.get('type', ''),
                'הערות': _build_notes(txn),
            })
        df = pd.DataFrame(rows)

    elif provider == 'cal':
        filename = f'cal_scraped_{year}_{month}.xlsx'
        rows = []
        for txn in all_txns:
            try:
                date_val = pd.to_datetime(txn.get('date', ''), utc=True).tz_convert('Asia/Jerusalem').tz_localize(None)
            except Exception:
                date_val = None
            orig = txn.get('originalAmount')
            charged = txn.get('chargedAmount', 0)
            rows.append({
                'תאריך עסקה': date_val,
                'שם בית עסק': txn.get('description', ''),
                'סכום עסקה': -(orig if orig is not None else charged),
                'סכום חיוב': -charged,
                'סוג עסקה': txn.get('type', ''),
                'ענף': txn.get('category', ''),
                'הערות': _build_notes(txn),
            })
        df = pd.DataFrame(rows)

    else:
        return

    filepath = os.path.join(folder, filename)
    df.to_excel(filepath, index=False)


def _save_bank_data(provider, txns):
    """Save bank account transactions to JSON with three-zone merge.

    The bank API only returns up to ~2 years of history, but we want to
    keep ALL historical data forever.  Strategy:

    1. Determine the date range covered by the freshly scraped data.
    2. Split existing records into two buckets:
       a) **Before scraped range** — older than the scraper can reach.
          Keep these untouched.
       b) **Within scraped range** — the scraper has authoritative data
          for this window, so drop old records and use the new ones
          (handles corrections, status changes, etc.).
    3. Merge: old-history + new-scraped, then deduplicate by composite key
       in case any overlap remains.
    """
    if not txns:
        return 0

    os.makedirs(BANK_TRANSACTIONS_DIR, exist_ok=True)
    filepath = os.path.join(BANK_TRANSACTIONS_DIR, f'{provider}_transactions.json')

    # Load existing data
    existing = []
    if os.path.exists(filepath):
        try:
            with open(filepath) as f:
                existing = json.load(f)
        except (json.JSONDecodeError, IOError):
            existing = []

    # --- Determine scraped date range ---
    def _txn_date_str(t):
        d = t.get('date', '')
        return d[:10] if d else ''

    scraped_dates = [_txn_date_str(t) for t in txns if _txn_date_str(t)]
    if scraped_dates:
        scraped_min = min(scraped_dates)
    else:
        scraped_min = None

    # --- Split existing into before-range and within-range ---
    if scraped_min:
        # Keep records strictly before the scraped window — the scraper
        # has no opinion about these, so they're preserved as-is.
        old_history = [e for e in existing if _txn_date_str(e) and _txn_date_str(e) < scraped_min]
    else:
        old_history = existing

    # --- Merge: old history + fresh scraped data ---
    merged = old_history + list(txns)

    # --- Deduplicate (handles edge overlaps) ---
    def _dedup_key(t):
        d = _txn_date_str(t)
        desc = t.get('description', '')
        amt = t.get('chargedAmount', t.get('amount', 0))
        bal = t.get('balance', '')
        ref = t.get('identifier', t.get('reference', ''))
        return f"{d}|{desc}|{amt}|{bal}|{ref}"

    seen = set()
    unique = []
    for t in merged:
        key = _dedup_key(t)
        if key not in seen:
            seen.add(key)
            unique.append(t)

    # Sort by date descending
    unique.sort(key=lambda t: t.get('date', ''), reverse=True)

    with open(filepath, 'w') as f:
        json.dump(unique, f, ensure_ascii=False, indent=2)

    new_count = len(unique) - len(existing)
    return max(new_count, 0)


def _txn_local_date(date_str):
    """Return the Israel local date for a transaction date string, or None."""
    try:
        return pd.to_datetime(date_str, utc=True).tz_convert('Asia/Jerusalem').date()
    except Exception:
        return None


def _fmt_date(date_str, fmt):
    """Parse ISO date string, convert to Israel local time, reformat."""
    try:
        dt = pd.to_datetime(date_str, utc=True)
        # Israeli credit card sites store dates at local midnight (UTC+2/+3).
        # The library returns them as UTC, so e.g. Feb 10 midnight Israel =
        # Feb 9 22:00 UTC — we must convert back to get the right date.
        dt = dt.tz_convert('Asia/Jerusalem')
        return dt.strftime(fmt)
    except Exception:
        return date_str


def _build_notes(txn):
    """Build Hebrew notes string, incorporating installment info if present."""
    installments = txn.get('installments')
    memo = txn.get('memo') or ''

    if installments:
        num = installments.get('number')
        total = installments.get('total')
        if num and total:
            install_str = f'תשלום {num} מתוך {total}'
            return f'{install_str} | {memo}' if memo else install_str

    return memo if memo else None


def _remove_existing_provider_file(provider, folder):
    """Delete any existing Excel file in folder that matches the provider."""
    if not os.path.isdir(folder):
        return
    for fname in os.listdir(folder):
        if not fname.endswith('.xlsx'):
            continue
        if _is_provider_file(fname, provider):
            os.remove(os.path.join(folder, fname))


def _is_provider_file(fname, provider):
    """Return True if fname maps to the given provider (same logic as parse_file)."""
    if provider == 'isracard':
        return fname.startswith('isracart_scraped') or (fname[0].isdigit())
    if provider == 'max':
        return fname.startswith('transaction-details_export') or fname.startswith('max_')
    if provider == 'cal':
        # Explicit Cal patterns
        if '_cal' in fname.lower() or fname.startswith('cal_scraped'):
            return True
        # Fallback: anything not matched by Isracard or Max is Cal (mirrors parse_file else clause)
        is_isracard = fname[0].isdigit() or fname.startswith('isracart_scraped')
        is_max = fname.startswith('transaction-details_export') or fname.startswith('max_')
        return not is_isracard and not is_max
    return False
