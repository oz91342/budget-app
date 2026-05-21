#!/usr/bin/env python3
"""
Generate sample data files for BudgetApp demo.
Run this once after cloning to populate the credit_files/ and bank_transactions/ folders
with realistic (but completely fake) sample data.

Usage:
    python3 generate_sample_data.py
"""
import os
import json
import random
from datetime import datetime, timedelta

import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDIT_DIR = os.path.join(BASE_DIR, 'credit_files')
BANK_DIR = os.path.join(BASE_DIR, 'bank_transactions')

# ── Fake merchants & categories ──────────────────────────────────────────────

MERCHANTS = {
    'supermarket': [
        'שופרסל דיל', 'רמי לוי', 'מגה בעיר', 'יינות ביתן', 'חצי חינם',
    ],
    'restaurant': [
        'מסעדת הים', 'פיצה האט', 'קפה לנדוור', 'ארומה', 'גרג קפה',
    ],
    'gas': [
        'דלק סונול', 'פז תחנת דלק', 'דור אלון',
    ],
    'shopping': [
        'זארה', 'H&M', 'קסטרו', 'פוקס', 'איקאה',
    ],
    'transport': [
        'רב קו', 'גט טקסי', 'חניון העיר',
    ],
    'health': [
        'סופר-פארם', 'בית מרקחת', 'מכבי שירותי בריאות',
    ],
    'bills': [
        'חברת חשמל', 'מקורות מים', 'בזק', 'פרטנר', 'סלקום',
    ],
    'entertainment': [
        'סינמה סיטי', 'נטפליקס', 'ספוטיפיי',
    ],
}

ALL_MERCHANTS = [(m, cat) for cat, merchants in MERCHANTS.items() for m in merchants]

BANK_DESCRIPTIONS = {
    'income': [
        ('משכורת', 'חברת היי-טק בע"מ'),
        ('העברה', 'ביט מיעקב'),
        ('זיכוי', 'החזר מס'),
        ('קצבת ילדים', 'ביטוח לאומי'),
    ],
    'expense': [
        ('ישראכרט', 'תשלום חודשי'),
        ('כאל', 'תשלום חודשי'),
        ('הוראת קבע', 'ועד בית'),
        ('משכנתא', 'בנק הפועלים'),
        ('העברה', 'שכר דירה'),
        ('הפקדה', 'קרן השתלמות'),
    ],
}


def _random_amount(low=10, high=500):
    return round(random.uniform(low, high), 2)


# ── Isracard format ──────────────────────────────────────────────────────────

def generate_isracard(billing_month: str, card_suffix='1234'):
    """Generate an Isracard-format Excel file."""
    year, month = billing_month.split('-')
    rows = []
    for _ in range(random.randint(8, 15)):
        merchant, _ = random.choice(ALL_MERCHANTS)
        day = random.randint(1, 28)
        m_int = int(month) - 1 or 12
        y_int = int(year) if m_int != 12 else int(year) - 1
        date_str = f'{day:02d}.{m_int:02d}.{str(y_int)[2:]}'
        amount = _random_amount(15, 600)
        is_installment = random.random() < 0.2
        notes = ''
        if is_installment:
            total_payments = random.choice([3, 6, 12])
            current = random.randint(1, total_payments)
            notes = f'תשלום {current} מתוך {total_payments}'
            total_amount = amount * total_payments
        else:
            total_amount = amount

        rows.append({
            'תאריך רכישה': date_str,
            'שם בית עסק': merchant,
            'סכום עסקה': total_amount,
            'סכום חיוב': amount,
            'מטבע חיוב': '₪',
            'פירוט נוסף': notes if notes else None,
        })

    df = pd.DataFrame(rows)
    folder = os.path.join(CREDIT_DIR, f'month={billing_month}')
    os.makedirs(folder, exist_ok=True)
    filepath = os.path.join(folder, f'{card_suffix}_{month}_{year}.xlsx')
    df.to_excel(filepath, index=False)
    return filepath


# ── Max format ───────────────────────────────────────────────────────────────

def generate_max(billing_month: str):
    """Generate a Max-format Excel file."""
    year, month = billing_month.split('-')
    rows = []
    for _ in range(random.randint(8, 15)):
        merchant, category = random.choice(ALL_MERCHANTS)
        day = random.randint(1, 28)
        m_int = int(month) - 1 or 12
        y_int = int(year) if m_int != 12 else int(year) - 1
        date_str = f'{day:02d}-{m_int:02d}-{y_int}'
        amount = _random_amount(15, 600)
        is_installment = random.random() < 0.15
        notes = ''
        if is_installment:
            total_payments = random.choice([3, 6, 12])
            current = random.randint(1, total_payments)
            notes = f'תשלום {current} מתוך {total_payments}'
            total_amount = amount * total_payments
        else:
            total_amount = amount

        rows.append({
            'תאריך עסקה': date_str,
            'שם בית העסק': merchant,
            'סכום עסקה מקורי': total_amount,
            'סכום חיוב': amount,
            'מטבע חיוב': '₪',
            'קטגוריה': category,
            'סוג עסקה': 'רגילה',
            'הערות': notes if notes else None,
        })

    df = pd.DataFrame(rows)
    folder = os.path.join(CREDIT_DIR, f'month={billing_month}')
    os.makedirs(folder, exist_ok=True)
    filepath = os.path.join(folder, f'max_sample_{year}_{month}.xlsx')
    df.to_excel(filepath, index=False)
    return filepath


# ── Cal format ───────────────────────────────────────────────────────────────

def generate_cal(billing_month: str, card_suffix='5678'):
    """Generate a Cal-format Excel file."""
    year, month = billing_month.split('-')
    rows = []
    for _ in range(random.randint(8, 15)):
        merchant, category = random.choice(ALL_MERCHANTS)
        m_int = int(month) - 1 or 12
        y_int = int(year) if m_int != 12 else int(year) - 1
        day = random.randint(1, 28)
        date_val = datetime(y_int, m_int, day)
        amount = _random_amount(15, 600)
        is_installment = random.random() < 0.15
        notes = ''
        if is_installment:
            total_payments = random.choice([3, 6, 12])
            current = random.randint(1, total_payments)
            notes = f'תשלום {current} מתוך {total_payments}'
            total_amount = amount * total_payments
        else:
            total_amount = amount

        rows.append({
            'תאריך עסקה': date_val,
            'שם בית עסק': merchant,
            'סכום עסקה': total_amount,
            'סכום חיוב': amount,
            'סוג עסקה': 'רגילה',
            'ענף': category,
            'הערות': notes if notes else None,
        })

    df = pd.DataFrame(rows)
    folder = os.path.join(CREDIT_DIR, f'month={billing_month}')
    os.makedirs(folder, exist_ok=True)
    filepath = os.path.join(folder, f'{card_suffix}_cal_sample_{month}_{year}.xlsx')
    df.to_excel(filepath, index=False)
    return filepath


# ── Bank transactions (JSON) ─────────────────────────────────────────────────

def generate_bank_transactions():
    """Generate a sample bank transactions JSON file."""
    transactions = []
    balance = 25000.0

    # Generate ~6 months of transactions
    start_date = datetime.now() - timedelta(days=180)

    for day_offset in range(180):
        current_date = start_date + timedelta(days=day_offset)

        # Skip some days randomly
        if random.random() < 0.4:
            continue

        # 1-3 transactions per active day
        for _ in range(random.randint(1, 3)):
            is_income = random.random() < 0.15
            if is_income:
                op, details = random.choice(BANK_DESCRIPTIONS['income'])
                amount = random.choice([8500, 12000, 15000, 500, 250, 300])
                balance += amount
                charged_amount = amount  # positive = income
            else:
                op, details = random.choice(BANK_DESCRIPTIONS['expense'])
                amount = _random_amount(50, 5000)
                balance -= amount
                charged_amount = -amount  # negative = expense

            iso_date = current_date.strftime('%Y-%m-%dT00:00:00.000Z')

            transactions.append({
                'date': iso_date,
                'processedDate': iso_date,
                'description': op,
                'memo': details,
                'identifier': str(random.randint(100000, 999999)),
                'chargedAmount': round(charged_amount, 2),
                'balance': round(balance, 2),
            })

    os.makedirs(BANK_DIR, exist_ok=True)
    filepath = os.path.join(BANK_DIR, 'sample_bank_transactions.json')
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(transactions, f, ensure_ascii=False, indent=2)
    return filepath, len(transactions)


# ── Main ─────────────────────────────────────────────────────────────────────

def copy_prebuilt_sample_data():
    """Copy pre-built sample data from sample_data/ if available."""
    sample_dir = os.path.join(BASE_DIR, 'sample_data')
    if not os.path.isdir(sample_dir):
        return False

    import shutil

    # Copy credit files
    src_credit = os.path.join(sample_dir, 'credit_files')
    if os.path.isdir(src_credit):
        for month_dir in os.listdir(src_credit):
            src = os.path.join(src_credit, month_dir)
            dst = os.path.join(CREDIT_DIR, month_dir)
            if os.path.isdir(src):
                os.makedirs(dst, exist_ok=True)
                for f in os.listdir(src):
                    shutil.copy2(os.path.join(src, f), os.path.join(dst, f))

    # Copy bank transactions
    src_bank = os.path.join(sample_dir, 'bank_transactions')
    if os.path.isdir(src_bank):
        os.makedirs(BANK_DIR, exist_ok=True)
        for f in os.listdir(src_bank):
            shutil.copy2(os.path.join(src_bank, f), os.path.join(BANK_DIR, f))

    return True


def main():
    # Try pre-built sample data first (shipped with the repo)
    if copy_prebuilt_sample_data():
        print('Copied pre-built sample data to credit_files/ and bank_transactions/')
        print('\nYou can now start the app with: python3 app.py')
        return

    # Otherwise generate fresh sample data
    random.seed(42)  # reproducible sample data
    print('Generating sample data for BudgetApp...\n')

    now = datetime.now()
    months = []
    for i in range(3):
        dt = now - timedelta(days=30 * i)
        months.append(dt.strftime('%Y-%m'))

    for month in months:
        generate_isracard(month)
        generate_max(month)
        generate_cal(month)
        print(f'  {month}: Isracard, Max, Cal files created')

    bank_file, count = generate_bank_transactions()
    print(f'\n  Bank transactions: {count} transactions generated')

    print(f'\nDone! Sample data written to:')
    print(f'  - credit_files/ (3 months x 3 providers)')
    print(f'  - bank_transactions/sample_bank_transactions.json')
    print(f'\nYou can now start the app with: python3 app.py')


if __name__ == '__main__':
    main()
